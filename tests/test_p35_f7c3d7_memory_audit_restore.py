"""Actual owner metadata, older MVCC snapshot and replay delivery regressions."""
from dataclasses import replace
from io import StringIO
import json
from uuid import uuid4

import pytest
psycopg=pytest.importorskip("psycopg")
from psycopg.rows import dict_row

from persona_agent.admin_configuration import LocalConfigurationAuthority
from persona_agent.admin_cli import main
from persona_agent.memory_audit import preview_memory_audit
from persona_agent.memory_erasure_contracts import MemoryErasurePlanRequest
from persona_agent.memory_restore import (capture_memory_restore_checkpoint,
    verify_memory_restore_checkpoint,_snapshot,_compare_checkpoint)
from persona_agent.memory_restore_contracts import MemoryRestoreCheckpoint,checkpoint_digest
from persona_agent.runtime import PermissionDenied,VersionConflict
from persona_agent.memory import admit_memory
from persona_agent.event_delivery import claim_delivery,process_delivery
import persona_agent.memory_extraction as explicit
import persona_agent.memory_model_extraction as model_memory
from test_p35_f7c3d4_memory_erasure_preparation import fixture,withdraw_all,preview,apply
from test_p35_f1_inspection import snapshot
from test_phase1_conversation import seed,call,actor
from test_phase2_memory import turn,candidate
from test_p35_f7c3d3_source_withdrawal import revision


def cli_env(dsn,auth):
    return {"PERSONA_ADMIN_DSN":dsn,"PERSONA_ADMIN_USER_ID":str(auth.user_id),
        "PERSONA_ADMIN_INSTANCE_ID":str(auth.instance_id),
        "PERSONA_ADMIN_PRINCIPAL_ID":str(auth.principal_id)}


def cli(dsn,auth,args,body=""):
    out,err=StringIO(),StringIO()
    status=main(args,env=cli_env(dsn,auth),stdin=StringIO(body),stdout=out,stderr=err)
    return status,json.loads(out.getvalue()) if out.getvalue() else None,err.getvalue()


def test_audit_projects_exact_candidate_and_write_lineage_without_content(dsn,monkeypatch):
    uid,iid,sibling=seed(dsn,two=True)
    foreign,fid=seed(dsn)
    _,_,auth,source,saved,change=fixture(dsn,uid,iid)
    linked=uuid4()
    with psycopg.connect(dsn,autocommit=True) as conn:
        conn.execute("""INSERT INTO memory_extraction_candidates(candidate_id,user_id,instance_id,
            conversation_id,source_turn_id,source_event_id,memory_kind,subject_key,predicate_key,
            value_text,source_quote,confidence,status,target_memory_id,target_version)
            VALUES(%s,%s,%s,%s,%s,%s,'PREFERENCE','user','favorite_drink','tea',
                   'My favorite drink is tea',0.96,'ADMITTED',%s,1)""",
            (linked,uid,iid,source.conversation_id,source.turn_id,source.event_id,saved.memory_id))
        original=conn.execute("SELECT event_id FROM memory_revisions WHERE memory_id=%s AND version=1",
                              (saved.memory_id,)).fetchone()[0]
        fingerprint=conn.execute("""SELECT request_fingerprint FROM command_receipts
            WHERE user_id=%s AND instance_id=%s AND command_type='memory.admit.v1'
              AND result_json->>'memory_id'=%s""",(uid,iid,str(saved.memory_id))).fetchone()[0]
    change=withdraw_all(dsn,auth,saved,change)
    assert apply(dsn,auth,change,preview(dsn,auth,change))["identity_reserved"]
    req=MemoryErasurePlanRequest(memory_id=saved.memory_id,erasure_request_id=change.erasure_request_id,
                                requested_version=2)
    before=snapshot(dsn,uid)
    result=call(dsn,preview_memory_audit,auth,req)
    assert result["audit_blockers"]==[],result
    decision=result["candidate_groups"][0]["decisions"][0]
    assert decision["candidate_id"]==str(linked) and decision["status"]=="ADMITTED"
    assert decision["target_memory_id"]==str(saved.memory_id) and decision["target_version"]==1
    assert decision["target_revision_event_id"]==str(original)
    assert decision["historical_only"] and not decision["approval_replay_authorized"]
    with pytest.raises(PermissionDenied):
        call(dsn,explicit.approve_extraction_conflict,actor(uid),linked,
             expected_generation=1,expected_version=1)
    assert any(r["result"]["version"]==1 for r in result["memory_write_receipts"])
    assert all(r["result"]["replayed"] and r["historical_only"] for r in result["memory_write_receipts"])
    assert result["known_journal_copies"]["events_with_memory_id"]["observed_count_lower_bound"]>=3
    assert result["read_only"]
    for flag in ("audit_complete","retention_approved","execution_authorized","erasure_authorized",
                 "erasure_confirmed","propagation_complete","content_deleted","selection_changed"):
        assert result[flag] is False
    output=json.dumps(result)
    assert fingerprint not in output and "favorite_drink" not in output and "My favorite drink" not in output
    for wrong in (actor(uid),replace(auth,instance_id=sibling),replace(auth,user_id=foreign,instance_id=fid)):
        with pytest.raises(PermissionDenied):
            call(dsn,preview_memory_audit,wrong,req)
    with pytest.raises(PermissionDenied):
        call(dsn,preview_memory_audit,auth,req.model_copy(update={"erasure_request_id":uuid4()}))
    import persona_agent.memory_audit as audit
    with monkeypatch.context() as patch:
        patch.setattr(audit,"AUDIT_LIMIT",0)
        bounded=call(dsn,preview_memory_audit,auth,req)
        assert "EXPLICIT_EXTRACTION_BOUND_REACHED" in bounded["audit_blockers"]
        assert "MEMORY_WRITE_RECEIPT_BOUND_REACHED" in bounded["audit_blockers"]
        assert bounded["candidate_groups"][0]["decisions"]==[]
        assert bounded["memory_write_receipts"]==[]
    code,body,err=cli(dsn,auth,["memory-audit-preview","--memory",str(saved.memory_id),
        "--request",str(change.erasure_request_id),"--version","2"])
    assert code==0,err
    assert body==result and snapshot(dsn,uid)==before
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT value_text FROM memory_records WHERE memory_id=%s",
                            (saved.memory_id,)).fetchone()==("tea",)
        assert conn.execute("SELECT request_fingerprint FROM command_receipts WHERE user_id=%s AND instance_id=%s "
                            "AND command_type='memory.admit.v1' AND result_json->>'memory_id'=%s",
                            (uid,iid,str(saved.memory_id))).fetchone()==(fingerprint,)


