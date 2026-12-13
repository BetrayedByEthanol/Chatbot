"""Read-only bounded exact Memory audit projection.

Fingerprints, idempotency keys, source labels, raw journal payloads and
candidate content are never returned. This projection does not approve their
retention, deletion, or replay.
"""
from time import monotonic
from uuid import UUID
from psycopg.rows import dict_row
from psycopg.errors import LockNotAvailable,DeadlockDetected,QueryCanceled
from pydantic import ValidationError
from .admin_configuration import _authority
from .model_registry import _scope
from .operation_contracts import require_idle
from .operator_retention import _timeouts
from .memory_erasure_contracts import MemoryErasurePlanRequest
from .memory_identity import historical_write_receipt,identity_snapshot,_WRITE_TYPES
from .memory_audit_contracts import CandidateDecisionSnapshot,CandidateDecisionHistory
from .memory_removal import _journal_inventory
from .runtime import PermissionDenied,VersionConflict

AUDIT_LIMIT=64
# Fixed owner-specific projections; no caller relation or field selector.
_CANDIDATES=(
    ("EXPLICIT_EXTRACTION","memory_extraction_candidates","target_memory_id","target_version"),
    ("REVIEWED_MODEL","memory_model_candidates","approved_memory_id","approved_version"),
)

def preview_memory_audit(connection,authority,request):
    require_idle(connection)
    _authority(authority)
    if type(request) is not MemoryErasurePlanRequest:
        raise TypeError("expected exact pending Memory audit request")
    request=MemoryErasurePlanRequest.model_validate_json(request.model_dump_json())
    uid,iid=authority.user_id,authority.instance_id
    mid=request.memory_id
    deadline=monotonic()+5
    def bounded():
        if monotonic()>deadline:
            raise VersionConflict("Memory audit time bound reached")
    try:
        with connection.transaction(),connection.cursor(row_factory=dict_row) as cur:
            cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            _timeouts(cur)
            _scope(cur,uid,iid)
            cur.execute("""SELECT status FROM memory_erasure_requests
                           WHERE user_id=%s AND instance_id=%s AND memory_id=%s
                             AND request_id=%s AND requested_version=%s""",
                        (uid,iid,mid,request.erasure_request_id,request.requested_version))
            row=cur.fetchone()
            if row is None or row["status"]!="PENDING_RETENTION_REVIEW":
                raise PermissionDenied("exact pending Memory audit target unavailable")
            identity=identity_snapshot(cur,uid,iid,mid)
            blockers=[]
            if (identity.version!=request.requested_version or identity.record_status!="RETRACTED"
                    or identity.content_state!="PRESENT"):
                blockers.append("REQUEST_TARGET_CHANGED")
            candidate_groups=[]
            for origin,table,key,version in _CANDIDATES:
                bounded()
                cur.execute(f"""SELECT c.candidate_id,c.source_turn_id,c.source_event_id,c.status,
                                c.{key} AS target_memory_id,c.{version} AS target_version,
                                v.event_id AS target_revision_event_id
                                FROM {table} c LEFT JOIN memory_revisions v
                                  ON v.user_id=c.user_id AND v.instance_id=c.instance_id
                                 AND v.memory_id=c.{key} AND v.version=c.{version}
                                WHERE c.user_id=%s AND c.instance_id=%s AND c.{key}=%s
                                ORDER BY c.candidate_id LIMIT %s""",(uid,iid,mid,AUDIT_LIMIT+1))
                rows=cur.fetchall()
                if len(rows)>AUDIT_LIMIT:
                    blockers.append(origin+"_BOUND_REACHED")
                decisions=[]
                invalid=0
                for candidate in rows[:AUDIT_LIMIT]:
                    try:
                        decisions.append(CandidateDecisionSnapshot(origin=origin,**candidate).model_dump(mode="json"))
                    except (ValidationError,ValueError,TypeError):
                        invalid+=1
                if invalid:
                    blockers.append(origin+"_TARGET_LINEAGE_INCONSISTENT")
                candidate_groups.append({"origin":origin,"observed_count_lower_bound":len(rows),
                    "truncated":len(rows)>AUDIT_LIMIT,"inconsistent_count":invalid,"decisions":decisions})
            bounded()
            cur.execute("""SELECT receipt_id FROM command_receipts
                           WHERE user_id=%s AND instance_id=%s AND result_json->>'memory_id'=%s
                             AND command_type=ANY(%s::text[]) ORDER BY receipt_id LIMIT %s""",
                        (uid,iid,str(mid),list(_WRITE_TYPES),AUDIT_LIMIT+1))
            rows=cur.fetchall()
            if len(rows)>AUDIT_LIMIT:
                blockers.append("MEMORY_WRITE_RECEIPT_BOUND_REACHED")
            receipts=[]
            invalid=0
            for receipt in rows[:AUDIT_LIMIT]:
                bounded()
                try:
                    historical=historical_write_receipt(cur,uid,iid,mid,receipt["receipt_id"])
                    receipts.append(historical.model_dump(mode="json"))
                except (PermissionDenied,VersionConflict):
                    invalid+=1
            if invalid:
                blockers.append("MEMORY_WRITE_RECEIPT_LINEAGE_INCONSISTENT")
            bounded()
            journal=_journal_inventory(cur,uid,iid,mid)
            bounded()
            if any(group["truncated"] for group in journal.values()):
                blockers.append("JOURNAL_COUNT_BOUND_REACHED")
            return {"type":"memory_audit_preview","user_id":str(uid),"instance_id":str(iid),
                "principal_id":str(authority.principal_id),"request":request.model_dump(mode="json"),
                "identity":identity.model_dump(mode="json"),"candidate_groups":candidate_groups,
                "memory_write_receipts":receipts,"inconsistent_receipt_count":invalid,
                "known_journal_copies":journal,"audit_blockers":blockers,
                "fingerprint_disposition":"REVIEW_REQUIRED; existing exact command replay unchanged",
                "candidate_disposition":"LIVE_PROJECTION; archive schema reserved, activation not approved",
                "event_payload_disposition":"REVIEW_REQUIRED; top-level counts are not payload certification",
                "read_only":True,"audit_complete":False,"retention_approved":False,
                "execution_authorized":False,"erasure_authorized":False,"erasure_confirmed":False,
                "propagation_complete":False,"content_deleted":False,"selection_changed":False}
    except (LockNotAvailable,DeadlockDetected,QueryCanceled) as exc:
        raise VersionConflict("Memory audit unavailable; reload") from exc


