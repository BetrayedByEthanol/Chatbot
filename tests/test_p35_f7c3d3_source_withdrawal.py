"""Scoped source withdrawal against real Memory and cross-owner lineage."""
from dataclasses import replace
from io import StringIO
import json
from uuid import UUID,uuid4

import pytest
psycopg=pytest.importorskip("psycopg")
from psycopg.rows import dict_row
from persona_agent.admin_configuration import LocalConfigurationAuthority
from persona_agent.admin_cli import main
from persona_agent.application_host import AuthenticatedTextApplication
from persona_agent.conversation import (prepare_text_context,commit_text_response,lookup_response,
    acknowledge_text_delivery,respond_to_text)
from persona_agent.conversation_contracts import ModelReply,InvalidatedResponse,StaleHistoricalContext
from persona_agent.memory import admit_memory
from persona_agent.memory_erasure_contracts import MemoryErasurePlanRequest
from persona_agent.memory_erasure_planning import preview_memory_erasure_plan
from persona_agent.memory_read_policy import summary_range_current_sql
from persona_agent.raw_context import eligible_turn_ids,OMITTED_USER
from persona_agent.runtime import PermissionDenied,VersionConflict,IdempotencyConflict
from persona_agent.source_withdrawal import (preview_source_withdrawal,apply_source_withdrawal,
    read_source_withdrawal_receipt)
from persona_agent.source_withdrawal_contracts import WithdrawMemorySource
from test_phase1_conversation import seed,call,actor,FakeGateway
from test_phase2_memory import turn,candidate
from test_p35_f5d_private_admin import saved_memory
from test_mvp07a_application import provision,invoke
from test_p35_f5c1_operational_admin import change,preview,approve
from test_p35_f7c3_retention_review import pending
from test_p35_f1_inspection import snapshot
from test_phase0_operations import isolate_operation_queue

SUPPORT="The tea I mentioned is still my favorite."
INDEPENDENT="I planted a rose."

def revision(dsn,uid,iid):
    with psycopg.connect(dsn,autocommit=True) as conn:
        return conn.execute("SELECT revision FROM historical_recall_revisions WHERE user_id=%s AND instance_id=%s",
                            (uid,iid)).fetchone()[0]

def request_erasure(app,cred,saved):
    assert approve(app,cred,preview(app,cred,change("RETRACT_MEMORY",saved.memory_id,1)))["result_version"]==2
    p=preview(app,cred,change("REQUEST_MEMORY_ERASURE",saved.memory_id,2))
    assert approve(app,cred,p)["result_status"]=="ERASURE_PENDING"
    return UUID(p["request_id"])

def command(dsn,uid,iid,saved,rid,source):
    return WithdrawMemorySource(request_id=uuid4(),memory_id=saved.memory_id,
        erasure_request_id=rid,requested_version=2,conversation_id=source.conversation_id,
        source_turn_id=source.turn_id,expected_historical_revision=revision(dsn,uid,iid),
        disposition="WITHDRAW_ENTIRE_TURN",authorization_ref=uuid4(),disposition_ref=uuid4())

def commit(dsn,auth,cmd):
    p=call(dsn,preview_source_withdrawal,auth,cmd)
    assert p["eligible"],p
    return call(dsn,apply_source_withdrawal,auth,cmd,confirmed_sha256=p["approval_sha256"])

def support_fixture(dsn,uid,iid,app):
    cred=provision(dsn,uid,iid)
    original,saved=saved_memory(dsn,uid,iid,cred.conversation_id)
    conv=uuid4()
    source=turn(dsn,uid,iid,conv,SUPPORT)
    # Actual source and scoped support relation; fixture only, no production
    # authority to manufacture support. This source is not itself a revision.
    with psycopg.connect(dsn,autocommit=True) as conn:
        conn.execute("""INSERT INTO memory_claim_support(memory_id,version,conversation_id,source_turn_id,
                     user_id,instance_id,source_quote) VALUES(%s,1,%s,%s,%s,%s,%s)""",
                     (saved.memory_id,conv,source.turn_id,uid,iid,SUPPORT))
    reply=call(dsn,respond_to_text,actor(uid),source.turn_id,FakeGateway("Noted."),max_turns=1)
    call(dsn,acknowledge_text_delivery,actor(uid),reply.response_id)
    rid=request_erasure(app,cred,saved)
    return cred,saved,rid,source,reply

