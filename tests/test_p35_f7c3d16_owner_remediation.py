"""Real owner rebuild, stopped inference recovery and late SQL commit fences."""
from dataclasses import replace
from datetime import datetime,timezone,timedelta
from uuid import uuid4

import pytest
psycopg=pytest.importorskip("psycopg")
from psycopg.rows import dict_row

from persona_agent.application_host import AuthenticatedTextApplication
from persona_agent.admin_configuration import LocalConfigurationAuthority
from persona_agent.memory_removal_contracts import MemoryRemovalPlanRequest
from persona_agent.memory_cross_owner_contracts import CrossOwnerInventoryRequest
from persona_agent.memory_cross_owner import (preview_cross_owner_inventory,preview_cross_owner_review,
    apply_cross_owner_review)
from persona_agent.memory_owner_remediation_contracts import OwnerRemediationRequest
from persona_agent.memory_owner_remediation import (preview_owner_remediation,apply_owner_remediation,
    read_owner_remediation_receipt)
from persona_agent.memory_owner_remediation_restore import capture_remediation_checkpoint,remediation_schema_evidence
from persona_agent.retention_governance_contracts import SetRetentionPolicy
from persona_agent.runtime import PermissionDenied,VersionConflict
from persona_agent.restore_startup import startup_blockers
from persona_agent.emotion_state import read_emotion_state
from persona_agent.relationship_state import read_relationship_state
from persona_agent.conversation import respond_to_text,acknowledge_text_delivery
from persona_agent.operation_scheduler import configure_resource_pool
from persona_agent.summary_contracts import SUMMARY_RESOURCE,StaleSummary
from persona_agent.summary_memory import prepare_summary
from test_phase1_conversation import seed,call,actor,FakeGateway
from test_phase2_memory import turn
from test_phase2_affect import register,tick
from test_phase2_summaries import schedule,claim
from test_phase0_operations import isolate_operation_queue
from test_p35_f7c3d3_source_withdrawal import support_fixture,command,commit,revision
from test_p35_f7c3d4_memory_erasure_preparation import fixture,withdraw_all,preview,apply
from test_p35_f7c3d12_governance import record
from test_p35_f7c3d12_governance_contracts import policy_fields
from test_p35_f7c3d15_cross_owner_reconciliation import review_command
from test_p35_f7c3d7_memory_audit_restore import cli


def test_late_summary_and_goal_commit_rejects_withdrawn_evidence(dsn):
    uid,iid=seed(dsn)
    app=AuthenticatedTextApplication(dsn,FakeGateway())
    _,saved,rid,source,_=support_fixture(dsn,uid,iid,app)
    conv=source.conversation_id
    live=turn(dsn,uid,iid,conv,"Independent garden evidence.")
    auth=LocalConfigurationAuthority(uid,iid,uuid4())
    cmd=command(dsn,uid,iid,saved,rid,source)
    summary=uuid4()
    with psycopg.connect(dsn,autocommit=True) as conn:
        seqs=dict(conn.execute("SELECT turn_id,sequence FROM conversation_turns WHERE conversation_id=%s",
                               (conv,)).fetchall())
        lo,hi=seqs[source.turn_id],seqs[live.turn_id]
        def insert_summary(ids):
            conn.execute("""INSERT INTO conversation_summaries(summary_id,conversation_id,user_id,instance_id,
                start_sequence,end_sequence,first_turn_id,last_turn_id,source_digest,summary_text,model_id,source_turn_ids)
                VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,'synthetic summary','fixture',%s)""",
                (summary,conv,uid,iid,lo,hi,source.turn_id,live.turn_id,"0"*64,ids))
        with pytest.raises(psycopg.Error,match="withdrawn owner source"):
            with conn.transaction():
                insert_summary([source.turn_id,live.turn_id])
                assert commit(dsn,auth,cmd)["source_withdrawn"]
        assert revision(dsn,uid,iid)==cmd.expected_historical_revision+1
        assert conn.execute("SELECT count(*) FROM conversation_summaries WHERE summary_id=%s",(summary,)).fetchone()==(0,)
        # Migration 0154 checks inherited legacy summary dependencies first.
        with pytest.raises(psycopg.Error,match="withdrawn or excluded summary cannot create new derived evidence") as error:
            insert_summary(None)
        assert error.value.sqlstate=="P7501"
        assert conn.execute("SELECT count(*) FROM conversation_summaries WHERE summary_id=%s",(summary,)).fetchone()==(0,)
        # Exact new model-visible array excludes the withdrawn root, even
        # though the original range still spans it.
        insert_summary([live.turn_id])
        goal=uuid4()
        def insert_goal(source_turn,event):
            conn.execute("""INSERT INTO goal_records(goal_id,user_id,instance_id,depth,title,desired_outcome,
                success_criterion,horizon,source_conversation_id,source_turn_id,source_quote,created_event_id)
                VALUES(%s,%s,%s,0,'synthetic goal','outcome','criterion','OPEN',%s,%s,'fixture',%s)""",
                (goal,uid,iid,conv,source_turn,event))
        with pytest.raises(psycopg.Error,match="withdrawn owner source"):
            insert_goal(source.turn_id,source.event_id)
        insert_goal(live.turn_id,live.event_id)
        assert conn.execute("SELECT source_turn_id FROM goal_records WHERE goal_id=%s",(goal,)).fetchone()==(live.turn_id,)
        assert conn.execute("SELECT input_text FROM conversation_turns WHERE turn_id=%s",(source.turn_id,)).fetchone()[0]


