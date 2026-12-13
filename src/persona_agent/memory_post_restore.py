"""Offline v2 restoration comparison for reserved post-activation states.

No repair, policy verification, startup release or destructive mutation.
"""
import hmac
from time import monotonic
from psycopg.rows import dict_row
from psycopg.errors import LockNotAvailable,DeadlockDetected,QueryCanceled
from .admin_configuration import _authority
from .operation_contracts import require_idle
from .operator_retention import _public,_timeouts
from .memory_restore import _snapshot,_FLAGS
from .memory_restore_contracts import ROW_LIMIT,metadata_digest
from .memory_post_restore_contracts import (PostActivationRestoreCheckpoint,PostRestorePin,
    post_checkpoint_digest)
from .memory_restore_schema import retention_schema_evidence
from .memory_identity import historical_write_receipt
from .memory_removal import _fk_contract
from .runtime import PermissionDenied,VersionConflict

# Fixed scoped projections, never hash raw source/payload/slot/key/error text.
_CANDIDATES="""SELECT i.origin,i.candidate_id,
    CASE WHEN i.origin='EXPLICIT_EXTRACTION' THEN x.candidate_id IS NOT NULL
         ELSE m.candidate_id IS NOT NULL END AS live_present,
    a.candidate_id IS NOT NULL AS archive_present,
    CASE WHEN i.origin='EXPLICIT_EXTRACTION' THEN x.target_memory_id
         ELSE m.approved_memory_id END AS live_target,
    CASE WHEN i.origin='EXPLICIT_EXTRACTION' THEN x.target_version
         ELSE m.approved_version END AS live_target_version,
    CASE WHEN i.origin='EXPLICIT_EXTRACTION' THEN x.source_turn_id
         ELSE m.source_turn_id END AS live_source_turn_id,
    CASE WHEN i.origin='EXPLICIT_EXTRACTION' THEN x.source_event_id
         ELSE m.source_event_id END AS live_source_event_id,
    CASE WHEN i.origin='EXPLICIT_EXTRACTION' THEN x.status
         ELSE m.status END AS live_status
    FROM memory_candidate_identities i
    LEFT JOIN memory_extraction_candidates x ON i.origin='EXPLICIT_EXTRACTION'
        AND x.candidate_id=i.candidate_id AND x.user_id=i.user_id AND x.instance_id=i.instance_id
    LEFT JOIN memory_model_candidates m ON i.origin='REVIEWED_MODEL'
        AND m.candidate_id=i.candidate_id AND m.user_id=i.user_id AND m.instance_id=i.instance_id
    LEFT JOIN memory_candidate_audit a ON a.origin=i.origin AND a.candidate_id=i.candidate_id
        AND a.user_id=i.user_id AND a.instance_id=i.instance_id
    WHERE i.user_id=%s AND i.instance_id=%s ORDER BY i.origin,i.candidate_id"""
_ARCHIVES="""SELECT a.origin,a.candidate_id,a.source_turn_id,a.source_event_id,a.target_memory_id,
        a.target_version,a.target_revision_event_id,a.status,a.recorded_at,
        (EXISTS(SELECT 1 FROM memory_candidate_identities i WHERE i.origin=a.origin
              AND i.candidate_id=a.candidate_id AND i.user_id=a.user_id AND i.instance_id=a.instance_id)
         AND EXISTS(SELECT 1 FROM memory_erasure_preparations p JOIN memory_revisions v
              ON v.user_id=p.user_id AND v.instance_id=p.instance_id AND v.memory_id=p.memory_id
              WHERE p.user_id=a.user_id AND p.instance_id=a.instance_id AND p.memory_id=a.target_memory_id
                AND v.version=a.target_version AND v.version<=p.requested_version
                AND v.event_id=a.target_revision_event_id)
         AND NOT source_not_withdrawn(a.user_id,a.instance_id,a.source_turn_id)) AS lineage_valid
    FROM memory_candidate_audit a WHERE a.user_id=%s AND a.instance_id=%s
    ORDER BY a.origin,a.candidate_id"""
