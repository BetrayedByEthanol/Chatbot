"""End-to-end reserved effects with real PostgreSQL and rollback-only guard probes."""
from dataclasses import replace
from uuid import uuid4

import pytest
psycopg=pytest.importorskip("psycopg")
from psycopg.rows import dict_row

import persona_agent.memory_owner_effects as effects
from persona_agent.memory_owner_effect_restore import capture_owner_effect_checkpoint,_checkpoint_effects,effect_activation_guard
from persona_agent.memory_disposition_bundle import preview_disposition_bundle,_stage_bundle_consumption
from persona_agent.memory_disposition_bundle_contracts import DispositionBundleRequest
from persona_agent.memory_removal_contracts import MemoryRemovalPlanRequest
from persona_agent.retention_governance_contracts import SetRetentionPolicy
from persona_agent.restore_startup import startup_blockers,database_startup_blockers
from persona_agent.runtime import PermissionDenied,VersionConflict
from persona_agent.memory import admit_memory
from persona_agent.memory_identity import historical_write_receipt
from test_p35_f7c3d4_memory_erasure_preparation import fixture,withdraw_all,preview,apply
from test_p35_f7c3d3_source_withdrawal import revision
from test_p35_f7c3d12_governance import record
from test_p35_f7c3d12_governance_contracts import policy_fields
from test_p35_f7c3d13_disposition_bundle import authorize
from test_p35_f7c3d7_memory_audit_restore import cli
from test_phase1_conversation import seed,call,actor
from test_phase2_memory import candidate,turn

# These names are used only in rollback-only fixtures. Production functions
# contain no DDL or switch for relaxing constraints.
_GUARDS=(
    ("memory_records","memory_records_tombstone_activation_disabled"),
    ("memory_revisions","memory_revisions_tombstone_activation_disabled"),
    ("command_receipts","memory_receipts_retirement_activation_disabled"),
    ("memory_candidate_audit","memory_candidate_audit_activation_disabled"),
    ("events","memory_journal_retirement_activation_disabled"),
    ("events","memory_journal_payload_activation_disabled"),
    ("event_deliveries","memory_delivery_terminal_activation_disabled"),
    ("outbox","memory_outbox_terminal_activation_disabled"),
)


