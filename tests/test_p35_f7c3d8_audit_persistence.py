"""Production-disabled audit shapes and exact rollback-only replay probes."""
from dataclasses import replace
from uuid import uuid4

import pytest
psycopg=pytest.importorskip("psycopg")
from psycopg.rows import dict_row

from persona_agent.memory import admit_memory,_admit_memory_in_transaction
from persona_agent.memory_audit import read_memory_candidate_decision,_candidate_history
from persona_agent.memory_identity import read_memory_write_receipt,historical_write_receipt
from persona_agent.memory_removal import _audit_activation_guards,_fk_contract
from persona_agent.memory_restore import _snapshot
from persona_agent.runtime import PermissionDenied,IdempotencyConflict
from test_p35_f7c3d4_memory_erasure_preparation import fixture,withdraw_all,preview,apply
from test_p35_f7c3d7_memory_audit_restore import cli
from test_p35_f1_inspection import snapshot
from test_phase1_conversation import seed,call,actor
from test_phase2_memory import candidate


_ARCHIVE="""INSERT INTO memory_candidate_audit(user_id,instance_id,origin,candidate_id,
    source_turn_id,source_event_id,target_memory_id,target_version,target_revision_event_id,status)
    VALUES(%s,%s,'EXPLICIT_EXTRACTION',%s,%s,%s,%s,1,%s,'ADMITTED')"""
_RETIRE="""UPDATE command_receipts SET memory_replay_state='RETIRED',request_fingerprint=NULL
    WHERE receipt_id=%s"""