def test_restore_rejects_stale_actual_snapshot_and_mismatch_cli(dsn,monkeypatch):
    uid,iid,sibling=seed(dsn,two=True)
    foreign,fid=seed(dsn)
    _,_,auth,source,saved,change=fixture(dsn,uid,iid)
    earlier_result=call(dsn,capture_memory_restore_checkpoint,auth)
    earlier=MemoryRestoreCheckpoint.model_validate(earlier_result["checkpoint"])
    # Hold a real read-only PostgreSQL snapshot predating withdrawal and
    # preparation; simulate a restored older snapshot without modifying or
    # disabling any protection constraint.
    with psycopg.connect(dsn,autocommit=True,row_factory=dict_row) as conn:
        with conn.transaction():
            with conn.cursor() as cur:
                cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
                observed,blockers=_snapshot(cur,auth)
                assert observed==earlier and not blockers
                change=withdraw_all(dsn,auth,saved,change)
                assert apply(dsn,auth,change,preview(dsn,auth,change))["identity_reserved"]
                later_result=call(dsn,capture_memory_restore_checkpoint,auth)
                later=MemoryRestoreCheckpoint.model_validate(later_result["checkpoint"])
                restored,blockers=_snapshot(cur,auth)
                assert restored==earlier
                differing,blockers=_compare_checkpoint(later,restored,blockers)
                assert set(differing)=={"memory_source_withdrawals","memory_erasure_preparations"}
                assert "CHECKPOINT_HISTORICAL_REVISION_REGRESSED" in blockers
                assert "CHECKPOINT_SURFACES_CHANGED" in blockers
    before=snapshot(dsn,uid)
    digest=later_result["checkpoint_sha256"]
    assert checkpoint_digest(later)==digest
    result=call(dsn,verify_memory_restore_checkpoint,auth,later,expected_sha256=digest)
    assert result["checkpoint_matches"] and not result["differing_surfaces"]
    for flag in ("startup_authorized","restoration_complete","execution_authorized","erasure_confirmed",
                 "propagation_complete","content_deleted","selection_changed","policy_enforced"):
        assert result[flag] is False
    for wrong in (actor(uid),replace(auth,instance_id=sibling),replace(auth,user_id=foreign,instance_id=fid)):
        with pytest.raises(PermissionDenied):
            call(dsn,verify_memory_restore_checkpoint,wrong,later,expected_sha256=digest)
    with pytest.raises(PermissionDenied):
        call(dsn,verify_memory_restore_checkpoint,auth,later,expected_sha256="0"*64)
    with pytest.raises(PermissionDenied):
        call(dsn,verify_memory_restore_checkpoint,auth,later.model_copy(update={
            "historical_revision":later.historical_revision+1}),expected_sha256=digest)
    old=call(dsn,verify_memory_restore_checkpoint,auth,earlier,
             expected_sha256=earlier_result["checkpoint_sha256"])
    assert not old["checkpoint_matches"] and not old["startup_authorized"]
    code,body,err=cli(dsn,auth,["memory-restore-verify","--expected-sha256",
        earlier_result["checkpoint_sha256"]],earlier.model_dump_json())
    assert code==3 and body==old,err
    code,body,err=cli(dsn,auth,["memory-restore-checkpoint"])
    assert code==0 and body==later_result,err
    code,body,err=cli(dsn,auth,["memory-restore-verify","--expected-sha256",digest],later.model_dump_json())
    assert code==0 and body==result,err
    assert snapshot(dsn,uid)==before
    # Session timezone is not an implicit checkpoint input.
    with psycopg.connect(dsn,autocommit=True) as conn:
        conn.execute("SET TIME ZONE 'Pacific/Auckland'")
        assert capture_memory_restore_checkpoint(conn,auth)==later_result
    import persona_agent.memory_restore as restore
    with monkeypatch.context() as patch:
        patch.setattr(restore,"ROW_LIMIT",1)
        with pytest.raises(VersionConflict,match="bound"):
            call(dsn,capture_memory_restore_checkpoint,auth)
        with pytest.raises(VersionConflict,match="bound"):
            call(dsn,verify_memory_restore_checkpoint,auth,later,expected_sha256=digest)
    # A legitimate unrelated revision is permitted; governance surfaces are
    # still exact. The same checkpoint cannot grant execution authority.
    independent=turn(dsn,uid,iid,uuid4(),"I drive a Toyota Camry.")
    call(dsn,admit_memory,actor(uid),candidate(iid,independent.conversation_id,independent,
        kind="FACT",predicate="car",value="Toyota Camry",quote="I drive a Toyota Camry."))
    fresh=call(dsn,verify_memory_restore_checkpoint,auth,later,expected_sha256=digest)
    assert fresh["checkpoint_matches"] and fresh["current_historical_revision"]>later.historical_revision
    assert not fresh["startup_authorized"]