def sources(dsn,uid,iid,conv,*ids):
    with psycopg.connect(dsn,autocommit=True,row_factory=dict_row) as conn:
        with conn.cursor() as cur:
            return eligible_turn_ids(cur,uid,iid,conv,ids)

def test_exact_support_withdrawal_fences_late_response_and_owner_reads(dsn):
    uid,iid,sibling=seed(dsn,two=True)
    foreign,fid=seed(dsn)
    app=AuthenticatedTextApplication(dsn,FakeGateway())
    cred,saved,rid,source,reply=support_fixture(dsn,uid,iid,app)
    conv=source.conversation_id
    independent=turn(dsn,uid,iid,conv,INDEPENDENT)
    independent_reply=call(dsn,respond_to_text,actor(uid),independent.turn_id,FakeGateway("Good progress."),max_turns=1)
    call(dsn,acknowledge_text_delivery,actor(uid),independent_reply.response_id)
    fresh=turn(dsn,uid,iid,conv,"Explain basic garden care.")
    context=call(dsn,prepare_text_context,actor(uid),fresh.turn_id)
    assert source.turn_id in context.raw_context_fence.source_turn_ids
    assert sources(dsn,uid,iid,conv,source.turn_id,independent.turn_id)=={source.turn_id,independent.turn_id}
    auth=LocalConfigurationAuthority(uid,iid,uuid4())
    cmd=command(dsn,uid,iid,saved,rid,source)
    before=snapshot(dsn,uid)
    p=call(dsn,preview_source_withdrawal,auth,cmd)
    assert p["eligible"] and p["whole_turn_exclusion"] and not p["erasure_confirmed"]
    assert snapshot(dsn,uid)==before
    for wrong in (actor(uid),replace(auth,instance_id=sibling),replace(auth,user_id=foreign,instance_id=fid)):
        with pytest.raises(PermissionDenied):
            call(dsn,preview_source_withdrawal,wrong,cmd)
    with pytest.raises(PermissionDenied):
        call(dsn,preview_source_withdrawal,auth,cmd.model_copy(update={"source_turn_id":independent.turn_id}))
    with pytest.raises(PermissionDenied):
        call(dsn,apply_source_withdrawal,replace(auth,principal_id=uuid4()),cmd,
             confirmed_sha256=p["approval_sha256"])
    receipt=call(dsn,apply_source_withdrawal,auth,cmd,confirmed_sha256=p["approval_sha256"])
    assert receipt["historical_revision"]==cmd.expected_historical_revision+1
    assert receipt["source_withdrawn"] and not receipt["source_text_deleted"]
    assert not receipt["erasure_confirmed"] and not receipt["propagation_complete"]
    assert revision(dsn,uid,iid)==receipt["historical_revision"]
    assert call(dsn,apply_source_withdrawal,auth,cmd,confirmed_sha256=p["approval_sha256"])["replayed"]
    assert call(dsn,read_source_withdrawal_receipt,auth,cmd.request_id)["event_id"]==receipt["event_id"]
    with pytest.raises(PermissionDenied):
        call(dsn,read_source_withdrawal_receipt,replace(auth,principal_id=uuid4()),cmd.request_id)
    altered=cmd.model_copy(update={"authorization_ref":uuid4()})
    pd=call(dsn,preview_source_withdrawal,auth,altered)
    with pytest.raises(IdempotencyConflict):
        call(dsn,apply_source_withdrawal,auth,altered,confirmed_sha256=pd["approval_sha256"])
    stale=cmd.model_copy(update={"request_id":uuid4()})
    assert call(dsn,preview_source_withdrawal,auth,stale)["blocker"]=="HISTORICAL_REVISION_CHANGED"
    assert sources(dsn,uid,iid,conv,source.turn_id,independent.turn_id)=={independent.turn_id}
    with pytest.raises(StaleHistoricalContext):
        call(dsn,commit_text_response,actor(uid),context,ModelReply(model_id="stale",text="Old tea."),model_generated=True)
    assert call(dsn,lookup_response,actor(uid),fresh.turn_id) is None
    with pytest.raises(InvalidatedResponse):
        call(dsn,lookup_response,actor(uid),source.turn_id)
    assert call(dsn,lookup_response,actor(uid),independent.turn_id).response_id==independent_reply.response_id
    ctx=call(dsn,prepare_text_context,actor(uid),fresh.turn_id)
    assert SUPPORT not in [m.content for m in ctx.messages] and OMITTED_USER in [m.content for m in ctx.messages]
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT input_text FROM conversation_turns WHERE turn_id=%s",(source.turn_id,)).fetchone()==(SUPPORT,)
        assert conn.execute("SELECT delivery_status FROM conversation_responses WHERE response_id=%s",(reply.response_id,)).fetchone()==("DELIVERED",)
        assert conn.execute("SELECT status FROM memory_erasure_requests WHERE memory_id=%s",(saved.memory_id,)).fetchone()==("PENDING_RETENTION_REVIEW",)
        assert conn.execute("""SELECT extraction_source_current(%s,%s,%s,%s),
                         workflow_source_current(%s,%s,%s,%s,NULL),
                         response_lineage_current(%s,%s,%s)""",(uid,iid,conv,source.turn_id,
                         uid,iid,conv,source.turn_id,reply.response_id,uid,iid)).fetchone()==(False,False,False)
        assert conn.execute("SELECT count(*) FROM outbox WHERE event_id=%s",(UUID(receipt["event_id"]),)).fetchone()==(1,)
        with pytest.raises(psycopg.Error):
            conn.execute("DELETE FROM memory_source_withdrawals WHERE request_id=%s",(cmd.request_id,))
    # Direct admission with a new slot cannot revive the withdrawn input.
    other=candidate(iid,conv,source,kind="FACT",predicate="test_source",value="tea",quote=SUPPORT)
    with pytest.raises(PermissionDenied):
        call(dsn,admit_memory,actor(uid),other)
    # Old binary / delayed writer defense: no new support row from withdrawn source.
    with psycopg.connect(dsn,autocommit=True) as conn:
        with pytest.raises(psycopg.Error,match="withdrawn Memory source"):
            conn.execute("""INSERT INTO memory_claim_support(memory_id,version,conversation_id,source_turn_id,
                user_id,instance_id,source_quote) VALUES(%s,2,%s,%s,%s,%s,%s)""",
                (saved.memory_id,conv,source.turn_id,uid,iid,SUPPORT))
    plan=call(dsn,preview_memory_erasure_plan,auth,MemoryErasurePlanRequest(
        memory_id=saved.memory_id,erasure_request_id=rid,requested_version=2))
    assert str(source.turn_id) in plan["withdrawn_source_turn_ids"]
    assert {"source_turn_id":str(source.turn_id),"conversation_id":str(conv),
            "withdrawn":True,"direct_revision_or_support":True} in plan["source_candidates"]
    assert SUPPORT not in json.dumps(plan)
    assert invoke(app,cred,"source-withdrawal-apply")["code"]=="INVALID_REQUEST"