def prepare_review(dsn,auth,target,owner,object_id):
    req=CrossOwnerInventoryRequest(target=target,expected_governance_revision=1)
    inventory=call(dsn,preview_cross_owner_inventory,auth,req)
    assert not inventory["blockers"],inventory
    group=next(g for g in inventory["owners"] if g["owner"]==owner)
    cmd=review_command(inventory,req,group)
    if owner=="RUNTIME":
        decisions=[d.model_copy(update={"disposition":"CANCEL_OR_REVALIDATE_REQUIRED"})
                   if d.identity.surface=="operation" and d.identity.object_id==object_id else d for d in cmd.decisions]
        cmd=cmd.model_copy(update={"decisions":tuple(decisions)})
    previewed=call(dsn,preview_cross_owner_review,auth,cmd)
    assert previewed["review_recordable"],previewed
    call(dsn,apply_cross_owner_review,auth,cmd,confirmed_sha256=previewed["approval_sha256"])
    return cmd


@pytest.fixture
def isolated_affect_subscriptions(dsn):
    """Keep earlier tests' global subscribers out of this bounded inventory.

    register() drains the preexisting outbox before adding two isolated
    consumers. Older enabled subscriptions otherwise receive every new
    input, generating hundreds of unrelated test-consumer delivery rows
    for this target. Preserve existing journal/delivery history and
    restore all previous subscription flags even if the test fails.
    """
    consumers=register(dsn)
    with psycopg.connect(dsn,autocommit=True) as conn:
        disabled=conn.execute("""UPDATE event_subscriptions SET enabled=false
            WHERE enabled AND NOT (consumer_id=ANY(%s))
            RETURNING consumer_id,event_type""",(list(consumers),)).fetchall()
    try:
        yield consumers
    finally:
        with psycopg.connect(dsn,autocommit=True) as conn,conn.transaction(),conn.cursor() as cur:
            cur.execute("UPDATE event_subscriptions SET enabled=false WHERE consumer_id=ANY(%s)",
                        (list(consumers),))
            cur.executemany("""UPDATE event_subscriptions SET enabled=true
                WHERE consumer_id=%s AND event_type=%s""",disabled)


