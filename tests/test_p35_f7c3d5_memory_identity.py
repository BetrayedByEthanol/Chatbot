"""Production activation remains disabled; rollback-only synthetic shape probe."""
from dataclasses import replace
from io import StringIO
import json
from uuid import uuid4

import pytest
psycopg=pytest.importorskip("psycopg")
from psycopg.rows import dict_row

from persona_agent.admin_configuration import LocalConfigurationAuthority
from persona_agent.admin_cli import main
from persona_agent.memory import (admit_memory,amend_memory,search_memories,
    _admit_memory_in_transaction,_amend_memory_in_transaction,_select_memories)
from persona_agent.memory_contracts import MemoryConflict
from persona_agent.memory_identity import (identity_snapshot,historical_write_receipt,require_content_identity,
    read_memory_identity,read_memory_write_receipt)
from persona_agent.runtime import PermissionDenied,VersionConflict,IdempotencyConflict
from test_phase1_conversation import seed,call,actor
from test_phase2_memory import turn,candidate,correction
from test_p35_f1_inspection import snapshot


_RECORD_CLEAR="""UPDATE memory_records SET content_state='TOMBSTONE',record_status='RETRACTED',
    memory_kind=NULL,subject_key=NULL,predicate_key=NULL,value_text=NULL,confidence=NULL,
    epistemic_status=NULL,privacy_class=NULL,source_turn_at=NULL,source_quote=NULL,source_id=NULL,
    expires_at=NULL WHERE memory_id=%s"""
_REVISION_CLEAR="""UPDATE memory_revisions SET content_state='TOMBSTONE',value_text=NULL,
    confidence=NULL,source_turn_at=NULL,source_quote=NULL,source_id=NULL WHERE memory_id=%s"""


def setup(dsn,uid,iid):
    source=turn(dsn,uid,iid,uuid4(),"My favorite drink is tea.")
    cmd=candidate(iid,source.conversation_id,source)
    result=call(dsn,admit_memory,actor(uid),cmd)
    with psycopg.connect(dsn,autocommit=True) as conn:
        receipt_id=conn.execute("""SELECT receipt_id FROM command_receipts
            WHERE user_id=%s AND instance_id=%s AND command_type='memory.admit.v1' AND idempotency_key=%s""",
            (uid,iid,cmd.idempotency_key)).fetchone()[0]
    return source,cmd,result,receipt_id