def test_known_shared_active_memory_blocks_whole_turn(dsn):
    uid,iid=seed(dsn)
    app=AuthenticatedTextApplication(dsn,FakeGateway())
    cred=provision(dsn,uid,iid)
    conv=cred.conversation_id
    source=turn(dsn,uid,iid,conv,"My favorite drink is tea. I drive a Toyota Camry.")
    saved=call(dsn,admit_memory,actor(uid),candidate(iid,conv,source))
    other=call(dsn,admit_memory,actor(uid),candidate(iid,conv,source,kind="FACT",
        predicate="car",value="Toyota Camry",quote="I drive a Toyota Camry."))
    rid=request_erasure(app,cred,saved)
    auth=LocalConfigurationAuthority(uid,iid,uuid4())
    cmd=command(dsn,uid,iid,saved,rid,source)
    p=call(dsn,preview_source_withdrawal,auth,cmd)
    assert p["shared_active_memory_detected"] and not p["eligible"]
    assert p["blocker"]=="SHARED_ACTIVE_MEMORY_REQUIRES_SEPARATE_RESOLUTION"
    before=snapshot(dsn,uid)
    with pytest.raises(VersionConflict):
        call(dsn,apply_source_withdrawal,auth,cmd,confirmed_sha256=p["approval_sha256"])
    assert snapshot(dsn,uid)==before
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT record_status,version FROM memory_records WHERE memory_id=%s",(other.memory_id,)).fetchone()==("ACTIVE",1)
        assert conn.execute("SELECT source_not_withdrawn(%s,%s,%s)",(uid,iid,source.turn_id)).fetchone()==(True,)