_RECEIPTS="""SELECT r.receipt_id,r.event_id,r.command_type,r.memory_replay_state,
        p.memory_id,r.request_fingerprint IS NOT NULL AS fingerprint_present,
        r.idempotency_key IS NOT NULL AS key_present
    FROM command_receipts r LEFT JOIN memory_erasure_preparations p
      ON p.user_id=r.user_id AND p.instance_id=r.instance_id
        AND p.memory_id::text=r.result_json->>'memory_id'
    WHERE r.user_id=%s AND r.instance_id=%s AND
        (r.memory_replay_state='RETIRED' OR
         (p.memory_id IS NOT NULL AND r.command_type IN
            ('memory.admit.v1','memory.amend.v1','memory.admin.amend.v1')))
    ORDER BY r.receipt_id"""
_EVENTS="""WITH direct AS (
      SELECT v.event_id,p.memory_id FROM memory_erasure_preparations p
      JOIN memory_revisions v ON v.user_id=p.user_id AND v.instance_id=p.instance_id
        AND v.memory_id=p.memory_id AND v.version<=p.requested_version
      WHERE p.user_id=%(uid)s AND p.instance_id=%(iid)s
      UNION
      SELECT t.source_input_event_id,p.memory_id FROM memory_erasure_preparations p
      JOIN memory_source_withdrawals w ON w.user_id=p.user_id AND w.instance_id=p.instance_id
        AND w.memory_id=p.memory_id
      JOIN conversation_turns t ON t.user_id=w.user_id AND t.instance_id=w.instance_id
        AND t.conversation_id=w.conversation_id AND t.turn_id=w.source_turn_id
      WHERE p.user_id=%(uid)s AND p.instance_id=%(iid)s
    ) SELECT e.event_id,e.event_type,e.schema_version,e.stream_id,e.stream_sequence,
       e.trust_level,e.correlation_id,e.causation_id,e.recorded_at,e.occurred_at,
       d.memory_id AS linked_memory_id,e.memory_replay_state,e.memory_replay_target_id,
       e.memory_replay_disposition_ref,e.memory_payload_state,e.memory_payload_disposition_ref,
       e.payload IS NOT NULL AS payload_present,e.payload_ref IS NOT NULL AS payload_ref_present,
       e.source_event_key IS NOT NULL AS source_event_key_present,
       e.idempotency_key IS NOT NULL AS key_present,
       (d.memory_id IS NOT NULL AND memory_direct_journal_event(e.user_id,e.instance_id,d.memory_id,e.event_id))
          AS lineage_valid
    FROM events e LEFT JOIN direct d ON d.event_id=e.event_id
    WHERE e.user_id=%(uid)s AND e.instance_id=%(iid)s
      AND (d.event_id IS NOT NULL OR e.memory_replay_state='RETIRED' OR e.memory_payload_state='CLEARED')
    ORDER BY e.event_id,d.memory_id"""
_OUTBOX="""SELECT o.outbox_id,o.event_id,o.created_at,o.dispatched_at,o.retired_at,o.retirement_disposition_ref
    FROM outbox o JOIN events e ON e.event_id=o.event_id
    WHERE e.user_id=%s AND e.instance_id=%s AND (o.event_id=ANY(%s::uuid[]) OR o.retired_at IS NOT NULL)
    ORDER BY o.outbox_id"""
_DELIVERIES="""SELECT d.delivery_id,d.event_id,d.consumer_id,d.status,d.attempt_count,d.max_attempts,
        d.claim_generation,d.processed_at,d.retired_from_status,d.retired_at,d.retirement_disposition_ref,
        d.eligible_at,d.created_at,d.updated_at,d.lease_until,d.worker_id IS NOT NULL AS worker_present,
        d.last_error IS NOT NULL AS diagnostic_present
    FROM event_deliveries d JOIN events e ON e.event_id=d.event_id
    WHERE e.user_id=%s AND e.instance_id=%s AND (d.event_id=ANY(%s::uuid[]) OR d.status='RETIRED')
    ORDER BY d.delivery_id"""
# Exact owner links as used by removal. Tombstone means no direct content rows.
_CHILDREN=(
    ("memory_meaning_associations","memory_id"),("memory_meaning_components","memory_id"),
    ("memory_claim_support","memory_id"),("memory_extraction_candidates","target_memory_id"),
    ("memory_model_candidates","approved_memory_id"),("memory_entity_evidence_links","memory_id"),
)