def _candidate_history(cur,uid,iid,mid,origin,candidate_id):
    """Fixed exact metadata read, including the reserved archived shape."""
    cur.execute("""SELECT 1 FROM memory_erasure_preparations
                   WHERE user_id=%s AND instance_id=%s AND memory_id=%s""",(uid,iid,mid))
    if cur.fetchone() is None:
        raise PermissionDenied("prepared Memory candidate history unavailable")
    identity=identity_snapshot(cur,uid,iid,mid)
    cur.execute("""SELECT candidate_id,source_turn_id,source_event_id,status,
                          target_memory_id,target_version,target_revision_event_id
                   FROM memory_candidate_audit
                   WHERE user_id=%s AND instance_id=%s AND origin=%s AND candidate_id=%s
                     AND target_memory_id=%s""",(uid,iid,origin,candidate_id,mid))
    row=cur.fetchone()
    storage_state="ARCHIVED"
    if row is None:
        if identity.content_state!="PRESENT":
            raise PermissionDenied("content-free identity requires archived candidate history")
        storage_state="LIVE_PROJECTION"
        # Only the fixed table/column literals above may form a query.
        matches=[spec for spec in _CANDIDATES if spec[0]==origin]
        if len(matches)!=1:
            raise ValueError("unknown candidate origin")
        _,table,key,version=matches[0]
        cur.execute(f"""SELECT c.candidate_id,c.source_turn_id,c.source_event_id,c.status,
                                c.{key} AS target_memory_id,c.{version} AS target_version,
                                v.event_id AS target_revision_event_id
                         FROM {table} c LEFT JOIN memory_revisions v
                           ON v.user_id=c.user_id AND v.instance_id=c.instance_id
                          AND v.memory_id=c.{key} AND v.version=c.{version}
                         WHERE c.user_id=%s AND c.instance_id=%s AND c.{key}=%s
                           AND c.candidate_id=%s""",(uid,iid,mid,candidate_id))
        row=cur.fetchone()
    if row is None:
        raise PermissionDenied("exact Memory candidate history unavailable")
    try:
        decision=CandidateDecisionSnapshot(origin=origin,**row)
        cur.execute("""SELECT event_id FROM memory_revisions
                       WHERE user_id=%s AND instance_id=%s AND memory_id=%s AND version=%s""",
                    (uid,iid,mid,decision.target_version))
        revision=cur.fetchone()
        if revision is None or revision["event_id"]!=decision.target_revision_event_id:
            raise ValueError("candidate target revision mismatch")
        return CandidateDecisionHistory(identity=identity,decision=decision,storage_state=storage_state)
    except (ValidationError,ValueError,TypeError) as exc:
        raise VersionConflict("Memory candidate history inconsistent") from exc


def read_memory_candidate_decision(connection,authority,memory_id,candidate_id,*,origin):
    """Trusted, read-only exact candidate history for an already prepared target."""
    require_idle(connection)
    _authority(authority)
    if (type(memory_id) is not UUID or type(candidate_id) is not UUID
            or type(origin) is not str or origin not in ("EXPLICIT_EXTRACTION","REVIEWED_MODEL")):
        raise ValueError("exact opaque candidate identity and origin required")
    try:
        with connection.transaction(),connection.cursor(row_factory=dict_row) as cur:
            cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            _timeouts(cur)
            uid,iid=authority.user_id,authority.instance_id
            _scope(cur,uid,iid)
            return _candidate_history(cur,uid,iid,memory_id,origin,candidate_id)
    except (LockNotAvailable,DeadlockDetected,QueryCanceled) as exc:
        raise VersionConflict("Memory candidate history unavailable; reload") from exc