def test_production_shape_guards_and_historical_read(dsn):
    uid,iid,sibling=seed(dsn,two=True)
    foreign,fid=seed(dsn)
    source,cmd,saved,rid=setup(dsn,uid,iid)
    _,_,other,other_receipt=setup(dsn,foreign,fid)
    auth=LocalConfigurationAuthority(uid,iid,uuid4())
    before=snapshot(dsn,uid)
    identity=call(dsn,read_memory_identity,auth,saved.memory_id)
    assert identity.content_state=="PRESENT" and identity.record_status=="ACTIVE"
    historical=call(dsn,read_memory_write_receipt,auth,saved.memory_id,rid)
    assert historical.identity==identity and historical.result==saved.model_copy(update={"replayed":True})
    assert "tea" not in historical.model_dump_json() and "request_fingerprint" not in historical.model_dump_json()
    assert historical.historical_only and not historical.execution_authorized
    # An unchanged same-value admission has no new event but references an
    # existing revision. Its separate receipt is also historical metadata.
    duplicate=candidate(iid,source.conversation_id,source)
    unchanged=call(dsn,admit_memory,actor(uid),duplicate)
    assert unchanged.unchanged and unchanged.event_id is None
    with psycopg.connect(dsn,autocommit=True) as conn:
        duplicate_id=conn.execute("""SELECT receipt_id FROM command_receipts
            WHERE user_id=%s AND instance_id=%s AND command_type='memory.admit.v1' AND idempotency_key=%s""",
            (uid,iid,duplicate.idempotency_key)).fetchone()[0]
    assert call(dsn,read_memory_write_receipt,auth,saved.memory_id,duplicate_id).result==unchanged.model_copy(update={"replayed":True})
    before=snapshot(dsn,uid)
    for wrong in (actor(uid),replace(auth,instance_id=sibling),replace(auth,user_id=foreign,instance_id=fid)):
        with pytest.raises(PermissionDenied):
            call(dsn,read_memory_identity,wrong,saved.memory_id)
        with pytest.raises(PermissionDenied):
            call(dsn,read_memory_write_receipt,wrong,saved.memory_id,rid)
    for wrong_mid,wrong_receipt in ((other.memory_id,other_receipt),(saved.memory_id,other_receipt),
                                   (saved.memory_id,uuid4())):
        with pytest.raises(PermissionDenied):
            call(dsn,read_memory_write_receipt,auth,wrong_mid,wrong_receipt)
    with psycopg.connect(dsn,autocommit=True) as conn:
        for query,constraint in ((_RECORD_CLEAR,"memory_records_tombstone_activation_disabled"),
                                 (_REVISION_CLEAR,"memory_revisions_tombstone_activation_disabled"),
                                 ("UPDATE memory_records SET value_text=NULL WHERE memory_id=%s","memory_records_content_shape"),
                                 ("UPDATE memory_revisions SET source_quote=NULL WHERE memory_id=%s","memory_revisions_content_shape")):
            with pytest.raises(psycopg.errors.CheckViolation) as caught:
                conn.execute(query,(saved.memory_id,))
            assert caught.value.diag.constraint_name==constraint
        assert conn.execute("SELECT value_text,content_state FROM memory_records WHERE memory_id=%s",
                            (saved.memory_id,)).fetchone()==("tea","PRESENT")
    assert snapshot(dsn,uid)==before
    env={"PERSONA_ADMIN_DSN":dsn,"PERSONA_ADMIN_USER_ID":str(uid),
         "PERSONA_ADMIN_INSTANCE_ID":str(iid),"PERSONA_ADMIN_PRINCIPAL_ID":str(auth.principal_id)}
    def cli(args):
        out,err=StringIO(),StringIO()
        assert main(args,env=env,stdout=out,stderr=err)==0,err.getvalue()
        return json.loads(out.getvalue())
    assert cli(["memory-identity","--memory",str(saved.memory_id)])==identity.model_dump(mode="json")
    assert cli(["memory-write-receipt","--memory",str(saved.memory_id),"--receipt",str(rid)])==historical.model_dump(mode="json")


