"""Real PostgreSQL: precise consent evidence, withdrawal and maintenance."""
from concurrent.futures import ThreadPoolExecutor
from threading import Event
import json
from uuid import uuid4

import pytest

psycopg=pytest.importorskip("psycopg")

from persona_agent.application_auth import issue_application_session,revoke_application_session
from persona_agent.application_contracts import ApproveInspection,InspectionContent,RevokeInspection
from persona_agent.application_host import AuthenticatedTextApplication
from persona_agent.inspection import (
    InspectionAction,InspectionRole,_authorized_read,check_inspection_access,
    inspect_instance,issue_inspection_session,prune_inspection_state,
)
from persona_agent.inspection_consent import (
    approve_inspection_grant,revoke_inspection_consent,revoke_user_inspection_grant,
)
from persona_agent.lifecycle import SwitchPersonaCommand,switch_persona
from persona_agent.runtime import IdempotencyConflict,PermissionDenied
from test_p35_f1_inspection import operator,snapshot
from test_phase1_conversation import FakeGateway,actor,call,seed


def approval(**changes):
    values=dict(action="approve_inspection",request_id=uuid4(),principal_id=uuid4(),
                role="DEVELOPER",content_scope=InspectionContent.MODEL_IO,
                ttl_seconds=900,private_capture=True)
    values.update(changes)
    return ApproveInspection(**values)


def provision(dsn,user,instance,*,request=None,app=None,**flags):
    app=app or call(dsn,issue_application_session,operator(user),instance,1)
    request=request or approval()
    grant=call(dsn,approve_inspection_grant,app.token,request)
    options=dict(principal_id=request.principal_id,role=InspectionRole(request.role),
                 ttl_seconds=900,private_read=True,private_export=request.private_export,
                 private_capture=request.private_capture,content_scope=request.content_scope,
                 sensitive_grant_ref=grant.grant_id)
    options.update(flags)
    credential=call(dsn,issue_inspection_session,operator(user),instance,**options)
    return app,request,grant,credential


def access(dsn,token,instance,action=InspectionAction.READ_PRIVATE,scope=InspectionContent.MODEL_IO):
    return call(dsn,check_inspection_access,token.token,instance,action,content_scope=scope)


def test_typed_consent_replay_exact_recipient_role_category_and_flags(dsn):
    user,instance,other=seed(dsn,two=True)
    foreign,foreign_instance=seed(dsn)
    before=snapshot(dsn,user)
    app,request,grant,credential=provision(dsn,user,instance)
    replay=call(dsn,approve_inspection_grant,app.token,request)
    assert replay.replayed and replay.grant_id==grant.grant_id
    assert replay.expires_at==grant.expires_at and credential.expires_at<=grant.expires_at
    for changes in ({"principal_id":uuid4()},{"role":"OBSERVER"},
                    {"content_scope":InspectionContent.MEMORY,"private_capture":False},
                    {"ttl_seconds":800},{"private_export":True},{"private_capture":False}):
        with pytest.raises(IdempotencyConflict):
            call(dsn,approve_inspection_grant,app.token,request.model_copy(update=changes))
    options=dict(principal_id=request.principal_id,role=InspectionRole.DEVELOPER,
                 ttl_seconds=900,private_read=True,content_scope=InspectionContent.MODEL_IO,
                 sensitive_grant_ref=grant.grant_id)
    for changes in ({"principal_id":uuid4()},{"role":InspectionRole.OBSERVER},
                    {"sensitive_grant_ref":uuid4()},{"content_scope":InspectionContent.MEMORY},
                    {"private_export":True}):
        with pytest.raises(PermissionDenied):
            call(dsn,issue_inspection_session,operator(user),instance,**{**options,**changes})
    for target_user,target_instance in ((user,other),(foreign,foreign_instance)):
        with pytest.raises(PermissionDenied):
            call(dsn,issue_inspection_session,operator(target_user),target_instance,**options)
    assert access(dsn,credential,instance).principal_id==request.principal_id
    assert access(dsn,credential,instance,InspectionAction.CAPTURE_PRIVATE)
    for action,scope in ((InspectionAction.EXPORT_PRIVATE,InspectionContent.MODEL_IO),
                         (InspectionAction.READ_PRIVATE,InspectionContent.COGNITION),
                         (InspectionAction.CAPTURE_PRIVATE,InspectionContent.MEMORY),
                         (InspectionAction.READ_PRIVATE,None),
                         (InspectionAction.ADMIN_MUTATION,InspectionContent.MODEL_IO)):
        with pytest.raises(PermissionDenied):
            access(dsn,credential,instance,action,scope)
    assert snapshot(dsn,user)==before
    with psycopg.connect(dsn,autocommit=True) as conn:
        decisions=conn.execute("SELECT action,outcome,content_scope FROM inspection_audit WHERE session_id=%s",
                               (credential.session_id,)).fetchall()
        assert ("READ_PRIVATE","ALLOWED","MODEL_IO") in decisions
        assert ("READ_PRIVATE","DENIED","COGNITION") in decisions
        assert ("CAPTURE_PRIVATE","ALLOWED","MODEL_IO") in decisions