def test_pending_input_withdrawal_and_cli_receipt(dsn):
    uid,iid=seed(dsn)
    app=AuthenticatedTextApplication(dsn,FakeGateway())
    cred,source,saved,p=pending(dsn,uid,iid,app)
    # Raw retraction alone preserves current authenticated input semantics.
    context=call(dsn,prepare_text_context,actor(uid),source.turn_id)
    auth=LocalConfigurationAuthority(uid,iid,uuid4())
    cmd=command(dsn,uid,iid,saved,UUID(p["request_id"]),source)
    env={"PERSONA_ADMIN_DSN":dsn,"PERSONA_ADMIN_USER_ID":str(uid),
         "PERSONA_ADMIN_INSTANCE_ID":str(iid),"PERSONA_ADMIN_PRINCIPAL_ID":str(auth.principal_id)}
    def cli(args,body=""):
        out,err=StringIO(),StringIO()
        assert main(args,env=env,stdin=StringIO(body),stdout=out,stderr=err)==0,err.getvalue()
        return json.loads(out.getvalue())
    draft=cli(["source-withdrawal-preview"],cmd.model_dump_json())
    assert draft["eligible"]
    receipt=cli(["source-withdrawal-apply","--confirm",draft["approval_sha256"]],cmd.model_dump_json())
    assert cli(["source-withdrawal-receipt","--request",str(cmd.request_id)])["event_id"]==receipt["event_id"]
    with pytest.raises(StaleHistoricalContext,match="withdrawn"):
        call(dsn,prepare_text_context,actor(uid),source.turn_id)
    with pytest.raises(StaleHistoricalContext,match="withdrawn"):
        call(dsn,commit_text_response,actor(uid),context,ModelReply(model_id="stale",text="Old reply."),model_generated=True)
    assert call(dsn,lookup_response,actor(uid),source.turn_id) is None


def test_delayed_support_transaction_cannot_commit_after_withdrawal(dsn):
    uid,iid=seed(dsn)
    app=AuthenticatedTextApplication(dsn,FakeGateway())
    _,saved,rid,source,_=support_fixture(dsn,uid,iid,app)
    auth=LocalConfigurationAuthority(uid,iid,uuid4())
    cmd=command(dsn,uid,iid,saved,rid,source)
    # Insert begins while the source is still eligible. The late constraint
    # trigger must see the withdrawal when this transaction tries to commit.
    with psycopg.connect(dsn,autocommit=True) as conn:
        with pytest.raises(psycopg.Error,match="withdrawn Memory source"):
            with conn.transaction():
                conn.execute("""INSERT INTO memory_claim_support(memory_id,version,conversation_id,source_turn_id,
                    user_id,instance_id,source_quote) VALUES(%s,2,%s,%s,%s,%s,%s)""",
                    (saved.memory_id,source.conversation_id,source.turn_id,uid,iid,SUPPORT))
                assert commit(dsn,auth,cmd)["source_withdrawn"]
        assert conn.execute("""SELECT count(*) FROM memory_claim_support
                    WHERE memory_id=%s AND version=2 AND source_turn_id=%s""",
                    (saved.memory_id,source.turn_id)).fetchone()==(0,)

