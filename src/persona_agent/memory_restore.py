"""Operator-only pre-activation Memory restoration checkpoint.

Verify against an independently retained trusted digest, not a checkpoint
regenerated from the restored database. No automatic repair, service start,
global replay, mutation, or proof of complete restoration.
"""
import hmac
from time import monotonic
from psycopg.rows import dict_row
from psycopg.errors import LockNotAvailable,DeadlockDetected,QueryCanceled
from .admin_configuration import _authority
from .model_registry import _scope
from .operation_contracts import require_idle
from .operator_retention import _public,_timeouts
from .memory_removal import _activation_guards,_audit_activation_guards
from .memory_removal_contracts import DirectMemoryRemovalCounts
from .memory_restore_contracts import (MemoryRestoreCheckpoint,RestoreSurfacePin,
    RESTORE_SURFACES,ROW_LIMIT,metadata_digest,checkpoint_digest)
from .runtime import PermissionDenied,VersionConflict

# These fixed projections contain only governance/identity metadata. Never
# hash raw value/slot/source text, request fingerprints, or journal payloads.
# Opaque approval/manifest digests are already hashes of metadata commands.
_QUERIES=(
    """SELECT memory_id,request_id,requested_version,status,event_id,recorded_at
       FROM memory_erasure_requests WHERE user_id=%s AND instance_id=%s ORDER BY memory_id""",
    """SELECT memory_id,erasure_request_id,requested_version,review_revision,request_id,principal_id,
              blocker,policy_ref,inventory_ref,approval_sha256,event_id,recorded_at
       FROM memory_retention_reviews WHERE user_id=%s AND instance_id=%s ORDER BY memory_id,review_revision""",
    """SELECT conversation_id,source_turn_id,memory_id,erasure_request_id,requested_version,
              request_id,principal_id,authorization_ref,disposition_ref,expected_historical_revision,
              historical_revision,approval_sha256,event_id,recorded_at
       FROM memory_source_withdrawals WHERE user_id=%s AND instance_id=%s ORDER BY source_turn_id""",
    """SELECT memory_id,erasure_request_id,requested_version,request_id,principal_id,
              review_revision,historical_revision,fence_revision,policy_ref,inventory_ref,authorization_ref,
              manifest_version,manifest_sha256,approval_sha256,owner_counts,source_count,event_id,recorded_at
       FROM memory_erasure_preparations WHERE user_id=%s AND instance_id=%s ORDER BY memory_id""",
    """SELECT m.memory_id,m.version,m.record_status,m.content_state,m.source_conversation_id,m.source_turn_id
       FROM memory_records m JOIN memory_erasure_requests e
         ON e.user_id=m.user_id AND e.instance_id=m.instance_id AND e.memory_id=m.memory_id
       WHERE m.user_id=%s AND m.instance_id=%s ORDER BY m.memory_id""",
    """SELECT r.memory_id,r.version,r.record_status,r.content_state,r.action,
              r.source_conversation_id,r.source_turn_id,r.event_id,r.admin_approval_id
       FROM memory_revisions r JOIN memory_erasure_requests e
         ON e.user_id=r.user_id AND e.instance_id=r.instance_id AND e.memory_id=r.memory_id
       WHERE r.user_id=%s AND r.instance_id=%s ORDER BY r.memory_id,r.version""",
)
_FLAGS={"read_only":True,"restoration_complete":False,"startup_authorized":False,
        "execution_authorized":False,"erasure_confirmed":False,"propagation_complete":False,
        "content_deleted":False,"selection_changed":False,"policy_enforced":False}