def test_prepared_candidate_history_and_reserved_receipt_replay(dsn):
    uid,iid,sibling=seed(dsn,two=True)
    foreign,fid=seed(dsn)
    _,_,auth,source,saved,change=fixture(dsn,uid,iid)
    cid=uuid4()
    with psycopg.connect(dsn,autocommit=True) as conn:
        conn.execute("""INSERT INTO memory_extraction_candidates(candidate_id,user_id,instance_id,
            conversation_id,source_turn_id,source_event_id,memory_kind,subject_key,predicate_key,
            value_text,source_quote,confidence,status,target_memory_id,target_version)
            VALUES(%s,%s,%s,%s,%s,%s,'PREFERENCE','user','favorite_drink','tea',
                   'My favorite drink is tea',0.96,'ADMITTED',%s,1)""",
            (cid,uid,iid,source.conversation_id,source.turn_id,source.event_id,saved.memory_id))
        rid,key,fingerprint=conn.execute("""SELECT receipt_id,idempotency_key,request_fingerprint
            FROM command_receipts WHERE user_id=%s AND instance_id=%s AND command_type='memory.admit.v1'
              AND result_json->>'memory_id'=%s""",(uid,iid,str(saved.memory_id))).fetchone()
    with pytest.raises(PermissionDenied):
        call(dsn,read_memory_candidate_decision,auth,saved.memory_id,cid,origin="EXPLICIT_EXTRACTION")
    change=withdraw_all(dsn,auth,saved,change)
    assert apply(dsn,auth,change,preview(dsn,auth,change))["identity_reserved"]
    cmd=candidate(iid,source.conversation_id,source,key=key)
    assert call(dsn,admit_memory,actor(uid),cmd).replayed
    prior=call(dsn,read_memory_write_receipt,auth,saved.memory_id,rid)
    assert prior.replay_state=="LIVE"
    history=call(dsn,read_memory_candidate_decision,auth,saved.memory_id,cid,origin="EXPLICIT_EXTRACTION")
    assert history.storage_state=="LIVE_PROJECTION" and history.decision.target_revision_event_id==saved.event_id
    assert history.decision.historical_only and not history.decision.approval_replay_authorized
    assert "favorite_drink" not in history.model_dump_json() and "My favorite drink" not in history.model_dump_json()
    assert fingerprint not in prior.model_dump_json() and key not in prior.model_dump_json()
    for wrong in (actor(uid),replace(auth,instance_id=sibling),replace(auth,user_id=foreign,instance_id=fid)):
        with pytest.raises(PermissionDenied):
            call(dsn,read_memory_candidate_decision,wrong,saved.memory_id,cid,origin="EXPLICIT_EXTRACTION")
    for wrong_id,origin in ((uuid4(),"EXPLICIT_EXTRACTION"),(cid,"REVIEWED_MODEL")):
        with pytest.raises(PermissionDenied):
            call(dsn,read_memory_candidate_decision,auth,saved.memory_id,wrong_id,origin=origin)
    code,body,err=cli(dsn,auth,["memory-candidate-history","--memory",str(saved.memory_id),
        "--candidate",str(cid),"--origin","EXPLICIT_EXTRACTION"])
    assert code==0,err
    assert body==history.model_dump(mode="json")
    before=snapshot(dsn,uid)
    args=(uid,iid,cid,source.turn_id,source.event_id,saved.memory_id,saved.event_id)
    with psycopg.connect(dsn,autocommit=True,row_factory=dict_row) as conn:
        with pytest.raises(psycopg.errors.CheckViolation) as exc:
            conn.execute(_ARCHIVE,args)
        assert exc.value.diag.constraint_name=="memory_candidate_audit_activation_disabled"
        with pytest.raises(psycopg.errors.CheckViolation) as exc:
            conn.execute(_RETIRE,(rid,))
        assert exc.value.diag.constraint_name=="memory_receipts_retirement_activation_disabled"
        with pytest.raises(psycopg.errors.CheckViolation):
            conn.execute("UPDATE command_receipts SET request_fingerprint=NULL WHERE receipt_id=%s",(rid,))
        # Only a synthetic force-rollback transaction removes the two
        # activation CHECKs. No production content or candidate is deleted.
        with conn.transaction(force_rollback=True):
            with conn.cursor() as cur:
                cur.execute("SET LOCAL lock_timeout='2s'")
                assert _audit_activation_guards(cur) and _fk_contract(cur)["matches"]
                cur.execute("ALTER TABLE memory_candidate_audit DROP CONSTRAINT memory_candidate_audit_activation_disabled")
                cur.execute("ALTER TABLE command_receipts DROP CONSTRAINT memory_receipts_retirement_activation_disabled")
                assert not _audit_activation_guards(cur)
                _,blockers=_snapshot(cur,auth)
                assert "AUDIT_ACTIVATION_GUARDS_NOT_VERIFIED" in blockers
                with pytest.raises(psycopg.Error),conn.transaction():
                    cur.execute(_ARCHIVE,(uid,iid,uuid4(),*args[3:]))
                cur.execute(_ARCHIVE,args)
                archived=_candidate_history(cur,uid,iid,saved.memory_id,"EXPLICIT_EXTRACTION",cid)
                assert archived.storage_state=="ARCHIVED" and archived.decision==history.decision
                with pytest.raises(psycopg.Error),conn.transaction():
                    cur.execute("DELETE FROM memory_candidate_audit WHERE candidate_id=%s",(cid,))
                with pytest.raises(psycopg.Error),conn.transaction():
                    cur.execute("UPDATE memory_candidate_audit SET status='STALE' WHERE candidate_id=%s",(cid,))
                cur.execute(_RETIRE,(rid,))
                retired=historical_write_receipt(cur,uid,iid,saved.memory_id,rid)
                assert retired.replay_state=="RETIRED" and retired.result==prior.result
                assert not retired.execution_authorized
                for replay in (cmd,cmd.model_copy(update={"value_text":"different"})):
                    with pytest.raises(IdempotencyConflict,match="retired"),conn.transaction():
                        _admit_memory_in_transaction(cur,actor(uid),replay)
                for sql in ("UPDATE command_receipts SET memory_replay_state='LIVE' WHERE receipt_id=%s",
                            "DELETE FROM command_receipts WHERE receipt_id=%s"):
                    with pytest.raises(psycopg.Error,match="immutable"),conn.transaction():
                        cur.execute(sql,(rid,))
                assert cur.execute("""SELECT memory_replay_state,request_fingerprint,idempotency_key
                    FROM command_receipts WHERE receipt_id=%s""",(rid,)).fetchone()=={
                    "memory_replay_state":"RETIRED","request_fingerprint":None,"idempotency_key":key}
        with conn.cursor() as cur:
            assert _audit_activation_guards(cur)
        assert conn.execute("SELECT count(*) AS n FROM memory_candidate_audit WHERE candidate_id=%s",
                            (cid,)).fetchone()["n"]==0
        assert conn.execute("""SELECT memory_replay_state,request_fingerprint FROM command_receipts
                            WHERE receipt_id=%s""",(rid,)).fetchone()=={
                            "memory_replay_state":"LIVE","request_fingerprint":fingerprint}
    assert call(dsn,admit_memory,actor(uid),cmd).replayed
    assert snapshot(dsn,uid)==before
