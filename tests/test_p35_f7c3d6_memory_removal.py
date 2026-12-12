"""Read-only preflight of a genuinely prepared identity; never execute removal."""
from dataclasses import replace
from io import StringIO
import json
from uuid import uuid4

import pytest
psycopg=pytest.importorskip("psycopg")
from psycopg.rows import dict_row

from persona_agent.admin_configuration import LocalConfigurationAuthority
from persona_agent.admin_cli import main
from persona_agent.memory_removal import preview_memory_removal_transaction,_fk_contract,_activation_guards
from persona_agent.memory_removal_contracts import MemoryRemovalPlanRequest
from persona_agent.operator_retention import preview_retention_review,apply_retention_review
from persona_agent.retention_contracts import RetentionReview
from persona_agent.runtime import PermissionDenied
from test_p35_f7c3d4_memory_erasure_preparation import fixture,withdraw_all,preview,apply
from test_p35_f7c3d3_source_withdrawal import revision
from test_p35_f1_inspection import snapshot
from test_phase1_conversation import seed,call,actor
from test_phase2_memory import turn,candidate
from persona_agent.memory import admit_memory


def test_preflight_exact_preparation_and_nonmutation(dsn,monkeypatch):
    uid,iid,sibling=seed(dsn,two=True)
    foreign,fid=seed(dsn)
    _,_,auth,source,saved,change=fixture(dsn,uid,iid)
    def request():
        return MemoryRemovalPlanRequest(memory_id=saved.memory_id,
            erasure_request_id=change.erasure_request_id,requested_version=change.requested_version,
            preparation_request_id=change.request_id,expected_review_revision=1,
            expected_historical_revision=revision(dsn,uid,iid))
    with pytest.raises(PermissionDenied):
        call(dsn,preview_memory_removal_transaction,auth,request())
    # Add a real direct support copy before withdrawal/preparation. It is
    # already sourced from an exact revision, so no widened withdrawal.
    with psycopg.connect(dsn,autocommit=True) as conn:
        conn.execute("""INSERT INTO memory_claim_support(memory_id,version,conversation_id,source_turn_id,
                    user_id,instance_id,source_quote)
                    VALUES(%s,1,%s,%s,%s,%s,'My favorite drink is tea') ON CONFLICT DO NOTHING""",
                    (saved.memory_id,source.conversation_id,source.turn_id,uid,iid))
    change=withdraw_all(dsn,auth,saved,change)
    prepared=apply(dsn,auth,change,preview(dsn,auth,change))
    req=request()
    before=snapshot(dsn,uid)
    with psycopg.connect(dsn,autocommit=True) as conn:
        record=conn.execute("SELECT * FROM memory_records WHERE memory_id=%s",(saved.memory_id,)).fetchone()
        revisions=conn.execute("SELECT * FROM memory_revisions WHERE memory_id=%s ORDER BY version",(saved.memory_id,)).fetchall()
        support=conn.execute("SELECT * FROM memory_claim_support WHERE memory_id=%s ORDER BY version,source_turn_id",
                             (saved.memory_id,)).fetchall()
    result=call(dsn,preview_memory_removal_transaction,auth,req)
    assert result["owner_prerequisites_match"],result
    assert result["prepared_manifest_matches"] and result["activation_guards_present"]
    assert result["foreign_key_contract"]["matches"] and result["foreign_key_contract"]["known_edges"]==11
    assert result["owner_counts_lower_bounds"]==prepared["owner_counts"]
    assert result["preparation_fence_revision"]==prepared["fence_revision"]
    assert len(result["proposed_steps"])==8
    assert result["proposed_steps"][2]["expected_rows"]==len(support)>=1
    assert result["proposed_steps"][-2]["expected_rows"]==2
    assert result["proposed_steps"][-1]["expected_rows"]==1
    assert result["known_journal_copies"]["memory_write_receipts"]["observed_count_lower_bound"]>=1
    assert result["known_journal_copies"]["events_with_memory_id"]["observed_count_lower_bound"]>=3
    assert result["read_only"]
    for flag in ("ready_to_execute","erasure_authorized","execution_authorized","erasure_confirmed",
                 "propagation_complete","content_deleted","selection_changed","policy_enforced","inventory_complete"):
        assert result[flag] is False
    assert "DESTRUCTIVE_ACTIVATION_DISABLED" in result["remaining_activation_blockers"]
    assert "approval_sha256" not in result and "receipt" not in result
    assert "tea" not in json.dumps(result) and "request_fingerprint" not in json.dumps(result)
    for wrong in (actor(uid),replace(auth,instance_id=sibling),replace(auth,user_id=foreign,instance_id=fid)):
        with pytest.raises(PermissionDenied):
            call(dsn,preview_memory_removal_transaction,wrong,req)
    for field in ("memory_id","erasure_request_id","preparation_request_id"):
        with pytest.raises(PermissionDenied):
            call(dsn,preview_memory_removal_transaction,auth,req.model_copy(update={field:uuid4()}))
    with pytest.raises(PermissionDenied):
        call(dsn,preview_memory_removal_transaction,auth,req.model_copy(update={"requested_version":1}))
    stale=call(dsn,preview_memory_removal_transaction,auth,req.model_copy(update={
        "expected_historical_revision":req.expected_historical_revision-1}))
    assert "HISTORICAL_REVISION_CHANGED" in stale["owner_blockers"] and not stale["proposed_steps"]
    # New operator scope can inspect the same prepared identity, not reuse
    # the original principal's approval. No mutation interface is exposed.
    other=replace(auth,principal_id=uuid4())
    assert call(dsn,preview_memory_removal_transaction,other,req)["owner_prerequisites_match"]
    import persona_agent.memory_erasure_preparation as preparation
    with monkeypatch.context() as patch:
        patch.setattr(preparation,"ROW_LIMIT",1)
        truncated=call(dsn,preview_memory_removal_transaction,auth,req)
        assert not truncated["prepared_manifest_matches"] and not truncated["proposed_steps"]
        assert "OWNER_MANIFEST_BOUNDS_REACHED" in truncated["owner_blockers"]
    env={"PERSONA_ADMIN_DSN":dsn,"PERSONA_ADMIN_USER_ID":str(uid),
         "PERSONA_ADMIN_INSTANCE_ID":str(iid),"PERSONA_ADMIN_PRINCIPAL_ID":str(auth.principal_id)}
    out,err=StringIO(),StringIO()
    assert main(["memory-removal-preview"],env=env,stdin=StringIO(req.model_dump_json()),
                stdout=out,stderr=err)==0,err.getvalue()
    assert json.loads(out.getvalue())==result
    assert snapshot(dsn,uid)==before
    assert revision(dsn,uid,iid)==req.expected_historical_revision
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT * FROM memory_records WHERE memory_id=%s",(saved.memory_id,)).fetchone()==record
        assert conn.execute("SELECT * FROM memory_revisions WHERE memory_id=%s ORDER BY version",(saved.memory_id,)).fetchall()==revisions
        assert conn.execute("SELECT * FROM memory_claim_support WHERE memory_id=%s ORDER BY version,source_turn_id",
                            (saved.memory_id,)).fetchall()==support
        assert conn.execute("SELECT status FROM memory_erasure_requests WHERE memory_id=%s",
                            (saved.memory_id,)).fetchone()==("PENDING_RETENTION_REVIEW",)
    # Unrelated historical changes require a fresh exact preview, but do
    # not invalidate an unchanged direct owner manifest by themselves.
    independent=turn(dsn,uid,iid,uuid4(),"My favorite drink is coffee.")
    # Use a distinct FACT slot; this fixture does not attempt to release the
    # prepared preference slot or revive its withdrawn source.
    independent_cmd=candidate(iid,independent.conversation_id,independent,
        kind="FACT",predicate="test_independent",value="coffee",quote="My favorite drink is coffee.")
    new=call(dsn,admit_memory,actor(uid),independent_cmd)
    assert new.memory_id!=saved.memory_id and revision(dsn,uid,iid)>req.expected_historical_revision
    old=call(dsn,preview_memory_removal_transaction,auth,req)
    assert "HISTORICAL_REVISION_CHANGED" in old["owner_blockers"] and not old["proposed_steps"]
    req=request()
    rechecked=call(dsn,preview_memory_removal_transaction,auth,req)
    assert rechecked["owner_prerequisites_match"] and rechecked["prepared_manifest_matches"]
    assert rechecked["proposed_steps"]==result["proposed_steps"]
    # A new retention review invalidates the historical preparation's
    # policy/review pin even when the caller uses the fresh revision.
    review=RetentionReview(request_id=uuid4(),memory_id=saved.memory_id,
        erasure_request_id=req.erasure_request_id,requested_version=req.requested_version,
        expected_review_revision=1,blocker="OWNER_ERASURE_CONTRACT_MISSING",
        policy_ref=uuid4(),inventory_ref=uuid4())
    draft=call(dsn,preview_retention_review,auth,review)
    call(dsn,apply_retention_review,auth,review,confirmed_sha256=draft["approval_sha256"])
    stale=call(dsn,preview_memory_removal_transaction,auth,req)
    assert "REQUEST_REVIEW_REVISION_CHANGED" in stale["owner_blockers"]
    fresh=call(dsn,preview_memory_removal_transaction,auth,req.model_copy(update={"expected_review_revision":2}))
    assert "EXACT_RETENTION_REVIEW_REFERENCES_REQUIRED" in fresh["owner_blockers"]
    assert not fresh["owner_prerequisites_match"] and not fresh["proposed_steps"]