def test_withdrawn_input_replay_never_parses_or_dispatches_pending_source(dsn,monkeypatch):
    uid,iid=seed(dsn)
    _,_,auth,source,saved,change=fixture(dsn,uid,iid)
    change=withdraw_all(dsn,auth,saved,change)
    consumers=["f7c3d7-explicit-"+uuid4().hex,"f7c3d7-model-"+uuid4().hex]
    deliveries=[uuid4(),uuid4()]
    with psycopg.connect(dsn,autocommit=True,row_factory=dict_row) as conn:
        # Exact synthetic deliveries on isolated consumers, no subscriptions
        # or globally scheduled worker operations left by this fixture.
        for consumer,delivery,status in zip(consumers,deliveries,("PENDING","DEFERRED")):
            conn.execute("INSERT INTO event_consumers(consumer_id) VALUES(%s)",(consumer,))
            conn.execute("""INSERT INTO event_deliveries(delivery_id,event_id,consumer_id,status)
                            VALUES(%s,%s,%s,%s)""",(delivery,source.event_id,consumer,status))
        assert conn.execute("SELECT status FROM conversation_turns WHERE turn_id=%s",
                            (source.turn_id,)).fetchone()["status"]=="PENDING"
        def must_not_parse(*args,**kwargs):
            pytest.fail("withdrawn source reached parser/model")
        monkeypatch.setattr(explicit,"parse_explicit_claim",must_not_parse)
        monkeypatch.setattr(model_memory,"parse_explicit_claim",must_not_parse)
        lease=claim_delivery(conn,consumer_id=consumers[0],worker_id="withdrawal-regression")
        assert lease.delivery_id==deliveries[0]
        decisions=[]
        def consume(cur,event):
            _,_,masked=explicit._source(cur,event)
            assert masked["input_text"] is None
            explicit._handle_input(cur,event,decisions)
        process_delivery(conn,lease,consume)
        assert decisions==[]
        # Resume the already parked pending model input to ACK without
        # waiting for a response that can never be generated.
        model_memory._resume_ready_model_deliveries(conn,consumers[1],1)
        lease=claim_delivery(conn,consumer_id=consumers[1],worker_id="withdrawal-regression")
        assert lease.delivery_id==deliveries[1]
        event,masked=model_memory._read_source(conn,lease)
        assert masked["withdrawn"] and not masked["eligible"] and masked["input_text"] is None
        # Park again and use the real model tick; isolate unrelated global
        # dispatch/reaping so the test cannot perturb another suite queue.
        from persona_agent.event_delivery import defer_delivery
        defer_delivery(conn,lease)
        monkeypatch.setattr(model_memory,"dispatch_outbox",lambda *a,**k:0)
        monkeypatch.setattr(model_memory,"reap_expired_claims",lambda *a,**k:0)
        class NoModel:
            generate=staticmethod(must_not_parse)
        tick=model_memory.run_model_memory_tick(conn,NoModel(),consumer_id=consumers[1],max_deliveries=1)
        assert tick.processed==1 and tick.abstained==1 and tick.deferred==0
        assert conn.execute("SELECT count(*) AS n FROM event_deliveries WHERE delivery_id=ANY(%s::uuid[]) "
                            "AND status='PROCESSED'",(deliveries,)).fetchone()["n"]==2
        for table in ("memory_extraction_candidates","memory_model_candidates"):
            assert conn.execute(f"SELECT count(*) AS n FROM {table} WHERE source_turn_id=%s",
                                (source.turn_id,)).fetchone()["n"]==0
        assert conn.execute("SELECT input_text FROM conversation_turns WHERE turn_id=%s",
                            (source.turn_id,)).fetchone()["input_text"]=="My favorite drink is tea."