def full_fixture(dsn,uid,iid):
    _,_,auth,source,saved,change=fixture(dsn,uid,iid)
    mid,eid=saved.memory_id,saved.event_id
    cid,model,entity,link=uuid4(),uuid4(),uuid4(),uuid4()
    with psycopg.connect(dsn,autocommit=True) as conn:
        with conn.transaction():
            conn.execute("""INSERT INTO memory_claim_support(memory_id,version,conversation_id,source_turn_id,
                user_id,instance_id,source_quote) VALUES(%s,1,%s,%s,%s,%s,'My favorite drink is tea')
                ON CONFLICT DO NOTHING""",(mid,source.conversation_id,source.turn_id,uid,iid))
            conn.execute("""INSERT INTO memory_meaning_components(memory_id,version,user_id,instance_id,
                position,component_text) VALUES(%s,1,%s,%s,1,'synthetic component')""",(mid,uid,iid))
            conn.execute("""INSERT INTO memory_meaning_associations(memory_id,version,user_id,instance_id,
                position,concept_key,rule_version) VALUES(%s,1,%s,%s,1,'synthetic-a','test'),
                (%s,1,%s,%s,1,'synthetic-b','test')""",(mid,uid,iid,mid,uid,iid))
            conn.execute("""INSERT INTO memory_extraction_candidates(candidate_id,user_id,instance_id,
                conversation_id,source_turn_id,source_event_id,memory_kind,subject_key,predicate_key,
                value_text,source_quote,confidence,status,target_memory_id,target_version)
                VALUES(%s,%s,%s,%s,%s,%s,'PREFERENCE','user','favorite_drink','tea',
                    'My favorite drink is tea',0.96,'ADMITTED',%s,1)""",
                (cid,uid,iid,source.conversation_id,source.turn_id,source.event_id,mid))
            conn.execute("""INSERT INTO memory_model_candidates(candidate_id,user_id,instance_id,
                conversation_id,source_turn_id,source_event_id,model_id,memory_kind,subject_key,predicate_key,
                value_text,source_quote,confidence,status,approved_memory_id,approved_version,reviewed_at)
                VALUES(%s,%s,%s,%s,%s,%s,'fixture','PREFERENCE','user','synthetic_review','yes',
                    'My favorite drink is tea',0.96,'APPROVED',%s,1,clock_timestamp())""",
                (model,uid,iid,source.conversation_id,source.turn_id,source.event_id,mid))
            conn.execute("""INSERT INTO memory_entities(entity_id,user_id,instance_id,entity_kind,name,name_keys,
                relation,source_turn_at,relation_source_conversation_id,relation_source_turn_id)
                VALUES(%s,%s,%s,'OBJECT','synthetic object',ARRAY['synthetic object'],'OBJECT',
                       clock_timestamp(),%s,%s)""",(entity,uid,iid,source.conversation_id,source.turn_id))
            conn.execute("""INSERT INTO memory_entity_evidence_links(link_id,user_id,instance_id,entity_id,
                memory_id,memory_version,source_conversation_id,source_turn_id,source_event_id,event_id)
                VALUES(%s,%s,%s,%s,%s,1,%s,%s,%s,%s)""",
                (link,uid,iid,entity,mid,source.conversation_id,source.turn_id,source.event_id,eid))
        rid,key=conn.execute("""SELECT receipt_id,idempotency_key FROM command_receipts
            WHERE user_id=%s AND instance_id=%s AND command_type='memory.admit.v1'
              AND result_json->>'memory_id'=%s""",(uid,iid,str(mid))).fetchone()
    change=withdraw_all(dsn,auth,saved,change)
    prepared=apply(dsn,auth,change,preview(dsn,auth,change))
    assert prepared["identity_reserved"]
    assert all(prepared["owner_counts"][table]>0 for table in effects._CHILDREN)
    target=MemoryRemovalPlanRequest(memory_id=mid,erasure_request_id=change.erasure_request_id,
        requested_version=change.requested_version,preparation_request_id=change.request_id,
        expected_review_revision=1,expected_historical_revision=revision(dsn,uid,iid))
    return auth,target,change.policy_ref,source,eid,rid,key,entity,prepared["owner_counts"]


