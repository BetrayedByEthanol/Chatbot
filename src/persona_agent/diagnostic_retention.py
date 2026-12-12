"""Diagnostic owner policy and exact live-store erasure.

No Memory erasure, source deletion, buffer purge, backup/provider action, or
general-purpose SQL deletion interface. References are operator-attested.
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
from .diagnostic_collection import SCOPE_CAPACITY
from .diagnostic_retention_contracts import CHANGE,ApproveDiagnosticRetention,EraseCollectedDiagnostics
from .operator_retention import _public

_FLAGS={"scope":"COLLECTED_DIAGNOSTICS_LIVE_DATABASE_ONLY",
        "execution_authorized":False,"selection_changed":False,
        "memory_erasure_confirmed":False,"propagation_complete":False,
        "external_references_verified":False,
        "excluded_copies":["PROCESS_BUFFERS","PREVIOUS_INSPECTION_EXPORTS","EVENTS_AND_OTHER_OWNERS",
                           "WAL_BACKUPS_REPLICAS","PROVIDER_AND_EXTERNAL_COPIES"]}

def _base(auth):
    return {"user_id":str(auth.user_id),"instance_id":str(auth.instance_id),
            "principal_id":str(auth.principal_id),**_FLAGS}

def _timeouts(cur):
    cur.execute("SET LOCAL lock_timeout='2s'")
    cur.execute("SET LOCAL statement_timeout='5s'")

def _validate(auth,change):
    _authority(auth)
    if type(change) not in (ApproveDiagnosticRetention,EraseCollectedDiagnostics):
        raise TypeError("expected exact diagnostic retention command")
    return CHANGE.validate_json(change.model_dump_json())

def _digest(auth,change):
    return hashlib.sha256(json.dumps({"domain":"diagnostic.retention.v1",
        "user_id":str(auth.user_id),"instance_id":str(auth.instance_id),
        "principal_id":str(auth.principal_id),"change":change.model_dump(mode="json")},
        sort_keys=True,separators=(",",":"),allow_nan=False).encode()).hexdigest()

def _head(cur,auth,*,lock=False):
    uid,iid=auth.user_id,auth.instance_id
    _scope(cur,uid,iid)
    if lock:
        cur.execute("""INSERT INTO diagnostic_collection_scopes(user_id,instance_id)
                       VALUES(%s,%s) ON CONFLICT DO NOTHING""",(uid,iid))
    cur.execute("""SELECT retention_revision,retention_max_age_seconds,erased_through
                   FROM diagnostic_collection_scopes WHERE user_id=%s AND instance_id=%s"""
                +(" FOR UPDATE" if lock else ""),(uid,iid))
    row=cur.fetchone()
    head=dict(row) if row else {"retention_revision":0,"retention_max_age_seconds":None,"erased_through":None}
    head.update(policy_ref=None,inventory_ref=None)
    if head["retention_revision"]:
        cur.execute("""SELECT policy_ref,inventory_ref FROM diagnostic_retention_receipts
                       WHERE user_id=%s AND instance_id=%s AND revision=%s""",
                    (uid,iid,head["retention_revision"]))
        current=cur.fetchone()
        if current is None:
            raise VersionConflict("diagnostic retention policy receipt missing")
        head.update(current)
    return head

def _prior(cur,auth,request_id):
    cur.execute("""SELECT * FROM diagnostic_retention_receipts
                   WHERE user_id=%s AND instance_id=%s AND request_id=%s""",
                (auth.user_id,auth.instance_id,request_id))
    row=cur.fetchone()
    if row is not None and row["principal_id"]!=auth.principal_id:
        raise PermissionDenied("diagnostic retention receipt unavailable")
    return row

def _assessment(cur,auth,head,change):
    revision=head["retention_revision"]
    matches=revision==change.expected_revision
    cur.execute("SELECT clock_timestamp() AS now")
    now=cur.fetchone()["now"]
    is_policy=type(change) is ApproveDiagnosticRetention
    if not matches:
        reason="REVISION_CHANGED"
    elif is_policy and head["retention_max_age_seconds"] is not None and change.max_age_seconds>head["retention_max_age_seconds"]:
        reason="RETENTION_EXTENSION_NOT_SUPPORTED"
    elif not is_policy and (head["policy_ref"]!=change.policy_ref or head["inventory_ref"]!=change.inventory_ref
                           or head["retention_max_age_seconds"] is None):
        reason="APPROVED_POLICY_AND_INVENTORY_REQUIRED"
    elif not is_policy and change.through>now:
        reason="CUTOFF_IN_FUTURE"
    elif not is_policy and head["erased_through"] is not None and change.through<=head["erased_through"]:
        reason="CUTOFF_NOT_ADVANCING"
    else:
        reason=None
    # Fixed bounded sink: fail closed if an out-of-contract database exceeds
    # the existing collector capacity. No unbounded destructive maintenance.
    cur.execute("""SELECT count(*) AS n FROM (SELECT 1 FROM collected_diagnostics
                   WHERE user_id=%s AND instance_id=%s LIMIT %s) bounded""",
                (auth.user_id,auth.instance_id,SCOPE_CAPACITY+1))
    count=cur.fetchone()["n"]
    if count>SCOPE_CAPACITY:
        reason="OWNER_CAPACITY_EXCEEDED"
    affected=None
    if reason is None:
        if is_policy:
            cur.execute("""SELECT count(*) AS n FROM collected_diagnostics
                           WHERE user_id=%s AND instance_id=%s
                             AND expires_at>recorded_at+make_interval(secs=>%s)""",
                        (auth.user_id,auth.instance_id,change.max_age_seconds))
        else:
            cur.execute("""SELECT count(*) AS n FROM collected_diagnostics
                           WHERE user_id=%s AND instance_id=%s AND recorded_at<=%s""",
                        (auth.user_id,auth.instance_id,change.through))
        affected=cur.fetchone()["n"]
    return {"expected_revision_matches":matches,"eligible":reason is None,"blocker":reason,
            "observed_affected_count":affected,"observed_at":now.isoformat(),
            "count_is_snapshot":True}

def read_diagnostic_retention(connection,authority):
    require_idle(connection)
    _authority(authority)
    with connection.transaction(),connection.cursor(row_factory=dict_row) as cur:
        cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        _timeouts(cur)
        return {"type":"diagnostic_retention_policy",**_base(authority),
                "head":_public(_head(cur,authority)),"legacy_max_age_cap_seconds":900}

def preview_diagnostic_retention(connection,authority,change):
    require_idle(connection)
    change=_validate(authority,change)
    with connection.transaction(),connection.cursor(row_factory=dict_row) as cur:
        cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        _timeouts(cur)
        head=_head(cur,authority)
        return {"type":"diagnostic_retention_preview",**_base(authority),"head":_public(head),
                "change":change.model_dump(mode="json"),"approval_sha256":_digest(authority,change),
                **_assessment(cur,authority,head,change)}

def _receipt(row,auth,head,*,replayed):
    return {"type":"diagnostic_retention_receipt",**_base(auth),**_public(row),
            "current_revision":head["retention_revision"],"replayed":replayed,
            "live_store_erasure_committed":row["action"]=="ERASE_COLLECTED_DIAGNOSTICS",
            "policy_enforced_in_live_store":True}

def read_diagnostic_retention_receipt(connection,authority,request_id):
    require_idle(connection)
    _authority(authority)
    if type(request_id) is not UUID:
        raise ValueError("invalid request identifier")
    with connection.transaction(),connection.cursor(row_factory=dict_row) as cur:
        cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        _timeouts(cur)
        head=_head(cur,authority)
        row=_prior(cur,authority,request_id)
        if row is None:
            raise PermissionDenied("diagnostic retention receipt unavailable")
        return _receipt(row,authority,head,replayed=False)

def _event(cur,auth,change,revision,digest,shortened,deleted):
    uid,iid=auth.user_id,auth.instance_id
    stream=uuid5(NAMESPACE_URL,f"persona-agent/diagnostic-retention/{iid}")
    event=uuid4()
    cur.execute("""INSERT INTO event_streams(stream_id,user_id,instance_id,domain)
                   VALUES(%s,%s,%s,'diagnostic_retention') ON CONFLICT(stream_id) DO NOTHING""",(stream,uid,iid))
    cur.execute("""UPDATE event_streams SET last_sequence=last_sequence+1
                   WHERE stream_id=%s AND user_id=%s AND instance_id=%s RETURNING last_sequence""",(stream,uid,iid))
    sequence=cur.fetchone()
    if sequence is None:
        raise PermissionDenied("diagnostic retention stream unavailable")
    detail={"action":change.action,"revision":revision,"request_id":str(change.request_id),
            "principal_id":str(auth.principal_id),"approval_sha256":digest,
            "shortened_count":shortened,"deleted_count":deleted,
            "scope":"COLLECTED_DIAGNOSTICS_LIVE_DATABASE_ONLY","propagation_complete":False}
    cur.execute("""INSERT INTO events(event_id,event_type,schema_version,user_id,instance_id,
                   stream_id,stream_sequence,source_id,trust_level,correlation_id,payload)
                   VALUES(%s,'diagnostic.retention.changed.v1',1,%s,%s,%s,%s,%s,
                          'TRUSTED_PLATFORM',%s,%s::jsonb)""",
                (event,uid,iid,stream,sequence["last_sequence"],"diagnostic-retention.operator:"+str(auth.principal_id),
                 change.request_id,json.dumps(detail)))
    cur.execute("INSERT INTO outbox(outbox_id,event_id) VALUES(%s,%s)",(uuid4(),event))
    return event

def apply_diagnostic_retention(connection,authority,change,*,confirmed_sha256):
    require_idle(connection)
    change=_validate(authority,change)
    digest=_digest(authority,change)
    if (type(confirmed_sha256) is not str or len(confirmed_sha256)!=64 or not confirmed_sha256.isascii()
            or not hmac.compare_digest(digest,confirmed_sha256)):
        raise PermissionDenied("exact diagnostic retention approval required")
    uid,iid=authority.user_id,authority.instance_id
    try:
        with connection.transaction(),connection.cursor(row_factory=dict_row) as cur:
            _timeouts(cur)
            head=_head(cur,authority,lock=True)
            prior=_prior(cur,authority,change.request_id)
            if prior is not None:
                if prior["approval_sha256"]!=digest:
                    raise IdempotencyConflict("diagnostic retention request reused")
                return _receipt(prior,authority,head,replayed=True)
            assessment=_assessment(cur,authority,head,change)
            if not assessment["eligible"]:
                raise VersionConflict("diagnostic retention action blocked: "+assessment["blocker"])
            revision=head["retention_revision"]+1
            shortened=deleted=0
            cutoff=head["erased_through"]
            age=head["retention_max_age_seconds"]
            if type(change) is ApproveDiagnosticRetention:
                age=change.max_age_seconds
                # Shorten, never extend the original producer expiry. The
                # established read/prune predicates enforce it immediately.
                cur.execute("""UPDATE collected_diagnostics
                               SET expires_at=least(expires_at,recorded_at+make_interval(secs=>%s))
                               WHERE user_id=%s AND instance_id=%s
                                 AND expires_at>recorded_at+make_interval(secs=>%s)""",(age,uid,iid,age))
                shortened=cur.rowcount
            else:
                cutoff=change.through
                cur.execute("""DELETE FROM collected_diagnostics
                               WHERE user_id=%s AND instance_id=%s AND recorded_at<=%s""",(uid,iid,cutoff))
                deleted=cur.rowcount
            cur.execute("""UPDATE diagnostic_collection_scopes SET retention_revision=%s,
                           retention_max_age_seconds=%s,erased_through=%s
                           WHERE user_id=%s AND instance_id=%s""",(revision,age,cutoff,uid,iid))
            event=_event(cur,authority,change,revision,digest,shortened,deleted)
            cur.execute("""INSERT INTO diagnostic_retention_receipts(user_id,instance_id,revision,request_id,
                           principal_id,action,policy_ref,inventory_ref,authorization_ref,max_age_seconds,
                           erased_through,shortened_count,deleted_count,approval_sha256,event_id)
                           VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *""",
                        (uid,iid,revision,change.request_id,authority.principal_id,change.action,
                         change.policy_ref,change.inventory_ref,change.authorization_ref,age,cutoff,
                         shortened,deleted,digest,event))
            row=cur.fetchone()
            return _receipt(row,authority,{"retention_revision":revision},replayed=False)
    except UniqueViolation as exc:
        raise IdempotencyConflict("diagnostic retention request already committed") from exc
    except (LockNotAvailable,DeadlockDetected,QueryCanceled) as exc:
        raise VersionConflict("diagnostic retention contention; reload") from exc