def test_approved_model_history_survives_without_reconstructing_withdrawn_approval(dsn):
    from persona_agent.application_host import AuthenticatedTextApplication
    from persona_agent.conversation import respond_to_text,acknowledge_text_delivery
    from test_phase1_conversation import FakeGateway
    from test_mvp07a_application import provision
    from test_p35_f7c3d3_source_withdrawal import request_erasure,command,commit

    uid,iid=seed(dsn)
    app=AuthenticatedTextApplication(dsn,FakeGateway())
    cred=provision(dsn,uid,iid)
    body="I've gotten into gardening lately."
    source=turn(dsn,uid,iid,cred.conversation_id,body)
    reply=call(dsn,respond_to_text,actor(uid),source.turn_id,FakeGateway("Noted."),max_turns=1)
    call(dsn,acknowledge_text_delivery,actor(uid),reply.response_id)
    cid=uuid4()
    with psycopg.connect(dsn,autocommit=True) as conn:
        conn.execute("""INSERT INTO memory_model_candidates(candidate_id,user_id,instance_id,
            conversation_id,source_turn_id,source_event_id,model_id,memory_kind,subject_key,
            predicate_key,value_text,source_quote,confidence)
            VALUES(%s,%s,%s,%s,%s,%s,'synthetic-audit-fixture','PREFERENCE','user',
                   'enjoys_gardening','yes',%s,0.8)""",
            (cid,uid,iid,source.conversation_id,source.turn_id,source.event_id,body))
    saved=call(dsn,model_memory.approve_model_memory_candidate,actor(uid),cid,expected_generation=1)
    assert saved.version==1 and not saved.replayed
    prior=call(dsn,model_memory.approve_model_memory_candidate,actor(uid),cid,expected_generation=1)
    assert prior.replayed and prior.memory_id==saved.memory_id
    rid=request_erasure(app,cred,saved)
    auth=LocalConfigurationAuthority(uid,iid,uuid4())
    commit(dsn,auth,command(dsn,uid,iid,saved,rid,source))
    before=snapshot(dsn,uid)
    with pytest.raises(PermissionDenied):
        call(dsn,model_memory.approve_model_memory_candidate,actor(uid),cid,expected_generation=1)
    audit=call(dsn,preview_memory_audit,auth,MemoryErasurePlanRequest(
        memory_id=saved.memory_id,erasure_request_id=rid,requested_version=2))
    assert audit["audit_blockers"]==[],audit
    decision=audit["candidate_groups"][1]["decisions"][0]
    assert decision["candidate_id"]==str(cid) and decision["status"]=="APPROVED"
    assert decision["target_revision_event_id"]==str(saved.event_id)
    assert not decision["approval_replay_authorized"]
    assert any(r["result"]["event_id"]==str(saved.event_id) and r["result"]["replayed"]
               for r in audit["memory_write_receipts"])
    assert body not in json.dumps(audit) and "enjoys_gardening" not in json.dumps(audit)
    assert snapshot(dsn,uid)==before
