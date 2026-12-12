"""Owner and native client tests for retention review and negative publisher authority."""
from dataclasses import replace
from uuid import UUID,uuid4
import pytest
psycopg=pytest.importorskip("psycopg")
from persona_agent.admin_configuration import LocalConfigurationAuthority
from persona_agent.local_admin_core import RetentionAdmin,PublishGrantAdmin,ClientError
from persona_agent.operator_publish_grant import (read_publish_grant,preview_publish_grant,
    apply_publish_grant_withdrawal,read_publish_grant_receipt)
from persona_agent.publish_grant_contracts import WithdrawPublishGrant
from persona_agent.procedure_state import publish_shared_procedure,read_shared_procedure,create_personalized_approach,read_personalized_approach
from persona_agent.runtime import PermissionDenied,VersionConflict,IdempotencyConflict
from persona_agent.application_host import AuthenticatedTextApplication
from test_phase1_conversation import call,FakeGateway
from test_phase3_procedures import seed,actor,publication,definition,variant_command
from test_p35_f7c3_retention_review import pending
from test_p35_f1_inspection import snapshot

def env(dsn,uid,iid):
    return {"PERSONA_ADMIN_DSN":dsn,"PERSONA_ADMIN_USER_ID":str(uid),
            "PERSONA_ADMIN_INSTANCE_ID":str(iid),"PERSONA_ADMIN_PRINCIPAL_ID":str(uuid4())}

def test_native_retention_client_exact_draft_and_historical_receipt(dsn):
    uid,_,iid=seed(dsn)
    app=AuthenticatedTextApplication(dsn,FakeGateway())
    _,_,saved,p=pending(dsn,uid,iid,app)
    client=RetentionAdmin(env(dsn,uid,iid))
    row=client.list()["records"][0]
    assert row["memory_id"]==str(saved.memory_id)
    v=client.prepare(row["memory_id"],row["erasure_request_id"],row["requested_version"],
                     row["review_revision"],"POLICY_UNAPPROVED")
    assert client.pending.digest==v["approval_sha256"]
    with pytest.raises(ClientError):
        client.apply()
    with pytest.raises(ClientError):
        client.prepare(row["memory_id"],row["erasure_request_id"],2,0,"POLICY_UNAPPROVED")
    rid=client.pending.request_id
    receipt=client.apply(confirmed=True)
    assert receipt["review_revision"]==1 and not receipt["erasure_confirmed"]
    assert client.apply(confirmed=True)["replayed"]
    client.discard()
    assert client.receipt(rid)["event_id"]==receipt["event_id"]
    assert client.list()["records"][0]["blocker"]=="POLICY_UNAPPROVED"
    stale=client.prepare(row["memory_id"],row["erasure_request_id"],2,0,"POLICY_UNAPPROVED")
    assert not stale["expected_revision_matches"] and client.pending.digest is None
    with pytest.raises(ClientError):
        client.apply(confirmed=True)