def _snapshot(cur,authority,*,post_activation=False):
    uid,iid=authority.user_id,authority.instance_id
    _scope(cur,uid,iid)
    # Canonical timestamp representation independent of restored session TZ.
    cur.execute("SET LOCAL TIME ZONE 'UTC'")
    deadline=monotonic()+5
    cur.execute("""SELECT revision FROM historical_recall_revisions
                   WHERE user_id=%s AND instance_id=%s""",(uid,iid))
    row=cur.fetchone()
    if row is None:
        raise VersionConflict("historical revision unavailable")
    revision=row["revision"]
    pins=[]
    groups=[]
    for surface,query in zip(RESTORE_SURFACES,_QUERIES):
        if monotonic()>deadline:
            raise VersionConflict("Memory restoration checkpoint time bound reached")
        cur.execute(query+" LIMIT %s",(uid,iid,ROW_LIMIT+1))
        rows=cur.fetchall()
        if len(rows)>ROW_LIMIT:
            raise VersionConflict("Memory restoration checkpoint bound reached")
        if surface=="memory_erasure_preparations":
            # Never hash arbitrary owner_counts JSON; project its exact
            # fixed count contract before including in metadata digest.
            from pydantic import ValidationError
            try:
                for r in rows:
                    r["owner_counts"]=DirectMemoryRemovalCounts.model_validate(r["owner_counts"]).model_dump(mode="json")
            except ValidationError as exc:
                raise VersionConflict("prepared owner count metadata inconsistent") from exc
        pins.append(RestoreSurfacePin(surface=surface,count=len(rows),
            metadata_sha256=metadata_digest([_public(r) for r in rows])))
        groups.append(rows)
    pending,reviews,withdrawals,preparations,identities,revisions=groups
    blockers=[]
    ids={r["memory_id"]:r for r in identities}
    prepared={r["memory_id"] for r in preparations}
    chains={}
    for r in revisions:
        chains.setdefault(r["memory_id"],[]).append(r)
    for e in pending:
        mid=e["memory_id"]
        target=ids.get(mid)
        chain=chains.get(mid,[])
        if (e["status"]!="PENDING_RETENTION_REVIEW" or target is None
            or target["version"]!=e["requested_version"] or target["record_status"]!="RETRACTED"
            or (target["content_state"]!="PRESENT" and not (post_activation
                and target["content_state"]=="TOMBSTONE" and mid in prepared))
            or len(chain)!=e["requested_version"]
            or any(r["version"]!=n or r["content_state"]!=target["content_state"] for n,r in enumerate(chain,1))
            or not chain or chain[-1]["record_status"]!="RETRACTED"
            or chain[-1]["source_turn_id"]!=target["source_turn_id"]
            or chain[-1]["source_conversation_id"]!=target["source_conversation_id"]):
            blockers.append("PENDING_IDENTITY_OR_CHAIN_INCONSISTENT")
            break
    if len(identities)!=len(pending):
        blockers.append("PENDING_IDENTITY_COUNT_INCONSISTENT")
    if any(w["historical_revision"]>revision for w in withdrawals) or any(
            p["fence_revision"]>revision for p in preparations):
        blockers.append("HISTORICAL_FENCE_REGRESSED")
    if any(p["owner_counts"]["memory_revisions"]!=p["requested_version"] for p in preparations):
        blockers.append("PREPARATION_REVISION_COUNT_INCONSISTENT")
    cur.execute("""SELECT EXISTS(SELECT 1 FROM memory_source_withdrawals w
                         WHERE w.user_id=%s AND w.instance_id=%s
                           AND source_not_withdrawn(w.user_id,w.instance_id,w.source_turn_id)) AS inconsistent""",
                (uid,iid))
    if cur.fetchone()["inconsistent"]:
        blockers.append("WITHDRAWAL_GATE_INCONSISTENT")
    if not post_activation and not _activation_guards(cur):
        blockers.append("TOMBSTONE_ACTIVATION_GUARDS_NOT_VERIFIED")
    if not post_activation and not _audit_activation_guards(cur):
        blockers.append("AUDIT_ACTIVATION_GUARDS_NOT_VERIFIED")
    if monotonic()>deadline:
        raise VersionConflict("Memory restoration checkpoint time bound reached")
    return MemoryRestoreCheckpoint(user_id=uid,instance_id=iid,historical_revision=revision,
                                    pins=tuple(pins)),blockers