def test_atomic_owner_effects_and_failure_rollback(dsn,monkeypatch):
    uid,iid,sibling=seed(dsn,two=True)
    # Independent Memory row must survive the target-scoped removal.
    independent=turn(dsn,uid,iid,uuid4(),"I drive a Toyota Camry.")
    other=call(dsn,admit_memory,actor(uid),candidate(iid,independent.conversation_id,independent,
        kind="FACT",predicate="car",value="Toyota Camry",quote="I drive a Toyota Camry."))
    auth,target,policy_ref,source,eid,rid,key,entity,counts=full_fixture(dsn,uid,iid)
    mid=target.memory_id
    pending,processed=uuid4(),uuid4()
    consumer="f7c3d14-"+uuid4().hex
    with psycopg.connect(dsn,autocommit=True) as conn:
        conn.execute("INSERT INTO event_consumers(consumer_id) VALUES(%s),(%s)",(consumer,consumer+"-done"))
        conn.execute("INSERT INTO event_deliveries(delivery_id,event_id,consumer_id) VALUES(%s,%s,%s)",
                     (pending,eid,consumer))
        conn.execute("""INSERT INTO event_deliveries(delivery_id,event_id,consumer_id,status,processed_at)
            VALUES(%s,%s,%s,'PROCESSED',clock_timestamp())""",(processed,eid,consumer+"-done"))
        conn.execute("UPDATE outbox SET dispatched_at=NULL WHERE event_id=%s",(eid,))
        conn.execute("""UPDATE outbox SET dispatched_at=clock_timestamp()
            WHERE event_id IN (SELECT event_id FROM memory_disposition_bundle_events(%s,%s,%s))
              AND event_id<>%s""",(uid,iid,mid,eid))
    record(dsn,auth,SetRetentionPolicy(**{**policy_fields(),"policy_ref":policy_ref}))
    discovery=DispositionBundleRequest(request_id=uuid4(),target=target,expected_governance_revision=1,review_ids=[])
    required=call(dsn,preview_disposition_bundle,auth,discovery)["required"]
    ids=[authorize(dsn,auth,target,obj) for obj in required]
    bundle=DispositionBundleRequest(**{**discovery.model_dump(),"review_ids":ids})
    draft=call(dsn,preview_disposition_bundle,auth,bundle)
    assert draft["direct_bundle_matches"],draft
    digest=draft["approval_sha256"]
    baseline=call(dsn,capture_owner_effect_checkpoint,auth)
    assert baseline["effect_receipt_count"]==0
    code,body,err=cli(dsn,auth,["memory-governance-verify-v3","--expected-sha256",baseline["checkpoint_sha256"]])
    assert code==0 and body["checkpoint_matches"] and not body["startup_authorized"],err
    with pytest.raises(PermissionDenied):
        call(dsn,effects.read_owner_effect_history,auth,bundle.request_id)

    # Real complete participant remains blocked before any effects.
    with psycopg.connect(dsn,autocommit=True,row_factory=dict_row) as conn:
        with conn.transaction(force_rollback=True),conn.cursor() as cur:
            with pytest.raises(psycopg.errors.CheckViolation) as exc:
                effects._stage_atomic_memory_removal(cur,auth,bundle,confirmed_sha256=digest)
            assert exc.value.diag.constraint_name=="memory_bundle_consumption_activation_disabled"
            cur.execute("SELECT count(*) AS n FROM memory_disposition_bundle_consumptions")
            assert cur.fetchone()["n"]==0
            with pytest.raises(PermissionDenied):
                effects._apply_staged_owner_effects(cur,auth,bundle,confirmed_sha256=digest)

    # Exercise complete real participant using a synthetic DDL fixture
    # immediately after normal staging. All DDL is inside rollback-only
    # outer transaction/savepoint, never in the actual implementation.
    def stage_with_fixture(cur,who,request,*,confirmed_sha256):
        staged=_stage_bundle_consumption(cur,who,request,confirmed_sha256=confirmed_sha256)
        for table,guard in _GUARDS:
            cur.execute(f"ALTER TABLE {table} DROP CONSTRAINT {guard}")
        return staged

    with psycopg.connect(dsn,autocommit=True,row_factory=dict_row) as conn:
        with conn.transaction(force_rollback=True),conn.cursor() as cur:
            cur.execute("SET LOCAL TIME ZONE 'UTC'")
            before=effects._postcondition_evidence(cur,auth,bundle,effects._deadline())
            cur.execute("SELECT to_jsonb(m) AS row FROM memory_records m WHERE memory_id=%s",(other.memory_id,))
            unrelated=cur.fetchone()["row"]
            cur.execute("ALTER TABLE memory_disposition_bundle_consumptions DROP CONSTRAINT memory_bundle_consumption_activation_disabled")
            monkeypatch.setattr(effects,"_stage_bundle_consumption",stage_with_fixture)
            # Failure at the LAST receipt insertion must unwind all earlier
            # effects, staging, governance event/outbox and test DDL.
            with pytest.raises(psycopg.errors.CheckViolation) as exc:
                effects._stage_atomic_memory_removal(cur,auth,bundle,confirmed_sha256=digest)
            assert exc.value.diag.constraint_name=="memory_owner_effect_receipt_activation_disabled"
            assert effects._postcondition_evidence(cur,auth,bundle,effects._deadline())==before
            cur.execute("SELECT count(*) AS n FROM memory_disposition_bundle_consumptions")
            assert cur.fetchone()["n"]==0
            cur.execute("""SELECT count(*) AS n FROM events WHERE correlation_id=%s AND event_type IN
                ('memory.owner.bundle.consumption.staged.v1','memory.owner.removal.effects.staged.v1')""",
                (bundle.request_id,))
            assert cur.fetchone()["n"]==0
            assert effect_activation_guard(cur)
            # Relax receipt CHECK only in this synthetic transaction. The
            # original deferred commit denial is intentionally untouched.
            cur.execute("ALTER TABLE memory_owner_removal_effect_receipts DROP CONSTRAINT memory_owner_effect_receipt_activation_disabled")
            receipt=effects._stage_atomic_memory_removal(cur,auth,bundle,confirmed_sha256=digest)
            assert receipt.affected_counts.model_dump()==counts
            assert receipt.final_historical_revision>target.expected_historical_revision+1
            assert not receipt.logical_owner_removal_committed and not receipt.transaction_commit_authorized
            cur.execute("SELECT memory_owner_effects_match(%s,%s,%s) AS matches",(uid,iid,bundle.request_id))
            assert cur.fetchone()["matches"]
            history=effects._effect_history(cur,auth,bundle.request_id)
            assert history["postconditions_match"] and history["receipt"]==receipt.model_dump(mode="json")
            assert "tea" not in receipt.model_dump_json() and consumer not in receipt.model_dump_json()
            # A shape-valid receipt cannot certify changed audit evidence.
            with conn.transaction(force_rollback=True):
                cur.execute("UPDATE events SET payload=payload||'{\"unexpected\":true}'::jsonb WHERE event_id=%s",
                            (receipt.event_id,))
                cur.execute("SELECT memory_owner_effects_match(%s,%s,%s) AS matches",(uid,iid,bundle.request_id))
                assert not cur.fetchone()["matches"]
                with pytest.raises(VersionConflict,match="postconditions changed"):
                    effects._effect_history(cur,auth,bundle.request_id)
            with pytest.raises(PermissionDenied):
                effects._effect_history(cur,replace(auth,principal_id=uuid4()),bundle.request_id)
            assert _checkpoint_effects(cur,auth)["effect_receipt_count"]==1
            assert _checkpoint_effects(cur,auth)["checkpoint_sha256"]!=baseline["checkpoint_sha256"]
            after=effects._postcondition_evidence(cur,auth,bundle,effects._deadline())
            assert all(r["content_state"]=="TOMBSTONE" for r in after["parent"]+after["revisions"])
            assert not any(after["remaining_linked_rows"].values())
            assert len(after["archives"])==2 and all(r["memory_replay_state"]=="RETIRED" for r in after["receipts"])
            assert all(r["memory_payload_state"]=="CLEARED" and not r["payload_present"] for r in after["events"])
            assert next(r for r in after["deliveries"] if r["delivery_id"]==processed)==next(
                r for r in before["deliveries"] if r["delivery_id"]==processed)
            assert next(r for r in after["deliveries"] if r["delivery_id"]==pending)["status"]=="RETIRED"
            assert historical_write_receipt(cur,uid,iid,mid,rid).replay_state=="RETIRED"
            from persona_agent.memory import _admit_memory_in_transaction
            from persona_agent.runtime import IdempotencyConflict
            with pytest.raises(IdempotencyConflict,match="retired"),conn.transaction():
                _admit_memory_in_transaction(cur,actor(uid),candidate(iid,source.conversation_id,source,key=key))
            cur.execute("SELECT to_jsonb(m) AS row FROM memory_records m WHERE memory_id=%s",(other.memory_id,))
            assert cur.fetchone()["row"]==unrelated
            cur.execute("SELECT 1 FROM memory_entities WHERE entity_id=%s",(entity,))
            assert cur.fetchone() is not None
            cur.execute("SELECT input_text FROM conversation_turns WHERE turn_id=%s",(source.turn_id,))
            assert cur.fetchone()["input_text"]
            with pytest.raises(VersionConflict,match="already staged"):
                effects._apply_staged_owner_effects(cur,auth,bundle,confirmed_sha256=digest)
            with pytest.raises(psycopg.Error,match="immutable"),conn.transaction():
                cur.execute("DELETE FROM memory_owner_removal_effect_receipts WHERE bundle_request_id=%s",
                            (bundle.request_id,))
            # A matching effect receipt does not bypass startup or commit.
            assert database_startup_blockers(cur)
            with pytest.raises(psycopg.Error,match="cannot commit without atomic owner effect contract"),conn.transaction():
                cur.execute("SET CONSTRAINTS memory_bundle_effect_commit_disabled IMMEDIATE")
        assert startup_blockers(conn,full=True)==[]
    # Outer force rollback restores every original row, guard, watermark
    # and review; no real consumption, receipt or content deletion persists.
    assert call(dsn,preview_disposition_bundle,auth,bundle)["approval_sha256"]==digest
    assert call(dsn,capture_owner_effect_checkpoint,auth,
                expected_sha256=baseline["checkpoint_sha256"])["checkpoint_matches"]
    assert revision(dsn,uid,iid)==target.expected_historical_revision
    with pytest.raises(PermissionDenied):
        call(dsn,effects.read_owner_effect_history,auth,bundle.request_id)