def _post_snapshot(cur,authority):
    uid,iid=authority.user_id,authority.instance_id
    deadline=monotonic()+5

    def bounded():
        if monotonic()>deadline:
            raise VersionConflict("post-activation checkpoint time bound reached")

    def rows(query,params):
        bounded()
        cur.execute(query+" LIMIT "+str(ROW_LIMIT+1),params)
        result=cur.fetchall()
        if len(result)>ROW_LIMIT:
            raise VersionConflict("post-activation checkpoint row bound reached")
        return result

    base,local=_snapshot(cur,authority,post_activation=True)
    blockers=set(local)
    pins=[PostRestorePin(**p.model_dump()) for p in base.pins]

    def pin(surface,result):
        bounded()
        pins.append(PostRestorePin(surface=surface,count=len(result),
                                  metadata_sha256=metadata_digest([_public(r) for r in result])))

    candidates=rows(_CANDIDATES,(uid,iid))
    pin("candidate_identity_reservations",candidates)
    archives=rows(_ARCHIVES,(uid,iid))
    by_candidate={(c["origin"],c["candidate_id"]):c for c in candidates}
    for a in archives:
        c=by_candidate.get((a["origin"],a["candidate_id"]))
        if (not a["lineage_valid"] or c is None
                or (c["live_present"] and
                    (c["live_target"],c["live_target_version"],c["live_source_turn_id"],
                     c["live_source_event_id"],c["live_status"])!=
                    (a["target_memory_id"],a["target_version"],a["source_turn_id"],
                     a["source_event_id"],a["status"]))):
            blockers.add("CANDIDATE_ARCHIVE_LINEAGE_INCONSISTENT")
    pin("candidate_decision_archives",archives)
    # Detect missing or cross-scope reservations even when no archive exists.
    for origin,table in (("EXPLICIT_EXTRACTION","memory_extraction_candidates"),
                         ("REVIEWED_MODEL","memory_model_candidates")):
        bounded()
        cur.execute(f"""SELECT EXISTS(SELECT 1 FROM {table} c WHERE c.user_id=%s AND c.instance_id=%s
            AND NOT EXISTS(SELECT 1 FROM memory_candidate_identities i
                WHERE i.origin=%s AND i.candidate_id=c.candidate_id
                  AND i.user_id=c.user_id AND i.instance_id=c.instance_id)) AS inconsistent""",
                    (uid,iid,origin))
        if cur.fetchone()["inconsistent"]:
            blockers.add("CANDIDATE_RESERVATION_INCONSISTENT")

    # Any tombstone, including an unexpected unprepared one, is inspected.
    tombstones=rows("""SELECT m.memory_id,p.memory_id IS NOT NULL AS prepared,p.owner_counts,
         (m.memory_kind IS NULL AND m.subject_key IS NULL AND m.predicate_key IS NULL
          AND m.value_text IS NULL AND m.confidence IS NULL AND m.epistemic_status IS NULL
          AND m.privacy_class IS NULL AND m.source_turn_at IS NULL AND m.source_quote IS NULL
          AND m.source_id IS NULL AND m.expires_at IS NULL AND m.record_status='RETRACTED') AS content_free
         FROM memory_records m LEFT JOIN memory_erasure_preparations p
           ON p.user_id=m.user_id AND p.instance_id=m.instance_id AND p.memory_id=m.memory_id
         WHERE m.user_id=%s AND m.instance_id=%s AND m.content_state='TOMBSTONE' ORDER BY m.memory_id""",
        (uid,iid))
    tomb_ids={r["memory_id"] for r in tombstones}
    if any(not t["prepared"] for t in tombstones):
        blockers.add("UNPREPARED_TOMBSTONE")
    if any(not t["content_free"] for t in tombstones):
        blockers.add("TOMBSTONE_CONTENT_REMAINS")
    bounded()
    cur.execute("""SELECT EXISTS(SELECT 1 FROM memory_revisions v JOIN memory_records m
        ON m.user_id=v.user_id AND m.instance_id=v.instance_id AND m.memory_id=v.memory_id
        WHERE v.user_id=%s AND v.instance_id=%s AND (v.content_state<>m.content_state
          OR (v.content_state='TOMBSTONE' AND (v.value_text IS NOT NULL OR v.confidence IS NOT NULL
              OR v.source_turn_at IS NOT NULL OR v.source_quote IS NOT NULL OR v.source_id IS NOT NULL))))
        AS inconsistent""",
        (uid,iid))
    if cur.fetchone()["inconsistent"]:
        blockers.add("TOMBSTONE_REVISION_SHAPE_INCONSISTENT")
    if tomb_ids:
        for table,key in _CHILDREN:
            bounded()
            cur.execute(f"""SELECT EXISTS(SELECT 1 FROM {table}
                WHERE user_id=%s AND instance_id=%s AND {key}=ANY(%s::uuid[])) AS inconsistent""",
                (uid,iid,list(tomb_ids)))
            if cur.fetchone()["inconsistent"]:
                blockers.add("TOMBSTONE_LINKED_CONTENT_REMAINS")
        from .memory_removal_contracts import DirectMemoryRemovalCounts
        from pydantic import ValidationError
        for t in tombstones:
            if not t["prepared"]:
                continue
            try:
                counts=DirectMemoryRemovalCounts.model_validate(t["owner_counts"])
            except ValidationError:
                blockers.add("TOMBSTONE_PREPARATION_COUNTS_INCONSISTENT")
                continue
            for origin,n in (("EXPLICIT_EXTRACTION",counts.memory_extraction_candidates),
                             ("REVIEWED_MODEL",counts.memory_model_candidates)):
                if sum(a["target_memory_id"]==t["memory_id"] and a["origin"]==origin for a in archives)!=n:
                    blockers.add("TOMBSTONE_CANDIDATE_ARCHIVES_INCOMPLETE")

    receipts=rows(_RECEIPTS,(uid,iid))
    for r in receipts:
        bounded()
        mid=r["memory_id"]
        if mid is None:
            blockers.add("RETIRED_RECEIPT_LINEAGE_INCONSISTENT")
            continue
        try:
            h=historical_write_receipt(cur,uid,iid,mid,r["receipt_id"])
            r["result"]=h.result.model_dump(mode="json")
            if (r["memory_replay_state"]!=h.replay_state
                    or r["fingerprint_present"]!=(h.replay_state=="LIVE")
                    or (mid in tomb_ids and h.replay_state!="RETIRED")):
                blockers.add("RETIRED_RECEIPT_LINEAGE_INCONSISTENT")
        except (PermissionDenied,VersionConflict):
            blockers.add("RETIRED_RECEIPT_LINEAGE_INCONSISTENT")
    pin("prepared_memory_receipts",receipts)

    events=rows(_EVENTS,{"uid":uid,"iid":iid})
    by_id={e["event_id"]:e for e in events}
    if len(by_id)!=len(events):
        blockers.add("JOURNAL_DIRECT_LINEAGE_INCONSISTENT")
    for e in events:
        retired=e["memory_replay_state"]=="RETIRED"
        cleared=e["memory_payload_state"]=="CLEARED"
        if (not e["lineage_valid"]
                or (retired and (e["linked_memory_id"]!=e["memory_replay_target_id"]
                    or e["memory_replay_disposition_ref"] is None))
                or (not retired and (e["memory_replay_target_id"] is not None
                    or e["memory_replay_disposition_ref"] is not None))
                or (cleared and (not retired or e["payload_present"] or e["payload_ref_present"]
                    or e["memory_payload_disposition_ref"] is None
                    or e["memory_payload_disposition_ref"]==e["memory_replay_disposition_ref"]))
                or (not cleared and e["memory_payload_disposition_ref"] is not None)
                or (e["linked_memory_id"] in tomb_ids and not retired)):
            blockers.add("JOURNAL_DIRECT_LINEAGE_INCONSISTENT")
    pin("prepared_journal_events",events)

    outbox=rows(_OUTBOX,(uid,iid,list(by_id)))
    deliveries=rows(_DELIVERIES,(uid,iid,list(by_id)))
    for o in outbox:
        e=by_id.get(o["event_id"])
        if (e is None or (o["retired_at"] is not None and
            (e["memory_replay_state"]!="RETIRED" or o["dispatched_at"] is not None
             or o["retirement_disposition_ref"] in (None,e["memory_replay_disposition_ref"])))):
            blockers.add("JOURNAL_OUTBOX_DISPOSITION_INCONSISTENT")
    for d in deliveries:
        e=by_id.get(d["event_id"])
        if (e is None or (e["memory_replay_state"]=="RETIRED" and d["status"]=="CLAIMED")
                or (d["status"]=="RETIRED" and
                    (e["memory_replay_state"]!="RETIRED" or d["processed_at"] is not None
                     or d["worker_present"] or d["lease_until"] is not None
                     or d["retired_at"] is None or d["retired_from_status"] not in
                        ("PENDING","RETRY_PENDING","DEFERRED","FAILED")
                     or d["retirement_disposition_ref"] in (None,e["memory_replay_disposition_ref"])))):
            blockers.add("JOURNAL_DELIVERY_DISPOSITION_INCONSISTENT")
    pin("prepared_event_outbox",outbox)
    pin("prepared_event_deliveries",deliveries)
    bounded()
    if not _fk_contract(cur)["matches"]:
        blockers.add("MEMORY_OWNER_FK_CONTRACT_INCONSISTENT")
    schema,schema_blockers=retention_schema_evidence(cur)
    blockers.update(schema_blockers)
    pin("retention_schema",schema)
    return PostActivationRestoreCheckpoint(user_id=uid,instance_id=iid,
        historical_revision=base.historical_revision,pins=tuple(pins)),sorted(blockers)


