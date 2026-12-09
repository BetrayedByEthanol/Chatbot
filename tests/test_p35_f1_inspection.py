"""P3.5-F1 real PostgreSQL inspection boundary and application integration."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from threading import Event
import json
from uuid import uuid4

import pytest

psycopg=pytest.importorskip("psycopg")

from persona_agent.application_auth import issue_application_session
from persona_agent.application_contracts import ApproveInspection,InspectionContent
from persona_agent.inspection_consent import approve_inspection_grant
from persona_agent.application_host import AuthenticatedTextApplication
from persona_agent.diagnostics import (
    DiagnosticBuffer,DiagnosticCode,DiagnosticDomain,DiagnosticEvent,
    DiagnosticOutcome,DiagnosticReason,Severity,
)
from persona_agent.inspection import (
    InspectionAction,InspectionRole,check_inspection_access,
    inspect_diagnostics,inspect_events,inspect_instance,issue_inspection_session,
    prune_inspection_audit,revoke_inspection_session,
)
from persona_agent.lifecycle import TrustedPlatformActor
from persona_agent.runtime import PermissionDenied
from test_phase1_conversation import FakeGateway,actor,call,seed


def operator(user):
    return TrustedPlatformActor(user_id=user,source_id="test.inspection.operator")


def issue(dsn,user,instance,role=InspectionRole.OBSERVER,*,principal_id=None,**kwargs):
    return call(dsn,issue_inspection_session,operator(user),instance,
                principal_id=principal_id or uuid4(),role=role,**kwargs)


def snapshot(dsn,user):
    with psycopg.connect(dsn,autocommit=True) as conn:
        return (
            conn.execute("SELECT * FROM persona_selection WHERE user_id=%s",(user,)).fetchall(),
            conn.execute("SELECT id,version,label FROM persona_instances WHERE user_id=%s ORDER BY id",(user,)).fetchall(),
            conn.execute("SELECT count(*) FROM events WHERE user_id=%s",(user,)).fetchone(),
            conn.execute("SELECT count(*) FROM operations WHERE user_id=%s",(user,)).fetchone(),
            conn.execute("SELECT count(*) FROM command_receipts WHERE user_id=%s",(user,)).fetchone(),
        )


@pytest.mark.parametrize("role",list(InspectionRole))
def test_scope_and_roles_never_activate_or_grant_mutation(dsn,role):
    user,active,inactive=seed(dsn,two=True)
    foreign,other=seed(dsn)
    before=snapshot(dsn,user)
    token=issue(dsn,user,inactive,role)
    assert token.token not in repr(token)
    state=call(dsn,inspect_instance,token.token,inactive)
    assert state.mode=="INACTIVE" and state.generation is None
    assert state.user_id==user
    current=issue(dsn,user,active)
    assert call(dsn,inspect_instance,current.token,active).mode=="FOREGROUND"
    for wrong in (active,other):
        with pytest.raises(PermissionDenied):
            call(dsn,inspect_instance,token.token,wrong)
    for action in (InspectionAction.READ_PRIVATE,InspectionAction.EXPORT_PRIVATE,
                   InspectionAction.ADMIN_MUTATION):
        with pytest.raises(PermissionDenied):
            call(dsn,check_inspection_access,token.token,inactive,action)
    with pytest.raises(PermissionDenied):
        call(dsn,issue_inspection_session,actor(user),inactive,principal_id=uuid4(),role=role)
    with pytest.raises(PermissionDenied):
        call(dsn,issue_inspection_session,operator(user),other,principal_id=uuid4(),role=role)
    assert snapshot(dsn,user)==before
    with psycopg.connect(dsn,autocommit=True) as conn:
        stored=conn.execute("SELECT token_sha256 FROM inspection_sessions WHERE session_id=%s",
                            (token.session_id,)).fetchone()[0]
        assert len(stored)==64 and token.token!=stored
        decisions=conn.execute("SELECT action,outcome,reason FROM inspection_audit WHERE session_id=%s",
                               (token.session_id,)).fetchall()
        assert ("READ_METADATA","DENIED","SCOPE_MISMATCH") in decisions
        assert ("ADMIN_MUTATION","DENIED","PERMISSION_REQUIRED") in decisions


def test_private_grants_expiry_and_revocation(dsn):
    user,instance=seed(dsn)
    scope=InspectionContent.CONVERSATION
    app_token=call(dsn,issue_application_session,operator(user),instance,1)
    with pytest.raises(ValueError):
        issue(dsn,user,instance,private_read=True)
    with pytest.raises(ValueError):
        issue(dsn,user,instance,private_read=True,sensitive_grant_ref=uuid4(),
              content_scope=scope,ttl_seconds=901)
    with pytest.raises(ValueError):
        issue(dsn,user,instance,private_export=True)
    with pytest.raises(PermissionDenied):
        issue(dsn,user,instance,private_read=True,sensitive_grant_ref=uuid4(),
              content_scope=scope,ttl_seconds=900)

    def approved(role,export=False):
        principal=uuid4()
        grant=call(dsn,approve_inspection_grant,app_token.token,ApproveInspection(
            action="approve_inspection",request_id=uuid4(),principal_id=principal,
            role=role.value,content_scope=scope,ttl_seconds=900,private_export=export))
        credential=issue(dsn,user,instance,role,principal_id=principal,ttl_seconds=900,
                         private_read=True,private_export=export,content_scope=scope,
                         sensitive_grant_ref=grant.grant_id)
        assert credential.expires_at<=grant.expires_at
        return credential

    token=approved(InspectionRole.DEVELOPER)
    identity=call(dsn,check_inspection_access,token.token,instance,InspectionAction.READ_PRIVATE,
                  content_scope=scope)
    assert identity.user_id==user and identity.session_id==token.session_id
    with pytest.raises(PermissionDenied):
        call(dsn,check_inspection_access,token.token,instance,InspectionAction.EXPORT_PRIVATE,
             content_scope=scope)
    exported=approved(InspectionRole.OBSERVER,True)
    assert call(dsn,check_inspection_access,exported.token,instance,
                InspectionAction.EXPORT_PRIVATE,content_scope=scope).session_id==exported.session_id
    foreign,_=seed(dsn)
    with pytest.raises(PermissionDenied):
        call(dsn,revoke_inspection_session,operator(foreign),token.session_id)
    assert call(dsn,revoke_inspection_session,operator(user),token.session_id)
    assert not call(dsn,revoke_inspection_session,operator(user),token.session_id)
    with pytest.raises(PermissionDenied):
        call(dsn,inspect_instance,token.token,instance)
    with psycopg.connect(dsn,autocommit=True) as conn:
        conn.execute("""UPDATE inspection_sessions SET
            issued_at=clock_timestamp()-interval '2 hours',
            expires_at=clock_timestamp()-interval '1 hour 50 minutes'
            WHERE session_id=%s""",(exported.session_id,))
    with pytest.raises(PermissionDenied):
        call(dsn,check_inspection_access,exported.token,instance,InspectionAction.EXPORT_PRIVATE,
             content_scope=scope)
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT count(*) FROM inspection_audit WHERE session_id=%s AND reason='REVOKED'",
                            (token.session_id,)).fetchone()==(1,)
        assert conn.execute("SELECT count(*) FROM inspection_audit WHERE session_id=%s AND reason='EXPIRED'",
                            (exported.session_id,)).fetchone()==(1,)


def test_application_credentials_and_anonymous_denials_are_separate(dsn):
    user,instance=seed(dsn)
    app_token=call(dsn,issue_application_session,operator(user),instance,1)
    token=issue(dsn,user,instance)
    with psycopg.connect(dsn,autocommit=True) as conn:
        old=conn.execute("SELECT attempts FROM inspection_unknown_denials").fetchone()
    for wrong in (app_token.token,"secret",None):
        with pytest.raises(PermissionDenied):
            call(dsn,inspect_instance,wrong,instance)
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT attempts FROM inspection_unknown_denials").fetchone()==((old[0] if old else 0)+3,)
    app=AuthenticatedTextApplication(dsn,FakeGateway())
    response=app.handle(json.dumps({"token":token.token,"request":{"action":"status"}}).encode())
    assert response=={"type":"error","code":"NOT_AUTHORIZED"}


def test_application_events_correlate_without_payload_or_cross_scope(dsn,monkeypatch):
    user,instance,other=seed(dsn,two=True)
    app_token=call(dsn,issue_application_session,operator(user),instance,1)
    token=issue(dsn,user,instance,InspectionRole.DEVELOPER)
    buffer=DiagnosticBuffer(minimum_level=Severity.DEBUG)
    secret="Private conversation marker should not be logged."
    app=AuthenticatedTextApplication(dsn,FakeGateway("Private reply marker"),diagnostics=buffer)
    message={"token":app_token.token,"request":{"action":"message","text":secret,"idempotency_key":"one"}}
    reply=app.handle(json.dumps(message).encode())
    assert reply["type"]=="reply"
    ack=app.handle(json.dumps({"token":app_token.token,"request":{"action":"ack","response_id":reply["response_id"]}}).encode())
    assert ack["type"]=="ack"
    buffer.emit(DiagnosticEvent(user,other,uuid4(),Severity.INFO,DiagnosticDomain.APPLICATION,
        DiagnosticCode.STATUS_READ,DiagnosticOutcome.SUCCESS,DiagnosticReason.COMPLETED))
    page=call(dsn,inspect_diagnostics,token.token,instance,buffer)
    records=[r.event for r in page.records]
    assert all(r.instance_id==instance and r.user_id==user for r in records)
    admitted=next(r for r in records if r.code is DiagnosticCode.TURN_ADMITTED)
    offered=next(r for r in records if r.code is DiagnosticCode.RESPONSE_OFFERED)
    assert admitted.trace_id==offered.trace_id and str(offered.turn_id)==reply["turn_id"]
    assert str(offered.response_id)==reply["response_id"]
    assert any(r.code is DiagnosticCode.DELIVERY_ACKNOWLEDGED for r in records)
    events=call(dsn,inspect_events,token.token,instance)
    assert admitted.event_id in {r.event_id for r in events.records}
    assert next(r for r in events.records if r.event_id==admitted.event_id).outbox_id is not None
    for value in (repr(asdict(page)),repr(asdict(events))):
        assert secret not in value and "Private reply marker" not in value
        assert app_token.token not in value and token.token not in value
    with pytest.raises(PermissionDenied):
        call(dsn,inspect_diagnostics,token.token,other,buffer)
    with pytest.raises(PermissionDenied):
        call(dsn,inspect_events,token.token,other)
    # A failing sink cannot change the user reply or persisted owner path.
    failing=DiagnosticBuffer()
    def fail(event):
        raise RuntimeError(secret)
    monkeypatch.setattr(failing,"emit",fail)
    app2=AuthenticatedTextApplication(dsn,FakeGateway("Still working"),diagnostics=failing)
    message["request"]["idempotency_key"]="two"
    response=app2.handle(json.dumps(message).encode())
    assert response["type"]=="reply" and response["text"]=="Still working"


def test_retention_maintenance_is_scoped_and_bounded(dsn):
    user,instance=seed(dsn)
    foreign,other=seed(dsn)
    own=issue(dsn,user,instance)
    theirs=issue(dsn,foreign,other)
    call(dsn,inspect_instance,own.token,instance)
    with psycopg.connect(dsn,autocommit=True) as conn:
        conn.execute("UPDATE inspection_audit SET recorded_at=clock_timestamp()-interval '8 days' WHERE session_id IN (%s,%s)",
                     (own.session_id,theirs.session_id))
    assert call(dsn,prune_inspection_audit,operator(user),limit=1)==1
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT count(*) FROM inspection_audit WHERE session_id=%s",(own.session_id,)).fetchone()==(1,)
        assert conn.execute("SELECT count(*) FROM inspection_audit WHERE session_id=%s",(theirs.session_id,)).fetchone()==(1,)
    assert call(dsn,inspect_instance,own.token,instance).mode=="FOREGROUND"


def test_revocation_serializes_with_active_inspection(dsn):
    """Use a test-only gated query to observe the session lock, not lifecycle."""
    from persona_agent.inspection import _authorized_read
    user,instance=seed(dsn)
    token=issue(dsn,user,instance)
    before=snapshot(dsn,user)
    in_query=Event()
    release=Event()
    revocation_started=Event()

    def hold_query(cur,identity):
        in_query.set()
        if not release.wait(5):
            raise AssertionError("test failed to release inspection")
        return identity

    def revoke():
        revocation_started.set()
        return call(dsn,revoke_inspection_session,operator(user),token.session_id)

    with ThreadPoolExecutor(max_workers=2) as pool:
        read=pool.submit(call,dsn,_authorized_read,token.token,instance,
                         InspectionAction.READ_METADATA,hold_query)
        try:
            assert in_query.wait(5)
            revocation=pool.submit(revoke)
            assert revocation_started.wait(5)
            # Verify the session is share-locked, independent of the timing
            # of the other thread's DB connection.
            with psycopg.connect(dsn,autocommit=True) as conn:
                with pytest.raises(psycopg.errors.LockNotAvailable):
                    conn.execute("SELECT session_id FROM inspection_sessions WHERE session_id=%s FOR UPDATE NOWAIT",
                                 (token.session_id,))
            assert not revocation.done()
        finally:
            release.set()
        assert read.result(timeout=5).session_id==token.session_id
        assert revocation.result(timeout=5)
    with pytest.raises(PermissionDenied):
        call(dsn,inspect_instance,token.token,instance)
    assert snapshot(dsn,user)==before


def test_audit_failure_never_releases_inspection_data(dsn,monkeypatch):
    import persona_agent.inspection as module
    user,instance=seed(dsn)
    token=issue(dsn,user,instance)
    before=snapshot(dsn,user)
    def unavailable(*args):
        raise RuntimeError("synthetic audit unavailable")
    monkeypatch.setattr(module,"_audit",unavailable)
    with pytest.raises(RuntimeError,match="synthetic audit unavailable"):
        call(dsn,inspect_instance,token.token,instance)
    assert snapshot(dsn,user)==before
