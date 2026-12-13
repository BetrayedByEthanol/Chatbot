"""Content-free identity and historical write receipt reads.

No body/slot/source text, raw request fingerprint, candidate text, or
generic receipt export. Exact trusted operator scope; no owner mutation.
"""
from uuid import UUID
from psycopg.rows import dict_row
from psycopg.errors import LockNotAvailable,DeadlockDetected,QueryCanceled
from pydantic import ValidationError
from .admin_configuration import _authority
from .model_registry import _scope
from .operation_contracts import require_idle
from .operator_retention import _timeouts
from .runtime import PermissionDenied,VersionConflict
from .memory_contracts import MemoryIdentitySnapshot,MemoryHistoricalReceipt,MemoryWriteResult

_WRITE_TYPES=("memory.admit.v1","memory.amend.v1","memory.admin.amend.v1")

def identity_snapshot(cur,uid,iid,mid):
    cur.execute("""SELECT user_id,instance_id,memory_id,version,record_status,content_state
                   FROM memory_records WHERE user_id=%s AND instance_id=%s AND memory_id=%s""",
                (uid,iid,mid))
    row=cur.fetchone()
    if row is None:
        raise PermissionDenied("Memory identity unavailable")
    try:
        return MemoryIdentitySnapshot.model_validate(row)
    except ValidationError as exc:
        raise VersionConflict("Memory identity metadata inconsistent") from exc

def require_content_identity(cur,uid,iid,mid):
    if mid is not None and identity_snapshot(cur,uid,iid,mid).content_state!="PRESENT":
        raise VersionConflict("content-free Memory identity has no candidate approval; read historical receipt")

def historical_write_receipt(cur,uid,iid,mid,receipt_id):
    identity=identity_snapshot(cur,uid,iid,mid)
    cur.execute("""SELECT receipt_id,event_id,result_json,memory_replay_state FROM command_receipts
                   WHERE user_id=%s AND instance_id=%s AND receipt_id=%s
                     AND command_type=ANY(%s::text[])
                     AND result_json->>'memory_id'=%s""",
                (uid,iid,receipt_id,list(_WRITE_TYPES),str(mid)))
    row=cur.fetchone()
    if row is None:
        raise PermissionDenied("Memory write receipt unavailable")
    try:
        # Exact allowlisted result shape. Never return arbitrary JSON or
        # reconstruct a command from stored text or its fingerprint.
        result=MemoryWriteResult.model_validate(row["result_json"])
        if result.event_id!=row["event_id"] or (result.event_id is None)!=result.unchanged:
            raise ValueError("receipt event mismatch")
        cur.execute("""SELECT event_id FROM memory_revisions
                       WHERE user_id=%s AND instance_id=%s AND memory_id=%s AND version=%s""",
                    (uid,iid,mid,result.version))
        revision=cur.fetchone()
        if revision is None or (result.event_id is not None and revision["event_id"]!=result.event_id):
            raise ValueError("receipt revision mismatch")
        result=result.model_copy(update={"replayed":True})
        return MemoryHistoricalReceipt(receipt_id=row["receipt_id"],identity=identity,result=result,
                                       replay_state=row["memory_replay_state"])
    except (ValidationError,ValueError,TypeError) as exc:
        raise VersionConflict("historical Memory receipt inconsistent") from exc

def _read(connection,authority,memory_id,receipt_id=None):
    require_idle(connection)
    _authority(authority)
    if type(memory_id) is not UUID or (receipt_id is not None and type(receipt_id) is not UUID):
        raise ValueError("exact opaque identity required")
    try:
        with connection.transaction(),connection.cursor(row_factory=dict_row) as cur:
            cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            _timeouts(cur)
            uid,iid=authority.user_id,authority.instance_id
            _scope(cur,uid,iid)
            if receipt_id is None:
                return identity_snapshot(cur,uid,iid,memory_id)
            return historical_write_receipt(cur,uid,iid,memory_id,receipt_id)
    except (LockNotAvailable,DeadlockDetected,QueryCanceled) as exc:
        raise VersionConflict("Memory identity read unavailable; reload") from exc

def read_memory_identity(connection,authority,memory_id):
    return _read(connection,authority,memory_id)

def read_memory_write_receipt(connection,authority,memory_id,receipt_id):
    if type(receipt_id) is not UUID:
        raise ValueError("exact receipt identity required")
    return _read(connection,authority,memory_id,receipt_id)