@pytest.mark.parametrize("kind",["SUMMARY","COGNITION"])
def test_source_withdrawal_rejects_prepared_background_inference(dsn,kind):
    from persona_agent.operation_scheduler import configure_resource_pool
    from persona_agent.operation_control import fail_operation,cancel_operation,CancelOperationCommand
    from persona_agent.summary_contracts import SummaryDraft,StaleSummary,SUMMARY_RESOURCE
    from persona_agent.summary_memory import prepare_summary,commit_summary
    from persona_agent.cognitive_contracts import CognitiveDraft,CognitiveProposal,StaleCognition
    from persona_agent.cognitive_engine import schedule_cognition,prepare_cognition,commit_cognition
    from test_phase2_summaries import schedule,claim as summary_claim
    from test_phase2_cognition import platform,claim as cognitive_claim
    uid,iid=seed(dsn)
    app=AuthenticatedTextApplication(dsn,FakeGateway())
    _,saved,rid,source,_=support_fixture(dsn,uid,iid,app)
    conv=source.conversation_id
    neutral=turn(dsn,uid,iid,conv,"Garden progress was reported.")
    for i in range(3):
        turn(dsn,uid,iid,conv,f"Later discussion {i}")
    call(dsn,configure_resource_pool,SUMMARY_RESOURCE,capacity_units=3,p0_reserved_units=1)
    if kind=="SUMMARY":
        job=schedule(dsn,uid,iid,conv,max_turns=2)
        lease=summary_claim(dsn)
        prepare,finish,stale=prepare_summary,commit_summary,StaleSummary
        draft=SummaryDraft(summary="The user discussed tea and garden progress.")
        watermark="summary_watermark"
    else:
        job=call(dsn,schedule_cognition,platform(uid),conv,iid,1)
        lease=cognitive_claim(dsn)
        prepare,finish,stale=prepare_cognition,commit_cognition,StaleCognition
        draft=CognitiveDraft(proposals=(CognitiveProposal(kind="OBSERVATION",subject="USER",
            content="The user discussed gardening.",source_turn_id=neutral.turn_id,
            evidence_quote="Garden progress",confidence=0.8),))
        watermark="cognitive_watermark"
    assert job is not None and lease.operation_id==job.operation_id
    try:
        work=call(dsn,prepare,lease)
        assert any(row["turn_id"]==source.turn_id and row["input_text"]==SUPPORT for row in work.turns)
        auth=LocalConfigurationAuthority(uid,iid,uuid4())
        assert commit(dsn,auth,command(dsn,uid,iid,saved,rid,source))["source_withdrawn"]
        with pytest.raises(stale):
            call(dsn,finish,lease,work,draft,"fixture-stale")
        with psycopg.connect(dsn,autocommit=True) as conn:
            assert conn.execute(f"SELECT {watermark} FROM conversations WHERE conversation_id=%s",
                                (conv,)).fetchone()==(0,)
            if kind=="SUMMARY":
                assert conn.execute("SELECT count(*) FROM conversation_summaries WHERE conversation_id=%s",
                                    (conv,)).fetchone()==(0,)
            else:
                assert conn.execute("SELECT count(*) FROM cognitive_reflections WHERE operation_id=%s",
                                    (lease.operation_id,)).fetchone()==(0,)
        refreshed=call(dsn,prepare,lease)
        assert refreshed.source_digest!=work.source_digest
    finally:
        # Worker failure releases the lease but normally schedules a retry.
        # These fixture jobs are deliberately unfinished; do not let the
        # shared integration database offer them to another test's worker.
        status=call(dsn,fail_operation,lease,
                    reason="synthetic source withdrawal regression cleanup",delay_seconds=0)
        if status.value not in ("FAILED","CANCELLED"):
            with psycopg.connect(dsn,autocommit=True) as conn:
                version=conn.execute("""SELECT version FROM operations
                    WHERE operation_id=%s AND user_id=%s AND instance_id=%s""",
                    (lease.operation_id,uid,iid)).fetchone()[0]
            assert call(dsn,cancel_operation,actor(uid),CancelOperationCommand(
                operation_id=lease.operation_id,expected_version=version,
                idempotency_key=str(uuid4()))).value=="CANCELLED"
        with psycopg.connect(dsn,autocommit=True) as conn:
            assert conn.execute("""SELECT status FROM operations
                WHERE operation_id=%s AND user_id=%s AND instance_id=%s""",
                (lease.operation_id,uid,iid)).fetchone()[0] in ("FAILED","CANCELLED")
            for table in ("operation_resource_reservations","operation_concurrency_locks"):
                assert conn.execute(f"SELECT count(*) FROM {table} WHERE operation_id=%s",
                                    (lease.operation_id,)).fetchone()==(0,)