@pytest.mark.parametrize("running",[False,True])
def test_confirmed_owner_reappraisal_and_stopped_summary_reconstruction(
        dsn,monkeypatch,running,isolated_affect_subscriptions):
    consumers=isolated_affect_subscriptions
    uid,iid,sibling=seed(dsn,two=True)
    _,_,auth,source,saved,change=fixture(dsn,uid,iid)
    conv=uuid4()
    # Complete each input before submitting the next: the Conversation
    # owner's latest-pending-input fence intentionally supersedes old turns.
    def delivered_input(text):
        item=turn(dsn,uid,iid,conv,text)
        reply=call(dsn,respond_to_text,actor(uid),item.turn_id,FakeGateway("Noted."),max_turns=1)
        delivered=call(dsn,acknowledge_text_delivery,actor(uid),reply.response_id)
        assert delivered.delivery_status=="DELIVERED"
        return item
    positive=delivered_input("Thank you.")
    negative=delivered_input("That was not helpful.")
    for i in range(3):
        turn(dsn,uid,iid,conv,f"Independent garden topic {i}")
    tick(dsn,consumers)
    mood=call(dsn,read_emotion_state,actor(uid),iid)
    relationship=call(dsn,read_relationship_state,actor(uid),iid)
    assert 0<mood.valence<.15 and relationship.rapport==pytest.approx(-.02)
    with psycopg.connect(dsn,autocommit=True) as conn:
        conn.execute("""INSERT INTO memory_claim_support(memory_id,version,conversation_id,source_turn_id,
            user_id,instance_id,source_quote) VALUES(%s,1,%s,%s,%s,%s,'That was not helpful.')""",
            (saved.memory_id,conv,negative.turn_id,uid,iid))
    call(dsn,configure_resource_pool,SUMMARY_RESOURCE,capacity_units=3,p0_reserved_units=1)
    job=schedule(dsn,uid,iid,conv,max_turns=2)
    assert job is not None
    original_lease=claim(dsn) if running else None
    if running:
        assert original_lease.operation_id==job.operation_id
        work=call(dsn,prepare_summary,original_lease)
        assert any(row["turn_id"]==negative.turn_id and row["source_eligible"] for row in work.turns)
    change=withdraw_all(dsn,auth,saved,change)
    assert commit(dsn,auth,command(dsn,uid,iid,saved,change.erasure_request_id,negative))["source_withdrawn"]
    change=change.model_copy(update={"expected_historical_revision":revision(dsn,uid,iid)})
    assert apply(dsn,auth,change,preview(dsn,auth,change))["identity_reserved"]
    target=MemoryRemovalPlanRequest(memory_id=saved.memory_id,erasure_request_id=change.erasure_request_id,
        requested_version=change.requested_version,preparation_request_id=change.request_id,
        expected_review_revision=1,expected_historical_revision=revision(dsn,uid,iid))
    record(dsn,auth,SetRetentionPolicy(**{**policy_fields(),"policy_ref":change.policy_ref}))
    baseline=call(dsn,capture_remediation_checkpoint,auth)
    assert baseline["owner_remediation_count"]==0
    receipts=[]
    for owner,oid,version in (("EMOTION",iid,mood.version),("RELATIONSHIP",iid,relationship.version)):
        review=prepare_review(dsn,auth,target,owner,oid)
        request=OwnerRemediationRequest(request_id=uuid4(),review_id=review.request_id,
            owner=owner,object_id=oid,expected_version=version)
        draft=call(dsn,preview_owner_remediation,auth,request)
        assert draft["remediation_allowed"],draft
        assert not draft["execution_authorized"] and not draft["remediation_committed"]
        code,body,err=cli(dsn,auth,["memory-owner-remediation-preview"],request.model_dump_json())
        assert code==0 and body["approval_sha256"]==draft["approval_sha256"],err
        with pytest.raises(PermissionDenied):
            call(dsn,apply_owner_remediation,auth,request,confirmed_sha256="0"*64)
        with pytest.raises(PermissionDenied):
            call(dsn,apply_owner_remediation,replace(auth,principal_id=uuid4()),request,
                 confirmed_sha256=draft["approval_sha256"])
        if owner=="EMOTION":
            # Failure after owner DML must roll the rebuilt projection back.
            import persona_agent.memory_owner_remediation as remediation
            def reject_event(*args,**kwargs):
                raise VersionConflict("fixture late receipt failure")
            with monkeypatch.context() as patch:
                patch.setattr(remediation,"_event",reject_event)
                with pytest.raises(VersionConflict,match="fixture late receipt failure"):
                    call(dsn,apply_owner_remediation,auth,request,confirmed_sha256=draft["approval_sha256"])
            assert call(dsn,preview_owner_remediation,auth,request)["approval_sha256"]==draft["approval_sha256"]
            with pytest.raises(PermissionDenied):
                call(dsn,read_owner_remediation_receipt,auth,request.request_id)
        result=call(dsn,apply_owner_remediation,auth,request,confirmed_sha256=draft["approval_sha256"])
        assert result["remediation_committed"] and result["outcome"]=="REAPPRAISED"
        assert not result["erasure_confirmed"] and not result["propagation_complete"]
        assert result["final_version"]==version+1
        assert call(dsn,apply_owner_remediation,auth,request,
                    confirmed_sha256=draft["approval_sha256"])["replayed"]
        assert call(dsn,read_owner_remediation_receipt,auth,request.request_id)["historical_only"]
        receipts.append(request)
    with psycopg.connect(dsn,autocommit=True) as conn:
        stored=conn.execute("""SELECT version,valence,evidence_revision,last_source_at
            FROM persona_emotion_state WHERE user_id=%s AND instance_id=%s""",(uid,iid)).fetchone()
        assert stored[0]==mood.version+1 and float(stored[1])>float(mood.valence)+.07
        assert stored[2]==target.expected_historical_revision and stored[3]==mood.last_source_at
        rel=conn.execute("""SELECT version,rapport,interaction_count,evidence_revision
            FROM relationship_state WHERE user_id=%s AND instance_id=%s""",(uid,iid)).fetchone()
        assert rel[0]==relationship.version+1 and float(rel[1])==pytest.approx(.06)
        assert rel[2]==relationship.interaction_count and rel[3]==target.expected_historical_revision
        assert conn.execute("SELECT count(*) FROM emotion_appraisals WHERE user_id=%s AND instance_id=%s",(uid,iid)).fetchone()==(2,)
        assert conn.execute("SELECT feedback FROM relationship_observations WHERE source_turn_id=%s",(negative.turn_id,)).fetchone()==("NEGATIVE",)
        version=conn.execute("SELECT version FROM operations WHERE operation_id=%s",(job.operation_id,)).fetchone()[0]
    review=prepare_review(dsn,auth,target,"RUNTIME",job.operation_id)
    request=OwnerRemediationRequest(request_id=uuid4(),review_id=review.request_id,
        owner="RUNTIME",object_id=job.operation_id,expected_version=version)
    draft=call(dsn,preview_owner_remediation,auth,request)
    assert draft["remediation_allowed"],draft
    result=call(dsn,apply_owner_remediation,auth,request,confirmed_sha256=draft["approval_sha256"])
    from persona_agent.operation_control import acknowledge_cancel,cancel_operation,CancelOperationCommand
    if running:
        assert result["outcome"]=="CANCEL_REQUESTED" and not result["operation_stop_confirmed"]
        call(dsn,acknowledge_cancel,original_lease)
    else:
        assert result["outcome"]=="CANCELLED" and result["operation_stop_confirmed"]
    assert not result["execution_authorized"]
    with pytest.raises(StaleSummary):
        schedule(dsn,uid,iid,conv,max_turns=2)
    replacement=schedule(dsn,uid,iid,conv,max_turns=2,retry_failed=True)
    assert replacement.operation_id!=job.operation_id and replacement.admission_attempt==job.admission_attempt+1
    lease=claim(dsn)
    assert lease.operation_id==replacement.operation_id
    work=call(dsn,prepare_summary,lease)
    assert not any(row["turn_id"]==negative.turn_id and row["source_eligible"] for row in work.turns)
    with psycopg.connect(dsn,autocommit=True) as conn:
        replacement_version=conn.execute("SELECT version FROM operations WHERE operation_id=%s",
            (replacement.operation_id,)).fetchone()[0]
    call(dsn,cancel_operation,actor(uid),CancelOperationCommand(operation_id=replacement.operation_id,
        expected_version=replacement_version,idempotency_key=str(uuid4())))
    call(dsn,acknowledge_cancel,lease)
    latest=call(dsn,capture_remediation_checkpoint,auth)
    assert latest["owner_remediation_count"]==3 and latest["checkpoint_sha256"]!=baseline["checkpoint_sha256"]
    code,body,err=cli(dsn,auth,["memory-governance-verify-v5","--expected-sha256",latest["checkpoint_sha256"]])
    assert code==0 and body["checkpoint_matches"] and not body["startup_authorized"],err
    with psycopg.connect(dsn,autocommit=True,row_factory=dict_row) as conn:
        assert startup_blockers(conn,full=True)==[]
        with pytest.raises(psycopg.Error,match="immutable"):
            conn.execute("DELETE FROM memory_owner_remediation_receipts WHERE request_id=%s",(request.request_id,))
        with conn.transaction(force_rollback=True):
            conn.execute("ALTER TABLE emotion_appraisals DISABLE TRIGGER zz_withdrawn_owner_emotion_appraisals")
            with conn.cursor() as cur,pytest.raises(VersionConflict,match="trigger"):
                remediation_schema_evidence(cur)