def test_reserved_shape_fk_slot_and_replay_in_rollback_only_fixture(dsn):
    uid,iid=seed(dsn)
    source,cmd,saved,rid=setup(dsn,uid,iid)
    fresh=turn(dsn,uid,iid,uuid4(),"My favorite drink is coffee.")
    # No real erasure request or production migration is activated. Probe
    # only synthetic fixture data in a force-rollback transaction with the
    # two new activation CHECKs removed transactionally. All existing
    # foreign keys, owner fences and content-shape checks remain enabled.
    before=snapshot(dsn,uid)
    with psycopg.connect(dsn,autocommit=True,row_factory=dict_row) as conn:
        with conn.transaction(force_rollback=True):
            with conn.cursor() as cur:
                cur.execute("SET LOCAL lock_timeout='2s'")
                cur.execute("ALTER TABLE memory_records DROP CONSTRAINT memory_records_tombstone_activation_disabled")
                cur.execute("ALTER TABLE memory_revisions DROP CONSTRAINT memory_revisions_tombstone_activation_disabled")
                cur.execute("SET CONSTRAINTS ALL IMMEDIATE")
                # Tombstone revision first, then its parent. This tests the
                # reserved shape, not an actual multi-owner erase algorithm.
                cur.execute(_REVISION_CLEAR,(saved.memory_id,))
                cur.execute(_RECORD_CLEAR,(saved.memory_id,))
                current=identity_snapshot(cur,uid,iid,saved.memory_id)
                assert current.content_state=="TOMBSTONE" and current.record_status=="RETRACTED"
                r=historical_write_receipt(cur,uid,iid,saved.memory_id,rid)
                assert r.identity==current and r.result.replayed and r.result.memory_id==saved.memory_id
                assert not _select_memories(cur,uid,iid,"favorite drink",5)
                assert cur.execute("SELECT * FROM raw_context_eligible_turns(%s,%s,%s,%s::uuid[])",
                                   (uid,iid,source.conversation_id,[source.turn_id])).fetchall()==[]
                assert cur.execute("SELECT extraction_source_current(%s,%s,%s,%s) AS current",
                                   (uid,iid,source.conversation_id,source.turn_id)).fetchone()["current"] is False
                exact=_admit_memory_in_transaction(cur,actor(uid),cmd)
                assert exact.replayed and exact.memory_id==saved.memory_id
                with pytest.raises(IdempotencyConflict),conn.transaction():
                    _admit_memory_in_transaction(cur,actor(uid),cmd.model_copy(update={"value_text":"changed"}))
                with pytest.raises(VersionConflict,match="content-free"),conn.transaction():
                    _amend_memory_in_transaction(cur,actor(uid),correction(iid,fresh.conversation_id,fresh,saved.memory_id))
                with pytest.raises(VersionConflict,match="content-free"):
                    require_content_identity(cur,uid,iid,saved.memory_id)
                with pytest.raises(psycopg.Error,match="content-free Memory identity or revision"),conn.transaction():
                    cur.execute("UPDATE memory_records SET record_status='ACTIVE' WHERE memory_id=%s",(saved.memory_id,))
                with pytest.raises(psycopg.Error,match="content-free Memory identity or revision"),conn.transaction():
                    cur.execute("DELETE FROM memory_revisions WHERE memory_id=%s",(saved.memory_id,))
                with pytest.raises(psycopg.Error,match="content-free Memory identity"),conn.transaction():
                    cur.execute("""INSERT INTO memory_claim_support(memory_id,version,conversation_id,source_turn_id,
                        user_id,instance_id,source_quote) VALUES(%s,1,%s,%s,%s,%s,'My favorite drink is coffee.')""",
                        (saved.memory_id,fresh.conversation_id,fresh.turn_id,uid,iid))
                # Fresh independent source can occupy the former semantic
                # slot with a new UUID. This is hypothetical schema behavior,
                # not permission to release an actual prepared slot.
                new=_admit_memory_in_transaction(cur,actor(uid),candidate(iid,fresh.conversation_id,fresh,
                    value="coffee",quote="My favorite drink is coffee"))
                assert new.memory_id!=saved.memory_id
                assert [hit.value_text for hit in _select_memories(cur,uid,iid,"favorite drink",5)]==["coffee"]
                assert _admit_memory_in_transaction(cur,actor(uid),cmd).memory_id==saved.memory_id
        assert conn.execute("SELECT content_state,value_text FROM memory_records WHERE memory_id=%s",
                            (saved.memory_id,)).fetchone()=={"content_state":"PRESENT","value_text":"tea"}
        assert conn.execute("""SELECT count(*) AS n FROM pg_constraint WHERE conname IN
                            ('memory_records_tombstone_activation_disabled','memory_revisions_tombstone_activation_disabled')""").fetchone()["n"]==2
    assert snapshot(dsn,uid)==before


def test_prepared_identity_does_not_release_slot_or_replay_source(dsn):
    from test_p35_f7c3d4_memory_erasure_preparation import fixture,withdraw_all,preview,apply
    from test_p35_f7c3d3_source_withdrawal import revision
    from persona_agent.memory_erasure_contracts import MemoryErasurePlanRequest
    from persona_agent.memory_erasure_planning import preview_memory_erasure_plan
    uid,iid=seed(dsn)
    _,_,auth,source,saved,change=fixture(dsn,uid,iid)
    change=withdraw_all(dsn,auth,saved,change)
    assert apply(dsn,auth,change,preview(dsn,auth,change))["identity_reserved"]
    assert call(dsn,read_memory_identity,auth,saved.memory_id).content_state=="PRESENT"
    with pytest.raises(PermissionDenied):
        call(dsn,admit_memory,actor(uid),candidate(iid,source.conversation_id,source))
    fresh=turn(dsn,uid,iid,uuid4(),"My favorite drink is coffee.")
    with pytest.raises(MemoryConflict):
        call(dsn,admit_memory,actor(uid),candidate(iid,fresh.conversation_id,fresh,
            value="coffee",quote="My favorite drink is coffee"))
    assert call(dsn,search_memories,actor(uid),iid,"favorite drink")==()
    plan=call(dsn,preview_memory_erasure_plan,auth,MemoryErasurePlanRequest(memory_id=saved.memory_id,
        erasure_request_id=change.erasure_request_id,requested_version=change.requested_version))
    assert plan["inventory_version"]==4 and plan["target"]["content_state"]=="PRESENT"
    assert plan["owner_preparation"]["state"]=="PREPARED_NOT_ERASED"
    assert not plan["erasure_authorized"] and not plan["erasure_confirmed"]