def test_withdrawal_and_source_revocation_fence_all_sensitive_sessions(dsn):
    user,instance=seed(dsn)
    app,request,grant,credential=provision(dsn,user,instance)
    _,_,_,another=provision(dsn,user,instance,request=request,app=app)
    foreign,_=seed(dsn)
    with pytest.raises(PermissionDenied):
        call(dsn,revoke_inspection_consent,operator(foreign),grant.grant_id)
    revoke=RevokeInspection(action="revoke_inspection",grant_id=grant.grant_id)
    assert call(dsn,revoke_user_inspection_grant,app.token,revoke)
    assert not call(dsn,revoke_user_inspection_grant,app.token,revoke)
    replay=call(dsn,approve_inspection_grant,app.token,request)
    assert replay.replayed and replay.revoked and replay.expires_at==grant.expires_at
    for token in (credential,another):
        with pytest.raises(PermissionDenied):
            access(dsn,token,instance)
        with pytest.raises(PermissionDenied):
            access(dsn,token,instance,InspectionAction.CAPTURE_PRIVATE)
        assert call(dsn,inspect_instance,token.token,instance).mode=="FOREGROUND"
    _,_,next_grant,next_token=provision(dsn,user,instance,app=app)
    assert call(dsn,revoke_application_session,operator(user),app.session_id)
    with pytest.raises(PermissionDenied):
        access(dsn,next_token,instance)
    with pytest.raises(PermissionDenied):
        call(dsn,approve_inspection_grant,app.token,approval())
    with psycopg.connect(dsn,autocommit=True) as conn:
        row=conn.execute("SELECT revoked_by_kind,revoked_by_session_id FROM inspection_consents WHERE grant_id=%s",
                         (grant.grant_id,)).fetchone()
        assert row==("USER",app.session_id)
        assert conn.execute("SELECT revoked_at FROM inspection_consents WHERE grant_id=%s",
                            (next_grant.grant_id,)).fetchone()==(None,)


def test_user_application_approval_is_explicit_and_never_conversation_activity(dsn):
    user,instance=seed(dsn)
    app_credential=call(dsn,issue_application_session,operator(user),instance,1)
    before=snapshot(dsn,user)
    gateway=FakeGateway()
    app=AuthenticatedTextApplication(dsn,gateway)
    request=approval()
    def send(payload,token=app_credential.token):
        return app.handle(json.dumps({"token":token,"request":payload}).encode())
    payload=request.model_dump(mode="json")
    assert send({**payload,"instance_id":str(uuid4())})["code"]=="INVALID_REQUEST"
    assert send({**payload,"private_capture":"true"})["code"]=="INVALID_REQUEST"
    assert send({**payload,"content_scope":"MEMORY"})["code"]=="INVALID_REQUEST"
    assert send(payload,token="bad")["code"]=="NOT_AUTHORIZED"
    approved=send(payload)
    assert approved["type"]=="inspection_consent" and not approved["replayed"]
    assert send(payload)["replayed"]
    assert send({**payload,"private_export":True})["code"]=="CONFLICT"
    assert send({"action":"revoke_inspection","grant_id":approved["grant_id"]})["type"]=="inspection_consent_revoked"
    assert not gateway.calls
    assert snapshot(dsn,user)==before


def test_approved_inactive_inspection_and_operator_withdrawal(dsn):
    user,instance,other=seed(dsn,two=True)
    app,request,grant,credential=provision(dsn,user,instance)
    call(dsn,switch_persona,actor(user),SwitchPersonaCommand(
        expected_instance_id=instance,target_instance_id=other,expected_generation=1,
        idempotency_key=str(uuid4())))
    before=snapshot(dsn,user)
    assert call(dsn,inspect_instance,credential.token,instance).mode=="INACTIVE"
    assert access(dsn,credential,instance)
    gateway=FakeGateway()
    host=AuthenticatedTextApplication(dsn,gateway)
    other_app=call(dsn,issue_application_session,operator(user),other,2)
    revoke={"token":app.token,"request":{"action":"revoke_inspection","grant_id":str(grant.grant_id)}}
    assert host.handle(json.dumps({**revoke,"token":other_app.token}).encode())["code"]=="NOT_AUTHORIZED"
    assert host.handle(json.dumps(revoke).encode())["type"]=="inspection_consent_revoked"
    # This one action is withdrawal-only; the old app bearer remains unable
    # to access chat or approve a new grant on the inactive instance.
    assert host.handle(json.dumps({"token":app.token,"request":{"action":"status"}}).encode())["code"]=="NOT_AUTHORIZED"
    assert host.handle(json.dumps({"token":app.token,"request":approval().model_dump(mode="json")}).encode())["code"]=="NOT_AUTHORIZED"
    assert not gateway.calls
    assert not call(dsn,revoke_inspection_consent,operator(user),grant.grant_id)
    with pytest.raises(PermissionDenied):
        access(dsn,credential,instance)
    assert snapshot(dsn,user)==before


