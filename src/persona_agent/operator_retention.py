"""Trusted local governance review. No erase, retention timer, or worker admission.

Only opaque external references are stored. References are operator-attested,
not verified policy contents or a certification of copy inventory.
"""
import hashlib
import hmac
import json
from uuid import UUID,uuid4,uuid5,NAMESPACE_URL
from psycopg.rows import dict_row
from psycopg.errors import UniqueViolation,LockNotAvailable,DeadlockDetected,QueryCanceled
from .admin_configuration import _authority
from .model_registry import _scope
from .operation_contracts import require_idle
from .runtime import PermissionDenied,VersionConflict,IdempotencyConflict
from .retention_contracts import RetentionReview

_FLAGS={"erasure_confirmed":False,"propagation_complete":False,"execution_authorized":False,
        "policy_enforced":False,"selection_changed":False,
        "semantics":"OPERATOR_ATTESTED_REFERENCES_ONLY; request remains pending; no deletion or schedule"}

def _validate(authority,change):
    _authority(authority)
    if type(change) is not RetentionReview:
        raise TypeError("expected exact retention review")
    return RetentionReview.model_validate_json(change.model_dump_json())

def _digest(auth,change):
    return hashlib.sha256(json.dumps({"domain":"memory.retention.review.v1",
        "user_id":str(auth.user_id),"instance_id":str(auth.instance_id),
        "principal_id":str(auth.principal_id),"change":change.model_dump(mode="json")},
        sort_keys=True,separators=(",",":"),allow_nan=False).encode()).hexdigest()

def _timeouts(cur):
    cur.execute("SET LOCAL lock_timeout='2s'")
    cur.execute("SET LOCAL statement_timeout='5s'")

def _public(row):
    from datetime import datetime
    return {k:str(v) if isinstance(v,UUID) else v.isoformat() if isinstance(v,datetime) else v
            for k,v in row.items()}

def _base(auth):
    return {"user_id":str(auth.user_id),"instance_id":str(auth.instance_id),
            "principal_id":str(auth.principal_id),**_FLAGS}

def _latest(cur,auth,memory_id):
    cur.execute("""SELECT review_revision,blocker,policy_ref,inventory_ref
                   FROM memory_retention_reviews WHERE user_id=%s AND instance_id=%s AND memory_id=%s
                   ORDER BY review_revision DESC LIMIT 1""",(auth.user_id,auth.instance_id,memory_id))
    row=cur.fetchone()
    return _public(row) if row else {"review_revision":0,"blocker":"NOT_REVIEWED","policy_ref":None,"inventory_ref":None}

def _target(cur,auth,change,*,lock=False):
    cur.execute("""SELECT memory_id,request_id AS erasure_request_id,requested_version,status
                   FROM memory_erasure_requests WHERE user_id=%s AND instance_id=%s AND memory_id=%s
                   AND request_id=%s AND requested_version=%s"""+(" FOR UPDATE" if lock else ""),
                (auth.user_id,auth.instance_id,change.memory_id,change.erasure_request_id,change.requested_version))
    row=cur.fetchone()
    if row is None:
        raise PermissionDenied("erasure request unavailable")
    return {**_public(row),**_latest(cur,auth,change.memory_id)}

def list_retention_requests(connection,authority,*,after=None,limit=50):
    require_idle(connection)
    _authority(authority)
    if (after is not None and type(after) is not UUID) or type(limit) is not int or not 1<=limit<=100:
        raise ValueError("invalid retention page")
    with connection.transaction(),connection.cursor(row_factory=dict_row) as cur:
        cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        _timeouts(cur)
        _scope(cur,authority.user_id,authority.instance_id)
        cur.execute("""SELECT e.memory_id,e.request_id AS erasure_request_id,e.requested_version,e.status,e.recorded_at,
                       coalesce(r.review_revision,0) AS review_revision,coalesce(r.blocker,'NOT_REVIEWED') AS blocker,
                       r.policy_ref,r.inventory_ref
                       FROM memory_erasure_requests e LEFT JOIN LATERAL
                       (SELECT review_revision,blocker,policy_ref,inventory_ref FROM memory_retention_reviews r
                        WHERE r.user_id=e.user_id AND r.instance_id=e.instance_id AND r.memory_id=e.memory_id
                        ORDER BY review_revision DESC LIMIT 1) r ON true
                       WHERE e.user_id=%s AND e.instance_id=%s AND (%s::uuid IS NULL OR e.memory_id>%s)
                       ORDER BY e.memory_id LIMIT %s""",(authority.user_id,authority.instance_id,after,after,limit+1))
        rows=cur.fetchall()
        return {"type":"retention_requests",**_base(authority),
                "records":[_public(r) for r in rows[:limit]],
                "next_after":str(rows[limit-1]["memory_id"]) if len(rows)>limit else None}

def preview_retention_review(connection,authority,change):
    require_idle(connection)
    change=_validate(authority,change)
    with connection.transaction(),connection.cursor(row_factory=dict_row) as cur:
        cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        _timeouts(cur)
        _scope(cur,authority.user_id,authority.instance_id)
        target=_target(cur,authority,change)
        return {"type":"retention_review_preview",**_base(authority),"target":target,
                "change":change.model_dump(mode="json"),"approval_sha256":_digest(authority,change),
                "expected_revision_matches":target["review_revision"]==change.expected_review_revision}