def test_publisher_withdrawal_scoped_exact_and_preserves_history(dsn):
    uid,persona,iid=seed(dsn,grant=True)
    other,_,other_iid=seed(dsn,persona_id=persona,grant=True)
    foreign,other_persona,foreign_iid=seed(dsn,grant=True)
    sibling=uuid4()
    with psycopg.connect(dsn,autocommit=True) as conn:
        # One instance per (user, persona definition). A sibling instance
        # must use a different definition, with an independently scoped grant.
        with conn.transaction():
            conn.execute("INSERT INTO persona_instances(id,user_id,persona_id,label) VALUES(%s,%s,%s,'Sibling')",
                         (sibling,uid,other_persona))
            conn.execute("INSERT INTO procedure_publish_grants(user_id,persona_id,granted_by) VALUES(%s,%s,'test platform administrator')",
                         (uid,other_persona))
    conv=uuid4()
    template=uuid4()
    command=publication(dsn,uid,persona,iid,conv,template,0,definition())
    published=call(dsn,publish_shared_procedure,actor(uid),command)
    variant=variant_command(dsn,uid,iid,conv,template,1)
    call(dsn,create_personalized_approach,actor(uid),variant)
    next_command=publication(dsn,uid,persona,iid,conv,template,1,definition(suffix=" v2"))
    admin=PublishGrantAdmin(env(dsn,uid,iid))
    auth=admin.authority
    current=admin.read()
    assert current["affected_instance_count"]==1 and current["target"]["status"]=="ACTIVE"
    # The same user's other definition has an independent publishing grant.
    sibling_auth=replace(auth,instance_id=sibling)
    sibling_grant=call(dsn,read_publish_grant,sibling_auth)
    assert sibling_grant["persona_id"]==str(other_persona)
    assert sibling_grant["target"]["status"]=="ACTIVE"
    assert sibling_grant["target"]["grant_id"]!=current["target"]["grant_id"]
    assert call(dsn,read_publish_grant,replace(auth,user_id=other,instance_id=other_iid))["target"]["grant_id"]!=current["target"]["grant_id"]
    with pytest.raises(PermissionDenied):
        call(dsn,read_publish_grant,replace(auth,instance_id=foreign_iid))
    draft=admin.prepare(persona,current["target"]["grant_id"],1)
    cmd=WithdrawPublishGrant.model_validate(draft["change"])
    for wrong in (actor(uid),sibling_auth,replace(auth,user_id=foreign,instance_id=foreign_iid)):
        with pytest.raises(PermissionDenied):
            call(dsn,preview_publish_grant,wrong,cmd)
    with pytest.raises(PermissionDenied):
        call(dsn,apply_publish_grant_withdrawal,replace(auth,principal_id=uuid4()),cmd,
             confirmed_sha256=draft["approval_sha256"])
    with pytest.raises(ClientError):
        admin.apply()
    before=snapshot(dsn,uid)
    r=admin.apply(confirmed=True)
    assert r["result_status"]=="WITHDRAWN" and r["result_version"]==2
    after=snapshot(dsn,uid)
    assert after[:2]==before[:2] and after[3:]==before[3:] and after[2][0]==before[2][0]+1
    assert admin.apply(confirmed=True)["replayed"]
    assert admin.receipt()["event_id"]==r["event_id"]
    with pytest.raises(PermissionDenied):
        call(dsn,read_publish_grant_receipt,replace(auth,instance_id=sibling),cmd.request_id)
    altered=cmd.model_copy(update={"grant_id":uuid4()})
    bad=call(dsn,preview_publish_grant,auth,altered)
    with pytest.raises(IdempotencyConflict):
        call(dsn,apply_publish_grant_withdrawal,auth,altered,confirmed_sha256=bad["approval_sha256"])
    with pytest.raises(PermissionDenied,match="grant"):
        call(dsn,publish_shared_procedure,actor(uid),next_command)
    assert call(dsn,publish_shared_procedure,actor(uid),command).replayed
    assert call(dsn,read_shared_procedure,actor(uid),iid,template).version==1
    assert call(dsn,read_personalized_approach,actor(uid),iid,variant.variant_id).template_version==1
    assert call(dsn,read_publish_grant,auth)["target"]["status"]=="WITHDRAWN"
    assert call(dsn,read_publish_grant,sibling_auth)==sibling_grant
    stale=cmd.model_copy(update={"request_id":uuid4()})
    stale_preview=call(dsn,preview_publish_grant,auth,stale)
    assert not stale_preview["eligible"] and not stale_preview["expected_version_matches"]
    with pytest.raises(VersionConflict):
        call(dsn,apply_publish_grant_withdrawal,auth,stale,confirmed_sha256=stale_preview["approval_sha256"])
    # The other user can still publish a new version of the shared definition.
    other_cmd=publication(dsn,other,persona,other_iid,uuid4(),template,1,definition(suffix=" other"))
    assert call(dsn,publish_shared_procedure,actor(other),other_cmd).revision==2
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT active FROM procedure_publish_grants WHERE user_id=%s AND persona_id=%s",
                            (uid,persona)).fetchone()==(False,)
        assert conn.execute("SELECT e.event_type FROM events e JOIN outbox o USING(event_id) WHERE e.event_id=%s",
                            (r["event_id"],)).fetchone()==("procedure.publish_grant.withdrawn.v1",)
        with pytest.raises(psycopg.Error):
            conn.execute("UPDATE procedure_publish_grants SET active=true WHERE user_id=%s AND persona_id=%s",(uid,persona))
        with pytest.raises(psycopg.Error):
            conn.execute("DELETE FROM procedure_publish_grant_withdrawals WHERE user_id=%s AND persona_id=%s",(uid,persona))


def test_publication_waiting_for_withdrawal_cannot_commit(dsn,monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    import time
    import persona_agent.operator_publish_grant as owner
    uid,persona,iid=seed(dsn,grant=True)
    publication_cmd=publication(dsn,uid,persona,iid,uuid4(),uuid4(),0,definition())
    auth=LocalConfigurationAuthority(uid,iid,uuid4())
    current=call(dsn,read_publish_grant,auth)
    cmd=WithdrawPublishGrant(request_id=uuid4(),persona_id=persona,
                             grant_id=UUID(current["target"]["grant_id"]),expected_version=1)
    preview=call(dsn,preview_publish_grant,auth,cmd)
    held,release=Event(),Event()
    original=owner._publish
    def pause_after_negative_state(*args,**kwargs):
        held.set()
        if not release.wait(10):
            raise AssertionError("withdrawal test barrier expired")
        return original(*args,**kwargs)
    monkeypatch.setattr(owner,"_publish",pause_after_negative_state)
    app_name="publisher-race-"+uuid4().hex
    def publish():
        with psycopg.connect(dsn,autocommit=True,application_name=app_name) as conn:
            return publish_shared_procedure(conn,actor(uid),publication_cmd)
    with ThreadPoolExecutor(max_workers=2) as pool:
        withdrawing=pool.submit(call,dsn,apply_publish_grant_withdrawal,auth,cmd,
                                confirmed_sha256=preview["approval_sha256"])
        try:
            assert held.wait(5)
            publishing=pool.submit(publish)
            blocked=False
            deadline=time.monotonic()+5
            with psycopg.connect(dsn,autocommit=True) as conn:
                while time.monotonic()<deadline:
                    blocked=conn.execute("""SELECT EXISTS(SELECT 1 FROM pg_stat_activity
                        WHERE application_name=%s AND wait_event_type='Lock'
                          AND query LIKE '%%FROM procedure_publish_grants%%')""",(app_name,)).fetchone()[0]
                    if blocked or publishing.done():
                        break
                    time.sleep(.025)
            assert blocked, "publisher must wait on the exact grant row"
        finally:
            release.set()
        assert withdrawing.result(timeout=10)["result_status"]=="WITHDRAWN"
        with pytest.raises(PermissionDenied,match="grant"):
            publishing.result(timeout=10)
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT count(*) FROM procedure_templates WHERE template_id=%s",
                            (publication_cmd.template_id,)).fetchone()==(0,)