def capture_memory_restore_checkpoint(connection,authority):
    require_idle(connection)
    _authority(authority)
    try:
        with connection.transaction(),connection.cursor(row_factory=dict_row) as cur:
            cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            _timeouts(cur)
            checkpoint,blockers=_snapshot(cur,authority)
            if blockers:
                raise VersionConflict("Memory restoration baseline inconsistent: "+",".join(blockers))
            return {"type":"memory_restore_checkpoint","checkpoint":checkpoint.model_dump(mode="json"),
                    "checkpoint_sha256":checkpoint_digest(checkpoint),
                    **_FLAGS,"semantics":"PROTECT OUTSIDE RESTORED DATABASE; no startup approval"}
    except (LockNotAvailable,DeadlockDetected,QueryCanceled) as exc:
        raise VersionConflict("Memory restoration baseline unavailable") from exc

def _compare_checkpoint(expected,current,local_blockers):
    if (expected.user_id,expected.instance_id)!=(current.user_id,current.instance_id):
        raise PermissionDenied("restoration checkpoint scope mismatch")
    blockers=list(local_blockers)
    differing=[p.surface for p,q in zip(expected.pins,current.pins) if p!=q]
    if differing:
        blockers.append("CHECKPOINT_SURFACES_CHANGED")
    if current.historical_revision<expected.historical_revision:
        blockers.append("CHECKPOINT_HISTORICAL_REVISION_REGRESSED")
    return differing,blockers

def verify_memory_restore_checkpoint(connection,authority,checkpoint,*,expected_sha256):
    require_idle(connection)
    _authority(authority)
    if type(checkpoint) is not MemoryRestoreCheckpoint:
        raise TypeError("expected exact Memory restoration checkpoint")
    checkpoint=MemoryRestoreCheckpoint.model_validate_json(checkpoint.model_dump_json())
    if (checkpoint.user_id!=authority.user_id or checkpoint.instance_id!=authority.instance_id
            or type(expected_sha256) is not str or len(expected_sha256)!=64 or not expected_sha256.isascii()
            or not hmac.compare_digest(checkpoint_digest(checkpoint),expected_sha256)):
        raise PermissionDenied("independently pinned scoped restoration checkpoint required")
    try:
        with connection.transaction(),connection.cursor(row_factory=dict_row) as cur:
            cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            _timeouts(cur)
            current,blockers=_snapshot(cur,authority)
            differing,blockers=_compare_checkpoint(checkpoint,current,blockers)
            return {"type":"memory_restore_verification","user_id":str(authority.user_id),
                "instance_id":str(authority.instance_id),"principal_id":str(authority.principal_id),
                "checkpoint_sha256":expected_sha256,"checkpoint_matches":not blockers,
                "expected_historical_revision_floor":checkpoint.historical_revision,
                "current_historical_revision":current.historical_revision,
                "differing_surfaces":differing,"blockers":blockers,
                "remaining_blockers":["LATEST_EXTERNAL_CHECKPOINT_PROVENANCE_NOT_VERIFIED",
                    "EVENT_AND_RECEIPT_CONTENT_REPLAY_DISPOSITION_MISSING",
                    "CROSS_OWNER_AND_EXTERNAL_COPY_RECONCILIATION_REQUIRED",
                    "AUTOMATIC_STARTUP_INTERLOCK_NOT_IMPLEMENTED",
                    "POST_ACTIVATION_TOMBSTONE_RESTORE_CONTRACT_MISSING"],
                **_FLAGS,"semantics":"EXACT SCOPED METADATA COMPARISON ONLY; keep restore offline until authorized"}
    except (LockNotAvailable,DeadlockDetected,QueryCanceled) as exc:
        raise VersionConflict("Memory restoration verification unavailable") from exc