def test_catalog_drift_is_detected_in_rollback_only_schema_probe(dsn):
    # No production DDL or data mutation. A schema-only fixture proves a
    # new unknown edge cannot be silently ignored even with zero rows.
    with psycopg.connect(dsn,autocommit=True,row_factory=dict_row) as conn:
        with conn.transaction(force_rollback=True):
            with conn.cursor() as cur:
                cur.execute("SET LOCAL lock_timeout='2s'")
                assert _fk_contract(cur)["matches"]
                assert _activation_guards(cur)
                cur.execute("""CREATE TABLE f7c3d6_fixture_unknown_dependency (
                    memory_id uuid REFERENCES memory_records(memory_id) ON DELETE CASCADE)""")
                drift=_fk_contract(cur)
                assert not drift["matches"] and drift["unexpected_edges_lower_bound"]==1
                assert drift["known_edges"]==11
                cur.execute("ALTER TABLE memory_records DROP CONSTRAINT memory_records_tombstone_activation_disabled")
                assert not _activation_guards(cur)
        with conn.cursor() as cur:
            assert _fk_contract(cur)["matches"] and _activation_guards(cur)
            assert cur.execute("SELECT to_regclass('f7c3d6_fixture_unknown_dependency') AS rel").fetchone()["rel"] is None
