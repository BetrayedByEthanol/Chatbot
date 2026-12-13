"""Exact prepared Memory event history; no payload, labels, keys or error text."""
from uuid import UUID
from psycopg.rows import dict_row
from psycopg.errors import LockNotAvailable,DeadlockDetected,QueryCanceled
from pydantic import ValidationError

from .admin_configuration import _authority
from .model_registry import _scope
from .operation_contracts import require_idle
from .operator_retention import _timeouts
from .runtime import PermissionDenied,VersionConflict
from .memory_journal_contracts import JournalDeliveryCounts,MemoryJournalHistory,RetiredJournalDelivery

DELIVERY_LIMIT=256
_STATUSES=("PENDING","CLAIMED","PROCESSED","RETRY_PENDING","DEFERRED","FAILED","RETIRED")


def _journal_history(cur,uid,iid,mid,eid):
    cur.execute("""SELECT e.event_id,e.stream_id,e.stream_sequence,e.schema_version,e.event_type,
                          e.memory_replay_state AS replay_state,
                          e.memory_replay_disposition_ref AS disposition_ref,
                          e.memory_replay_target_id,
                          e.memory_payload_state AS payload_state,
                          e.memory_payload_disposition_ref AS payload_disposition_ref,
                          memory_journal_payload_shape_matches(e.user_id,e.instance_id,%s,e.event_id)
                            AS payload_shape_matches,
                          e.payload IS NOT NULL AS payload_present,
                          e.payload_ref IS NOT NULL AS payload_ref_present,
                          e.source_event_key IS NOT NULL AS source_event_key_present,
                          e.idempotency_key IS NOT NULL AS idempotency_key_present
                   FROM events e
                   WHERE e.user_id=%s AND e.instance_id=%s AND e.event_id=%s
                     AND memory_direct_journal_event(e.user_id,e.instance_id,%s,e.event_id)""",
                (mid,uid,iid,eid,mid))
    event=cur.fetchone()
    if event is None:
        raise PermissionDenied("exact prepared Memory event unavailable")
    target=event.pop("memory_replay_target_id")
    if target is not None and target!=mid:
        raise PermissionDenied("event retirement belongs to another prepared identity")
    cur.execute("""SELECT dispatched_at IS NOT NULL AS dispatched,
                          retired_at IS NOT NULL AS retired,retirement_disposition_ref
                   FROM outbox WHERE event_id=%s LIMIT 2""",(eid,))
    outbox=cur.fetchall()
    if len(outbox)>1:
        raise VersionConflict("journal outbox identity inconsistent")
    cur.execute("""SELECT status FROM event_deliveries WHERE event_id=%s
                   ORDER BY delivery_id LIMIT %s""",(eid,DELIVERY_LIMIT+1))
    rows=cur.fetchall()
    counts={status.lower():0 for status in _STATUSES}
    for row in rows:
        status=row["status"]
        if status not in _STATUSES:
            raise VersionConflict("unknown journal delivery state")
        counts[status.lower()]+=1
    try:
        deliveries=JournalDeliveryCounts(**counts,observed_count_lower_bound=len(rows),
                                         truncated=len(rows)>DELIVERY_LIMIT)
        return MemoryJournalHistory(user_id=uid,instance_id=iid,memory_id=mid,**event,
            outbox_state=("ABSENT" if not outbox else
                          "DISPATCHED" if outbox[0]["dispatched"] else
                          "RETIRED" if outbox[0]["retired"] else "PENDING"),
            outbox_disposition_ref=outbox[0]["retirement_disposition_ref"] if outbox else None,
            deliveries=deliveries)
    except ValidationError as exc:
        raise VersionConflict("journal history metadata inconsistent") from exc


def _retired_delivery_history(cur,history,delivery_id):
    if history.replay_state!="RETIRED":
        raise PermissionDenied("exact retired delivery unavailable")
    cur.execute("""SELECT delivery_id,status,retired_from_status,retired_at,
                          retirement_disposition_ref,attempt_count,claim_generation
                   FROM event_deliveries WHERE event_id=%s AND delivery_id=%s AND status='RETIRED'""",
                (history.event_id,delivery_id))
    row=cur.fetchone()
    if row is None:
        raise PermissionDenied("exact retired delivery unavailable")
    try:
        if row["retirement_disposition_ref"]==history.disposition_ref:
            raise ValueError("delivery disposition must be separate from event")
        return RetiredJournalDelivery(user_id=history.user_id,instance_id=history.instance_id,
            memory_id=history.memory_id,event_id=history.event_id,**row)
    except ValidationError as exc:
        raise VersionConflict("terminal delivery metadata inconsistent") from exc
    except ValueError as exc:
        raise VersionConflict("terminal delivery metadata inconsistent") from exc


def read_memory_journal_history(connection,authority,memory_id,event_id,*,delivery_id=None):
    require_idle(connection)
    _authority(authority)
    if (type(memory_id) is not UUID or type(event_id) is not UUID
            or (delivery_id is not None and type(delivery_id) is not UUID)):
        raise ValueError("exact opaque Memory and event identities required")
    try:
        with connection.transaction(),connection.cursor(row_factory=dict_row) as cur:
            cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            _timeouts(cur)
            uid,iid=authority.user_id,authority.instance_id
            _scope(cur,uid,iid)
            history=_journal_history(cur,uid,iid,memory_id,event_id)
            return history if delivery_id is None else _retired_delivery_history(cur,history,delivery_id)
    except (LockNotAvailable,DeadlockDetected,QueryCanceled) as exc:
        raise VersionConflict("journal history unavailable; reload") from exc