def _compare_post_checkpoint(expected,current,local_blockers):
    if (expected.user_id,expected.instance_id)!=(current.user_id,current.instance_id):
        raise PermissionDenied("v2 restoration checkpoint scope mismatch")
    differing=[p.surface for p,q in zip(expected.pins,current.pins) if p!=q]
    blockers=list(local_blockers)
    if differing:
        blockers.append("CHECKPOINT_SURFACES_CHANGED")
    if current.historical_revision!=expected.historical_revision:
        blockers.append("CHECKPOINT_HISTORICAL_REVISION_CHANGED")
    return differing,blockers


def _offline(connection,authority,checkpoint=None,expected_sha256=None):
    require_idle(connection)
    _authority(authority)
    if checkpoint is not None:
        if type(checkpoint) is not PostActivationRestoreCheckpoint:
            raise TypeError("exact v2 restoration checkpoint required")
        checkpoint=PostActivationRestoreCheckpoint.model_validate_json(checkpoint.model_dump_json())
        if ((checkpoint.user_id,checkpoint.instance_id)!=(authority.user_id,authority.instance_id)
                or type(expected_sha256) is not str or len(expected_sha256)!=64
                or not expected_sha256.isascii()
                or not hmac.compare_digest(post_checkpoint_digest(checkpoint),expected_sha256)):
            raise PermissionDenied("independently pinned scoped v2 checkpoint required")
    try:
        with connection.transaction(),connection.cursor(row_factory=dict_row) as cur:
            cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            _timeouts(cur)
            current,blockers=_post_snapshot(cur,authority)
            if checkpoint is None:
                if blockers:
                    raise VersionConflict("v2 restoration baseline inconsistent: "+",".join(blockers))
                return {"type":"memory_post_restore_checkpoint","checkpoint":current.model_dump(mode="json"),
                        "checkpoint_sha256":post_checkpoint_digest(current),**_FLAGS,
                        "semantics":"PROTECT OUTSIDE RESTORED DATABASE; no startup approval"}
            differing,blockers=_compare_post_checkpoint(checkpoint,current,blockers)
            return {"type":"memory_post_restore_verification","user_id":str(authority.user_id),
                "instance_id":str(authority.instance_id),"principal_id":str(authority.principal_id),
                "checkpoint_sha256":expected_sha256,"checkpoint_matches":not blockers,
                "expected_historical_revision":checkpoint.historical_revision,
                "current_historical_revision":current.historical_revision,
                "differing_surfaces":differing,"blockers":blockers,
                "remaining_blockers":["LATEST_EXTERNAL_CHECKPOINT_PROVENANCE_NOT_VERIFIED",
                    "CROSS_OWNER_AND_EXTERNAL_COPY_RECONCILIATION_REQUIRED",
                    "POST_ACTIVATION_STARTUP_RELEASE_NOT_AUTHORIZED"],**_FLAGS,
                "semantics":"EXACT OFFLINE SCOPED METADATA COMPARISON ONLY; keep restore quarantined"}
    except (LockNotAvailable,DeadlockDetected,QueryCanceled) as exc:
        raise VersionConflict("v2 restoration verification unavailable") from exc


def capture_post_activation_checkpoint(connection,authority):
    return _offline(connection,authority)


def verify_post_activation_checkpoint(connection,authority,checkpoint,*,expected_sha256):
    if type(checkpoint) is not PostActivationRestoreCheckpoint:
        raise TypeError("exact v2 restoration checkpoint required")
    return _offline(connection,authority,checkpoint,expected_sha256)