def test_consent_expiry_not_extended_by_provision_or_replay(dsn):
    user,instance=seed(dsn)
    app=call(dsn,issue_application_session,operator(user),instance,1,ttl_seconds=120)
    app,request,grant,credential=provision(dsn,user,instance,app=app)
    assert credential.expires_at<=grant.expires_at<=app.expires_at
    with psycopg.connect(dsn,autocommit=True) as conn:
        conn.execute("""UPDATE inspection_consents SET issued_at=clock_timestamp()-interval '20 minutes',
            expires_at=clock_timestamp()-interval '10 minutes' WHERE grant_id=%s""",(grant.grant_id,))
    with pytest.raises(PermissionDenied):
        access(dsn,credential,instance)
    replay=call(dsn,approve_inspection_grant,app.token,request)
    assert replay.replayed and replay.expires_at<grant.expires_at
    with pytest.raises(PermissionDenied):
        provision(dsn,user,instance,app=app,request=request)


def test_sensitive_read_fences_consent_withdrawal(dsn):
    user,instance=seed(dsn)
    _,_,grant,credential=provision(dsn,user,instance)
    inside=Event()
    release=Event()
    started=Event()
    def query(cur,identity):
        inside.set()
        if not release.wait(5):
            raise AssertionError("test failed to release guarded read")
        return identity
    def withdraw():
        started.set()
        return call(dsn,revoke_inspection_consent,operator(user),grant.grant_id)
    with ThreadPoolExecutor(max_workers=2) as pool:
        read=pool.submit(call,dsn,_authorized_read,credential.token,instance,
            InspectionAction.READ_PRIVATE,query,content_scope=InspectionContent.MODEL_IO)
        try:
            assert inside.wait(5)
            write=pool.submit(withdraw)
            assert started.wait(5)
            with psycopg.connect(dsn,autocommit=True) as conn:
                with pytest.raises(psycopg.errors.LockNotAvailable):
                    conn.execute("SELECT grant_id FROM inspection_consents WHERE grant_id=%s FOR UPDATE NOWAIT",
                                 (grant.grant_id,))
            assert not write.done()
        finally:
            release.set()
        assert read.result(timeout=5).session_id==credential.session_id
        assert write.result(timeout=5)
    with pytest.raises(PermissionDenied):
        access(dsn,credential,instance)


def test_maintenance_preserves_recent_audit_and_other_users(dsn):
    user,instance=seed(dsn)
    foreign,other=seed(dsn)
    _,_,grant,credential=provision(dsn,user,instance)
    _,_,foreign_grant,foreign_token=provision(dsn,foreign,other)
    # Backdate only synthetic test records, retaining valid 15-minute windows.
    with psycopg.connect(dsn,autocommit=True) as conn:
        conn.execute("""UPDATE inspection_consents SET issued_at=clock_timestamp()-interval '8 days 10 minutes',
            expires_at=clock_timestamp()-interval '8 days' WHERE grant_id IN (%s,%s)""",
            (grant.grant_id,foreign_grant.grant_id))
        conn.execute("""UPDATE inspection_sessions SET issued_at=clock_timestamp()-interval '8 days 10 minutes',
            expires_at=clock_timestamp()-interval '8 days' WHERE session_id IN (%s,%s)""",
            (credential.session_id,foreign_token.session_id))
        conn.execute("UPDATE inspection_audit SET recorded_at=clock_timestamp()-interval '8 days' WHERE session_id IN (%s,%s)",
                     (credential.session_id,foreign_token.session_id))
    # A recent denied read must prevent removal of the expired session.
    with pytest.raises(PermissionDenied):
        access(dsn,credential,instance)
    first=call(dsn,prune_inspection_state,operator(user),limit=1)
    assert first.audit_rows==1 and first.sessions==0 and first.consents==0
    with psycopg.connect(dsn,autocommit=True) as conn:
        conn.execute("UPDATE inspection_audit SET recorded_at=clock_timestamp()-interval '8 days' WHERE session_id=%s",
                     (credential.session_id,))
    result=call(dsn,prune_inspection_state,operator(user),limit=1)
    assert (result.audit_rows,result.sessions,result.consents)==(1,1,1)
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT count(*) FROM inspection_sessions WHERE session_id=%s",
                            (foreign_token.session_id,)).fetchone()==(1,)
        assert conn.execute("SELECT count(*) FROM inspection_consents WHERE grant_id=%s",
                            (foreign_grant.grant_id,)).fetchone()==(1,)
