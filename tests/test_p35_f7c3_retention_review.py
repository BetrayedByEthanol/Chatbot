"""Actual owner request, scoped immutable review and inactive operator health."""
from dataclasses import replace
from uuid import UUID,uuid4
import pytest
psycopg=pytest.importorskip("psycopg")
from persona_agent.admin_configuration import LocalConfigurationAuthority
from persona_agent.operator_retention import (list_retention_requests,preview_retention_review,
    apply_retention_review,read_retention_receipt)
from persona_agent.retention_contracts import RetentionReview
from persona_agent.operator_health import read_operator_health
from persona_agent.application_host import AuthenticatedTextApplication
from persona_agent.runtime import PermissionDenied,VersionConflict,IdempotencyConflict
from persona_agent.lifecycle import SwitchPersonaCommand,switch_persona
from persona_agent.memory import search_memories
from test_phase1_conversation import seed,call,actor,FakeGateway
from test_mvp07a_application import provision,invoke
from test_p35_f5c1_operational_admin import change,preview,approve,read
from test_p35_f5d_private_admin import saved_memory
from test_p35_f1_inspection import snapshot

def pending(dsn,uid,iid,app):
    cred=provision(dsn,uid,iid)
    source,saved=saved_memory(dsn,uid,iid,cred.conversation_id)
    assert approve(app,cred,preview(app,cred,change("RETRACT_MEMORY",saved.memory_id,1)))["result_status"]=="RETRACTED"
    p=preview(app,cred,change("REQUEST_MEMORY_ERASURE",saved.memory_id,2))
    assert approve(app,cred,p)["result_status"]=="ERASURE_PENDING"
    return cred,source,saved,p