def _prior(cur,auth,request_id):
    cur.execute("""SELECT * FROM memory_retention_reviews WHERE user_id=%s AND instance_id=%s AND request_id=%s""",
                (auth.user_id,auth.instance_id,request_id))
    row=cur.fetchone()
    if row is not None and row["principal_id"]!=auth.principal_id:
        raise PermissionDenied("retention review receipt unavailable")
    return row

def _receipt(row,auth,current_revision,*,replayed):
    return {"type":"retention_review_receipt",**_base(auth),**_public(row),
            "current_review_revision":current_revision,"erasure_status":"PENDING_RETENTION_REVIEW","replayed":replayed}

def read_retention_receipt(connection,authority,request_id):
    require_idle(connection)
    _authority(authority)
    if type(request_id) is not UUID:
        raise ValueError("invalid review request identifier")
    with connection.transaction(),connection.cursor(row_factory=dict_row) as cur:
        cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        _timeouts(cur)
        _scope(cur,authority.user_id,authority.instance_id)
        row=_prior(cur,authority,request_id)
        if row is None:
            raise PermissionDenied("retention review receipt unavailable")
        current=_latest(cur,authority,row["memory_id"])["review_revision"]
        return _receipt(row,authority,current,replayed=False)

def apply_retention_review(connection,authority,change,*,confirmed_sha256):
    require_idle(connection)
    change=_validate(authority,change)
    digest=_digest(authority,change)
    if type(confirmed_sha256) is not str or len(confirmed_sha256)!=64 or not confirmed_sha256.isascii() or not hmac.compare_digest(digest,confirmed_sha256):
        raise PermissionDenied("exact review confirmation required")
    uid,iid=authority.user_id,authority.instance_id
    try:
        with connection.transaction(),connection.cursor(row_factory=dict_row) as cur:
            _timeouts(cur)
            _scope(cur,uid,iid)
            # Serialize review revisions by locking the original immutable request.
            # No Memory mutation, selection lock, provider I/O or destructive work.
            target=_target(cur,authority,change,lock=True)
            prior=_prior(cur,authority,change.request_id)
            if prior is not None:
                if prior["approval_sha256"]!=digest:
                    raise IdempotencyConflict("retention review request reused")
                return _receipt(prior,authority,target["review_revision"],replayed=True)
            if target["review_revision"]!=change.expected_review_revision:
                raise VersionConflict("retention review revision changed")
            revision=change.expected_review_revision+1
            stream=uuid5(NAMESPACE_URL,f"persona-agent/memory-retention/{iid}")
            event=uuid4()
            cur.execute("""INSERT INTO event_streams(stream_id,user_id,instance_id,domain)
                           VALUES(%s,%s,%s,'memory_retention') ON CONFLICT(stream_id) DO NOTHING""",(stream,uid,iid))
            cur.execute("""UPDATE event_streams SET last_sequence=last_sequence+1
                           WHERE stream_id=%s AND user_id=%s AND instance_id=%s RETURNING last_sequence""",(stream,uid,iid))
            sequence=cur.fetchone()
            if sequence is None:
                raise PermissionDenied("retention event stream unavailable")
            detail={"memory_id":str(change.memory_id),"erasure_request_id":str(change.erasure_request_id),
                    "requested_version":change.requested_version,"review_revision":revision,
                    "blocker":change.blocker,"principal_id":str(authority.principal_id),
                    "approval_sha256":digest,"erasure_confirmed":False,"execution_authorized":False}
            cur.execute("""INSERT INTO events(event_id,event_type,schema_version,user_id,instance_id,
                           stream_id,stream_sequence,source_id,trust_level,correlation_id,payload)
                           VALUES(%s,'memory.retention.reviewed.v1',1,%s,%s,%s,%s,%s,
                                  'TRUSTED_PLATFORM',%s,%s::jsonb)""",
                        (event,uid,iid,stream,sequence["last_sequence"],"retention.operator:"+str(authority.principal_id),
                         change.request_id,json.dumps(detail)))
            cur.execute("INSERT INTO outbox(outbox_id,event_id) VALUES(%s,%s)",(uuid4(),event))
            cur.execute("""INSERT INTO memory_retention_reviews(user_id,instance_id,memory_id,erasure_request_id,
                           requested_version,review_revision,request_id,principal_id,blocker,policy_ref,inventory_ref,
                           approval_sha256,event_id) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *""",
                        (uid,iid,change.memory_id,change.erasure_request_id,change.requested_version,revision,
                         change.request_id,authority.principal_id,change.blocker,change.policy_ref,change.inventory_ref,digest,event))
            return _receipt(cur.fetchone(),authority,revision,replayed=False)
    except UniqueViolation as exc:
        raise IdempotencyConflict("retention review request already committed") from exc
    except (LockNotAvailable,DeadlockDetected,QueryCanceled) as exc:
        raise VersionConflict("retention review contention; reload") from exc