def test_review_is_scoped_versioned_and_never_certifies_erasure(dsn):
    uid,iid,other=seed(dsn,two=True)
    foreign,fid=seed(dsn)
    app=AuthenticatedTextApplication(dsn,FakeGateway())
    cred,source,saved,p=pending(dsn,uid,iid,app)
    _,_,foreign_saved,_=pending(dsn,foreign,fid,app)
    auth=LocalConfigurationAuthority(uid,iid,uuid4())
    records=call(dsn,list_retention_requests,auth,limit=1)
    assert [r["memory_id"] for r in records["records"]]==[str(saved.memory_id)]
    assert records["next_after"] is None
    assert records["records"][0]["blocker"]=="NOT_REVIEWED"
    assert call(dsn,list_retention_requests,auth,after=saved.memory_id)["records"]==[]
    cmd=RetentionReview(request_id=uuid4(),memory_id=saved.memory_id,erasure_request_id=UUID(p["request_id"]),
                        requested_version=2,expected_review_revision=0,blocker="POLICY_UNAPPROVED")
    draft=call(dsn,preview_retention_review,auth,cmd)
    assert draft["expected_revision_matches"] and not draft["erasure_confirmed"]
    for wrong in (actor(uid),replace(auth,instance_id=other),replace(auth,user_id=foreign,instance_id=fid)):
        with pytest.raises(PermissionDenied):
            call(dsn,preview_retention_review,wrong,cmd)
    with pytest.raises(PermissionDenied):
        call(dsn,apply_retention_review,replace(auth,principal_id=uuid4()),cmd,confirmed_sha256=draft["approval_sha256"])
    before=snapshot(dsn,uid)
    r=call(dsn,apply_retention_review,auth,cmd,confirmed_sha256=draft["approval_sha256"])
    assert r["review_revision"]==1 and not r["erasure_confirmed"] and not r["policy_enforced"]
    after=snapshot(dsn,uid)
    assert after[:2]==before[:2] and after[3:]==before[3:]
    assert after[2][0]==before[2][0]+1  # one durable governance event, no execution
    assert call(dsn,apply_retention_review,auth,cmd,confirmed_sha256=draft["approval_sha256"])["replayed"]
    with pytest.raises(PermissionDenied):
        call(dsn,read_retention_receipt,replace(auth,principal_id=uuid4()),cmd.request_id)
    altered=cmd.model_copy(update={"inventory_ref":uuid4()})
    d=call(dsn,preview_retention_review,auth,altered)
    with pytest.raises(IdempotencyConflict):
        call(dsn,apply_retention_review,auth,altered,confirmed_sha256=d["approval_sha256"])
    stale=cmd.model_copy(update={"request_id":uuid4()})
    d=call(dsn,preview_retention_review,auth,stale)
    with pytest.raises(VersionConflict):
        call(dsn,apply_retention_review,auth,stale,confirmed_sha256=d["approval_sha256"])
    target=read(app,cred,"MEMORY",saved.memory_id)["target"]
    assert target["erasure_status"]=="PENDING_RETENTION_REVIEW" and target["erasure_review_blocker"]=="POLICY_UNAPPROVED"
    assert target["erasure_review_revision"]==1 and not target["current"]
    assert call(dsn,search_memories,actor(uid),iid,"favorite drink")==()
    assert invoke(app,cred,"retention-apply")["code"]=="INVALID_REQUEST"
    # Historical review is still allowed after switching, with no activation.
    call(dsn,switch_persona,actor(uid),SwitchPersonaCommand(expected_instance_id=iid,
        target_instance_id=other,expected_generation=1,idempotency_key=str(uuid4())))
    before=snapshot(dsn,uid)
    cmd2=cmd.model_copy(update={"request_id":uuid4(),"expected_review_revision":1,
        "blocker":"OWNER_ERASURE_CONTRACT_MISSING","policy_ref":uuid4(),"inventory_ref":uuid4()})
    d=call(dsn,preview_retention_review,auth,cmd2)
    r2=call(dsn,apply_retention_review,auth,cmd2,confirmed_sha256=d["approval_sha256"])
    assert r2["review_revision"]==2 and not r2["propagation_complete"]
    assert call(dsn,read_retention_receipt,auth,cmd.request_id)["current_review_revision"]==2
    health=call(dsn,read_operator_health,auth)
    assert health["mode"]=="INACTIVE" and health["generation"] is None
    assert health["persona_configuration"]["target_id"]==str(iid)
    assert health["global_pool_usage"]=="NOT_AUTHORIZED_BY_SCOPE"
    assert call(dsn,read_operator_health,replace(auth,instance_id=other))["mode"]=="FOREGROUND"
    with pytest.raises(PermissionDenied):
        call(dsn,read_operator_health,replace(auth,instance_id=fid))
    after=snapshot(dsn,uid)
    assert after[:2]==before[:2] and after[3:]==before[3:]
    assert after[2][0]==before[2][0]+1  # one durable governance event, no execution
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT count(*) FROM memory_revisions WHERE memory_id=%s",(saved.memory_id,)).fetchone()==(2,)
        assert conn.execute("SELECT count(*) FROM conversation_turns WHERE turn_id=%s",(source.turn_id,)).fetchone()==(1,)
        assert conn.execute("SELECT status FROM memory_erasure_requests WHERE memory_id=%s",(saved.memory_id,)).fetchone()==("PENDING_RETENTION_REVIEW",)
        assert conn.execute("SELECT count(*) FROM memory_retention_reviews WHERE memory_id=%s",(foreign_saved.memory_id,)).fetchone()==(0,)
        assert conn.execute("SELECT e.event_type FROM events e JOIN outbox o USING(event_id) WHERE e.event_id=%s",(r2["event_id"],)).fetchone()==("memory.retention.reviewed.v1",)
        with pytest.raises(psycopg.Error):
            conn.execute("DELETE FROM memory_retention_reviews WHERE memory_id=%s",(saved.memory_id,))


def test_trusted_retention_cli_exact_roundtrip(dsn):
    from io import StringIO
    import json
    from persona_agent.admin_cli import main
    uid,iid=seed(dsn)
    app=AuthenticatedTextApplication(dsn,FakeGateway())
    _,_,saved,p=pending(dsn,uid,iid,app)
    env={"PERSONA_ADMIN_DSN":dsn,"PERSONA_ADMIN_USER_ID":str(uid),
         "PERSONA_ADMIN_INSTANCE_ID":str(iid),"PERSONA_ADMIN_PRINCIPAL_ID":str(uuid4())}
    def cli(args,raw=""):
        out,err=StringIO(),StringIO()
        assert main(args,env=env,stdin=StringIO(raw),stdout=out,stderr=err)==0,err.getvalue()
        return json.loads(out.getvalue())
    rows=cli(["retention-list","--limit","1"])
    assert rows["records"][0]["memory_id"]==str(saved.memory_id)
    cmd=RetentionReview(request_id=uuid4(),memory_id=saved.memory_id,erasure_request_id=UUID(p["request_id"]),
                        requested_version=2,expected_review_revision=0,blocker="POLICY_UNAPPROVED")
    draft=cli(["retention-preview"],cmd.model_dump_json())
    r=cli(["retention-apply","--confirm",draft["approval_sha256"]],cmd.model_dump_json())
    assert r["review_revision"]==1 and not r["erasure_confirmed"]
    assert cli(["retention-receipt","--request",str(cmd.request_id)])["event_id"]==r["event_id"]
    assert cli(["health","--limit","1"])["mode"]=="FOREGROUND"
