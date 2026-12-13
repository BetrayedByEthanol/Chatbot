"""P0-04 fenced operation effects, cancellation, suspension and recovery."""

from datetime import timedelta
from uuid import UUID, uuid4

from psycopg import Connection
from psycopg.rows import dict_row
from pydantic import BaseModel, ConfigDict, Field

from .contracts import TrustedActor
from .lifecycle import TrustedPlatformActor
from .tool_contracts import PROCEDURE_AGENT_OPERATION
from .capability_policy import require_operation_capability,operation_capability_current
from .external_research_contracts import RESEARCH_OPERATIONS
from .procedure_agent_gate import require_procedure_agent_gate,require_agent_evidence_current
from .operation_contracts import (
    EffectClass, InvalidOperation, OperationLease, Policy, StaleOperation,
    Status, event_for, lock_operation, release_resources,
    require_claim, require_current_authority, require_idle,
)
from .runtime import IdempotencyConflict, PermissionDenied, _fingerprint


class CancelOperationCommand(BaseModel):
    model_config=ConfigDict(frozen=True,extra="forbid")
    operation_id: UUID
    expected_version: int = Field(ge=0)
    idempotency_key: str = Field(min_length=1,max_length=128)


def _background_readonly_retry_seconds(attempt_count: int) -> int:
    """Finite, deterministic P2 read-only retry delay (attempts 1/2: 2/4s).

    Only P0 chooses this delay. The final attempt (max_attempts=3 for the
    registered Procedure AGENT operation) transitions to FAILED, not RETRY.
    """
    return min(60, 2 ** min(attempt_count, 6))


def _update_state(cursor, row: dict, status: str, *, error: str | None = None,
                  result_ref: str | None = None, eligible_delay: int = 0) -> dict:
    cursor.execute(
        """
        UPDATE operations SET status=%s,worker_id=NULL,lease_until=NULL,
            claimed_at=NULL,version=version+1,updated_at=clock_timestamp(),
            eligible_at=clock_timestamp()+(%s*interval '1 second'),
            last_error=%s,result_ref=coalesce(%s,result_ref)
        WHERE operation_id=%s RETURNING *
        """,
        (status,eligible_delay,error,result_ref,row["operation_id"]),
    )
    return cursor.fetchone()


def _unknown(
    cursor, row: dict, reason: str, *, lease: OperationLease | None = None,
    audit: dict | None = None, source_id: str = "operation.scheduler",
    trust_level: str = "TRUSTED_PLATFORM",
) -> tuple[dict,UUID]:
    """Unknown external effects retain reservations until reconciled.

    Recovery owns its already-expired attempt and may quarantine it directly.
    A worker reporting failure must instead pass the still-valid lease fence.
    """
    if lease is None:
        worker_fence=""
        params=(reason,row["operation_id"])
    else:
        worker_fence="""
          AND status='RUNNING' AND effect_status='DISPATCHED'
          AND worker_id=%s AND claim_generation=%s
          AND selection_generation=%s
          AND lease_until > clock_timestamp()
          AND claimed_at+(timeout_seconds*interval '1 second') > clock_timestamp()
          AND (deadline IS NULL OR deadline > clock_timestamp())
        """
        params=(reason,row["operation_id"],lease.worker_id,
                lease.claim_generation,lease.selection_generation)
    cursor.execute(
        """
        UPDATE operations SET status='OUTCOME_UNKNOWN',
            effect_status='UNKNOWN',worker_id=NULL,lease_until=NULL,
            claimed_at=NULL,last_error=%s,version=version+1,
            updated_at=clock_timestamp()
        WHERE operation_id=%s
        """+worker_fence+"""
        RETURNING *
        """,
        params,
    )
    updated=cursor.fetchone()
    if updated is None:
        raise StaleOperation("external failure fence expired before commit")
    event_id=event_for(cursor,updated,"operation.outcome_unknown.v1",
                       {"reason":reason,**(audit or {})},source_id=source_id,trust_level=trust_level)
    return updated,event_id


def heartbeat_operation(
    connection: Connection, lease: OperationLease, *, extend_seconds: int = 30,
) -> OperationLease:
    """Lease refresh; no event on every heartbeat to avoid journal spam."""
    require_idle(connection)
    if not 1 <= extend_seconds <= 3600:
        raise ValueError("invalid heartbeat extension")
    with connection.transaction():
        with connection.cursor(row_factory=dict_row) as cursor:
            row=require_claim(cursor,lease)
            require_current_authority(cursor,row)
            # The selection/input-state locks above may block past the
            # original lease expiry without changing persona authority.
            # A second post-lock check and a guarded UPDATE prevent a
            # stale heartbeat from reviving the expired attempt.
            require_claim(cursor,lease)
            cursor.execute(
                """
                UPDATE operations SET
                    lease_until=LEAST(
                        clock_timestamp()+(%s*interval '1 second'),
                        claimed_at+(timeout_seconds*interval '1 second'),
                        COALESCE(deadline,'infinity'::timestamptz)
                    ),updated_at=clock_timestamp()
                WHERE operation_id=%s
                  AND status='RUNNING'
                  AND worker_id=%s AND claim_generation=%s
                  AND selection_generation=%s
                  AND lease_until > clock_timestamp()
                  AND claimed_at+(timeout_seconds*interval '1 second') > clock_timestamp()
                  AND (deadline IS NULL OR deadline > clock_timestamp())
                RETURNING lease_until
                """,
                (extend_seconds,row["operation_id"],lease.worker_id,
                 lease.claim_generation,lease.selection_generation),
            )
            updated=cursor.fetchone()
            if updated is None:
                raise StaleOperation("heartbeat lease expired before extension")
            return lease.model_copy(update={"lease_until":updated["lease_until"]})


def checkpoint_operation(
    connection: Connection, lease: OperationLease, *, checkpoint_ref: str,
) -> None:
    """Durable checkpoint; rejected after epoch change or persona switch."""
    require_idle(connection)
    if not checkpoint_ref or len(checkpoint_ref)>1000:
        raise ValueError("checkpoint_ref is required (up to 1000 characters)")
    with connection.transaction():
        with connection.cursor(row_factory=dict_row) as cursor:
            row=require_claim(cursor,lease)
            require_current_authority(cursor,row)
            if (row["operation_type"]==PROCEDURE_AGENT_OPERATION
                and row["priority_class"]=="P2"):
                # Registered P2 uses *only* the Procedure owner's immutable
                # safe-stop snapshot, created atomically in suspend ACK.
                # An arbitrary opaque ref would make an uncheckpointed crash
                # appear restorable and strand its user authorization.
                raise InvalidOperation("P2 checkpoints require cooperative safe-stop ACK")
            # The authority lock can block beyond the original lease,
            # without changing the selected persona or generation.
            # Recheck after the lock and fence the final database write.
            require_claim(cursor,lease)
            cursor.execute(
                """
                UPDATE operations SET checkpoint_ref=%s,version=version+1,
                    updated_at=clock_timestamp()
                WHERE operation_id=%s
                  AND status='RUNNING'
                  AND worker_id=%s AND claim_generation=%s
                  AND selection_generation=%s
                  AND lease_until > clock_timestamp()
                  AND claimed_at+(timeout_seconds*interval '1 second') > clock_timestamp()
                  AND (deadline IS NULL OR deadline > clock_timestamp())
                RETURNING *
                """,
                (checkpoint_ref,row["operation_id"],lease.worker_id,
                 lease.claim_generation,lease.selection_generation),
            )
            updated=cursor.fetchone()
            if updated is None:
                raise StaleOperation("checkpoint fence expired before commit")
            event_for(cursor,updated,"operation.checkpointed.v1")


def mark_external_dispatched(
    connection: Connection, lease: OperationLease,
) -> None:
    """Durably record external dispatch intent; caller revalidates immediately.

    Execution happens OUTSIDE this transaction. A crash after dispatch is an
    unknown outcome, not proof that the provider action failed.
    """
    require_idle(connection)
    with connection.transaction():
        with connection.cursor(row_factory=dict_row) as cursor:
            row=require_claim(cursor,lease)
            require_current_authority(cursor,row)
            require_operation_capability(cursor,row)
            if row["effect_class"] != EffectClass.EXTERNAL.value:
                raise InvalidOperation("only external-effect operations can be dispatched")
            if row["effect_status"] != "PREPARED":
                raise InvalidOperation("external effect already dispatched; reconcile instead")
            # The selection/input-state locks above may have blocked until
            # after expiry without changing the selected persona or mode.
            require_claim(cursor,lease)
            cursor.execute(
                """
                UPDATE operations SET effect_status='DISPATCHED',
                    version=version+1,updated_at=clock_timestamp()
                WHERE operation_id=%s
                  AND status='RUNNING'
                  AND effect_class='EXTERNAL' AND effect_status='PREPARED'
                  AND worker_id=%s AND claim_generation=%s
                  AND selection_generation=%s
                  AND lease_until > clock_timestamp()
                  AND claimed_at+(timeout_seconds*interval '1 second') > clock_timestamp()
                  AND (deadline IS NULL OR deadline > clock_timestamp())
                RETURNING *
                """,
                (row["operation_id"],lease.worker_id,
                 lease.claim_generation,lease.selection_generation),
            )
            updated=cursor.fetchone()
            if updated is None:
                raise StaleOperation("external dispatch fence expired before commit")
            event_for(cursor,updated,"operation.effect_dispatched.v1")


def complete_operation(
    connection: Connection, lease: OperationLease, *, result_ref: str,
) -> None:
    require_idle(connection)
    if not result_ref or len(result_ref)>1000:
        raise ValueError("result_ref is required (up to 1000 characters)")
    with connection.transaction():
        with connection.cursor(row_factory=dict_row) as cursor:
            row=require_claim(cursor,lease)
            require_current_authority(cursor,row)
            procedure_stage=None
            if row["operation_type"]==PROCEDURE_AGENT_OPERATION:
                # A claimed operation cannot accept a result after Task,
                # ProcedureRun or Step authority has been revoked.
                procedure_stage=require_procedure_agent_gate(cursor,row)
            external_stage=None
            if row["operation_type"] in RESEARCH_OPERATIONS:
                from .external_research_gate import require_external_stage,require_attempt_result
                external_stage=require_external_stage(cursor,row)
                require_attempt_result(cursor,row,result_ref)
            if (row["effect_class"]=="EXTERNAL"
                and row["effect_status"]!="DISPATCHED"):
                raise InvalidOperation("external effects require a prior dispatch record")
            release_resources(cursor,row)
            if procedure_stage is not None:
                require_agent_evidence_current(cursor,procedure_stage,serialize=True)
            if external_stage is not None:
                from .external_research_gate import require_external_evidence,require_attempt_result
                require_external_evidence(cursor,external_stage)
                require_attempt_result(cursor,row,result_ref)
            # Selection, goal and pool locks can outlive a lease or a
            # Task-domain deadline. Revalidate the lease, then fence the
            # Task deadline against PostgreSQL's live clock in the final
            # UPDATE itself (operations.deadline is intentionally NULL for
            # the registered procedure-agent operation).
            # Rejection rolls back resource release and every other write.
            require_operation_capability(cursor,row)
            require_claim(cursor,lease)
            cursor.execute(
                """
                UPDATE operations SET status='COMPLETED',
                    worker_id=NULL,lease_until=NULL,claimed_at=NULL,
                    effect_status='CONFIRMED',result_ref=%s,
                    version=version+1,updated_at=clock_timestamp()
                WHERE operation_id=%s
                  AND status='RUNNING'
                  AND worker_id=%s AND claim_generation=%s
                  AND selection_generation=%s
                  AND lease_until > clock_timestamp()
                  AND claimed_at+(timeout_seconds*interval '1 second') > clock_timestamp()
                  AND (deadline IS NULL OR deadline > clock_timestamp())
                  AND (
                      operation_type <> %s
                      OR EXISTS (
                          SELECT 1 FROM goal_tasks task
                          WHERE task.task_id=operations.task_id
                            AND task.user_id=operations.user_id
                            AND task.instance_id=operations.instance_id
                            AND (task.deadline IS NULL
                                 OR task.deadline > clock_timestamp())
                      )
                  )
                RETURNING *
                """,
                (result_ref,row["operation_id"],lease.worker_id,
                 lease.claim_generation,lease.selection_generation,
                 PROCEDURE_AGENT_OPERATION),
            )
            updated=cursor.fetchone()
            if updated is None:
                raise StaleOperation("completion fence expired before commit")
            event_for(cursor,updated,"operation.completed.v1",{
                "result_ref":result_ref,
            })


def fail_operation(
    connection: Connection, lease: OperationLease, *,
    reason: str, delay_seconds: int = 1,
) -> Status:
    require_idle(connection)
    if not 0 <= delay_seconds <= 3600:
        raise ValueError("retry delay must be 0..3600 seconds")
    with connection.transaction():
        with connection.cursor(row_factory=dict_row) as cursor:
            row=require_claim(cursor,lease)
            require_current_authority(cursor,row)
            if row["effect_status"]=="DISPATCHED":
                # The authority locks may have blocked beyond the original
                # lease or hard deadline. Worker-driven quarantine is fenced;
                # recovery retains separate authority over expired attempts.
                require_claim(cursor,lease)
                _unknown(cursor,row,reason[:1000],lease=lease)
                return Status.OUTCOME_UNKNOWN
            status=("FAILED" if row["attempt_count"]>=row["max_attempts"]
                    else "RETRY_WAIT")
            # GOAL/P2 read-only AGENT recovery is P0-owned; caller-provided
            # zero/short delays cannot cause unbounded hot-loop retries.
            if (status=="RETRY_WAIT"
                and row["operation_type"]==PROCEDURE_AGENT_OPERATION
                and row["origin"]=="GOAL" and row["priority_class"]=="P2"):
                delay_seconds=_background_readonly_retry_seconds(row["attempt_count"])
            release_resources(cursor,row)
            try:
                require_operation_capability(cursor,row)
            except PermissionDenied:
                status="BLOCKED"
            # Pool locks may have blocked past lease, timeout or deadline.
            # Rejecting the worker rolls back the resource release entirely;
            # recovery then decides whether the work is retryable or failed.
            require_claim(cursor,lease)
            cursor.execute(
                """
                UPDATE operations SET status=%s,worker_id=NULL,
                    lease_until=NULL,claimed_at=NULL,
                    version=version+1,updated_at=clock_timestamp(),
                    eligible_at=clock_timestamp()+(%s*interval '1 second'),
                    last_error=%s
                WHERE operation_id=%s
                  AND status='RUNNING'
                  AND worker_id=%s AND claim_generation=%s
                  AND selection_generation=%s
                  AND lease_until > clock_timestamp()
                  AND claimed_at+(timeout_seconds*interval '1 second') > clock_timestamp()
                  AND (deadline IS NULL OR deadline > clock_timestamp())
                RETURNING *
                """,
                (status,delay_seconds,reason[:1000],row["operation_id"],
                 lease.worker_id,lease.claim_generation,lease.selection_generation),
            )
            updated=cursor.fetchone()
            if updated is None:
                raise StaleOperation("failure fence expired before commit")
            event_for(cursor,updated,"operation.failed.v1" if status=="FAILED"
                      else "operation.blocked.v1" if status=="BLOCKED"
                      else "operation.retry_wait.v1",{"reason":reason[:1000]})
            return Status(status)


def cancel_operation(
    connection: Connection, actor: TrustedActor, command: CancelOperationCommand,
) -> Status:
    """User-scoped cancellation works even if persona is now INACTIVE."""
    require_idle(connection)
    if type(actor) is not TrustedActor:
        raise PermissionDenied("cancellation requires authenticated primary user")
    if actor.application_session_id is not None:
        raise PermissionDenied("application session has no operation cancellation grant")
    fingerprint=_fingerprint(command)
    receipt_id=uuid4()
    with connection.transaction():
        with connection.cursor(row_factory=dict_row) as cursor:
            cursor.execute(
                """
                SELECT 1 FROM operations WHERE operation_id=%s AND user_id=%s
                """,
                (command.operation_id,actor.user_id),
            )
            if cursor.fetchone() is None:
                raise PermissionDenied("operation not owned by authenticated user")
            cursor.execute(
                """
                SELECT instance_id FROM operations WHERE operation_id=%s
                """,(command.operation_id,),
            )
            instance_id=cursor.fetchone()["instance_id"]
            cursor.execute(
                """
                INSERT INTO command_receipts(
                    receipt_id,user_id,instance_id,command_type,
                    idempotency_key,request_fingerprint
                ) VALUES (%s,%s,%s,'operation.cancel.v1',%s,%s)
                ON CONFLICT(user_id,instance_id,command_type,idempotency_key)
                DO NOTHING RETURNING receipt_id
                """,
                (receipt_id,actor.user_id,instance_id,
                 command.idempotency_key,fingerprint),
            )
            if cursor.fetchone() is None:
                cursor.execute(
                    """
                    SELECT request_fingerprint,result_json FROM command_receipts
                    WHERE user_id=%s AND instance_id=%s
                      AND command_type='operation.cancel.v1' AND idempotency_key=%s
                    """,
                    (actor.user_id,instance_id,command.idempotency_key),
                )
                receipt=cursor.fetchone()
                if receipt is None or receipt["request_fingerprint"] != fingerprint:
                    raise IdempotencyConflict("cancellation key reused with new content")
                return Status(receipt["result_json"]["status"])
            updated_status,event_id,_=_cancel_operation_in_transaction(
                cursor,actor,instance_id,command.operation_id,command.expected_version)
            cursor.execute(
                """
                UPDATE command_receipts SET result_json=%s::jsonb,event_id=%s
                WHERE receipt_id=%s
                """,('{"status":"'+updated_status.value+'"}',event_id,receipt_id),
            )
            return updated_status



def _cancel_operation_in_transaction(cursor,actor,instance_id,operation_id,expected_version,*,audit=None):
    """P0 owner transition. No admission, dispatch or worker impersonation."""
    cursor.execute("""SELECT * FROM operations WHERE operation_id=%s
                      AND user_id=%s AND instance_id=%s FOR UPDATE""",
                   (operation_id,actor.user_id,instance_id))
    row=cursor.fetchone()
    if row is None:
        raise PermissionDenied("operation outside authenticated scope")
    source_id=actor.source_id if audit is not None else "operation.scheduler"
    trust_level="AUTHENTICATED_USER" if audit is not None else "TRUSTED_PLATFORM"
    if row["version"]!=expected_version:
        raise StaleOperation("operation version changed")
    if row["status"] in ("COMPLETED","FAILED","CANCELLED","OUTCOME_UNKNOWN"):
        raise InvalidOperation("terminal operation cannot be cancelled")
    if row["effect_status"]=="DISPATCHED":
        updated,event_id=_unknown(cursor,row,"cancel requested after external dispatch",
                                  audit=audit,source_id=source_id,trust_level=trust_level)
        updated_status=Status.OUTCOME_UNKNOWN
    elif row["status"] in ("RUNNING","CANCEL_REQUESTED","SUSPEND_REQUESTED"):
        cursor.execute(
            """
            UPDATE operations SET status='CANCEL_REQUESTED',
                version=version+1,updated_at=clock_timestamp()
            WHERE operation_id=%s RETURNING *
            """,(row["operation_id"],),
        )
        updated=cursor.fetchone()
        event_id=event_for(cursor,updated,"operation.cancel_requested.v1",audit,
                           source_id=source_id,trust_level=trust_level)
        updated_status=Status.CANCEL_REQUESTED
    else:
        release_resources(cursor,row)
        updated=_update_state(cursor,row,"CANCELLED")
        event_id=event_for(cursor,updated,"operation.cancelled.v1",audit,
                           source_id=source_id,trust_level=trust_level)
        updated_status=Status.CANCELLED
    return updated_status,event_id,updated["version"]


def request_background_suspension(
    connection: Connection, actor: TrustedPlatformActor, operation_id: UUID,
) -> bool:
    """P0 cooperative preemption signal after an authority/epoch revocation.

    The lifecycle transaction never locks an operation row. A P0 poller or
    the executing worker observes the durable selection change afterwards.
    This signal does not release resources or assert that the tool stopped.
    """
    require_idle(connection)
    if (type(actor) is not TrustedPlatformActor
        or actor.source_id != "background.preemption"):
        raise PermissionDenied("Background preemption requires trusted P0 source")
    with connection.transaction():
        with connection.cursor(row_factory=dict_row) as cur:
            row=lock_operation(cur,operation_id)
            if row["user_id"]!=actor.user_id:
                raise PermissionDenied("cross-user suspension request")
            if (row["priority_class"]!="P2"
                or row["execution_policy"]!="BACKGROUND_RESUMABLE"):
                raise InvalidOperation("only autonomous Background P2 may be preempted")
            if row["status"]!="RUNNING" or row["effect_status"]!="PREPARED":
                return False
            cur.execute(
                """SELECT instance_id,generation,mode,background_epoch
                   FROM persona_selection WHERE user_id=%s FOR SHARE""",
                (actor.user_id,),
            )
            selected=cur.fetchone()
            if (selected is not None
                and selected["instance_id"]==row["instance_id"]
                and selected["generation"]==row["selection_generation"]
                and selected["mode"]=="BACKGROUND"
                and selected["background_epoch"]==row["background_epoch"]):
                return False
            cur.execute(
                """UPDATE operations
                   SET status='SUSPEND_REQUESTED',version=version+1,
                       updated_at=clock_timestamp()
                   WHERE operation_id=%s AND status='RUNNING'
                     AND effect_status='PREPARED'
                   RETURNING *""",
                (operation_id,),
            )
            updated=cur.fetchone()
            if updated is None:
                return False
            event_for(cur,updated,"operation.suspend_requested.v1",
                      {"reason":"selected Background authority revoked"})
            return True


def acknowledge_suspend(connection: Connection, lease: OperationLease) -> None:
    """Worker confirms a safe stop; never treats request as completed work.

    It is legitimate for the prior Background epoch to be revoked. The exact
    unexpired worker claim still fences acknowledgment; stale workers cannot
    release a successor's reservations or write a checkpoint.
    """
    require_idle(connection)
    with connection.transaction():
        with connection.cursor(row_factory=dict_row) as cur:
            row=require_claim(cur,lease,statuses=("SUSPEND_REQUESTED",))
            if (row["execution_policy"]!="BACKGROUND_RESUMABLE"
                or row["priority_class"]!="P2"
                or row["effect_status"]!="PREPARED"):
                raise InvalidOperation("attempt cannot safely acknowledge suspension")
            # This records a typed, immutable restart-required checkpoint for
            # the single registered P2 read-only AGENT step. It is evidence of
            # a safe STOP, not permission to dispatch work in a later epoch.
            # A changed owner input may produce no checkpoint, but must not
            # prevent releasing a stopped worker's resources.
            checkpoint_ref=None
            if row["operation_type"]==PROCEDURE_AGENT_OPERATION:
                from .procedure_agent_checkpoint import write_safe_stop_checkpoint
                checkpoint_ref=write_safe_stop_checkpoint(cur,row)
            release_resources(cur,row)
            # Pool locks can outlive the original lease. Recheck and fence
            # the final write so resource release and checkpoint roll back if
            # the attempt expired or a competing cancellation won the race.
            require_claim(cur,lease,statuses=("SUSPEND_REQUESTED",))
            cur.execute(
                """UPDATE operations
                   SET status='SUSPENDED',worker_id=NULL,lease_until=NULL,
                       claimed_at=NULL,version=version+1,
                       checkpoint_ref=COALESCE(%s,checkpoint_ref),
                       updated_at=clock_timestamp()
                   WHERE operation_id=%s AND status='SUSPEND_REQUESTED'
                     AND worker_id=%s AND claim_generation=%s
                     AND selection_generation=%s
                     AND background_epoch=%s
                     AND lease_until>clock_timestamp()
                     AND claimed_at+(timeout_seconds*interval '1 second')
                           >clock_timestamp()
                     AND (deadline IS NULL OR deadline>clock_timestamp())
                   RETURNING *""",
                (checkpoint_ref,lease.operation_id,lease.worker_id,
                 lease.claim_generation,lease.selection_generation,
                 lease.background_epoch),
            )
            updated=cur.fetchone()
            if updated is None:
                raise StaleOperation("suspension acknowledgement lease expired")
            if checkpoint_ref is not None:
                event_for(cur,updated,"operation.checkpointed.v1",{
                    "checkpoint_ref":checkpoint_ref,
                    "kind":"READ_ONLY_RESTART_REQUIRED",
                })
            event_for(cur,updated,"operation.suspended.v1",
                      {"reason":"cooperative stop at safe execution boundary"})

def acknowledge_cancel(connection: Connection, lease: OperationLease) -> None:
    """Stale result cannot commit, but a currently claimed cancelled task may clean up."""
    require_idle(connection)
    with connection.transaction():
        with connection.cursor(row_factory=dict_row) as cursor:
            row=require_claim(cursor,lease,statuses=("CANCEL_REQUESTED",))
            release_resources(cursor,row)
            updated=_update_state(cursor,row,"CANCELLED")
            event_for(cursor,updated,"operation.cancelled.v1")


def resume_suspended(
    connection: Connection, actor: TrustedActor, *, operation_id: UUID,
) -> None:
    """Explicit re-admission, without inheriting stale prior checkpoint authority."""
    require_idle(connection)
    if type(actor) is not TrustedActor or actor.application_session_id is not None:
        raise PermissionDenied("resume requires authenticated primary user")
    with connection.transaction():
        with connection.cursor(row_factory=dict_row) as cursor:
            _resume_suspended_in_transaction(cursor,actor,operation_id)


def _resume_suspended_in_transaction(cursor,actor,operation_id,*,instance_id=None,
                                     expected_version=None,audit=None):
    if instance_id is None:
        row=lock_operation(cursor,operation_id)
    else:
        cursor.execute("""SELECT * FROM operations WHERE operation_id=%s AND user_id=%s
                          AND instance_id=%s FOR UPDATE""",(operation_id,actor.user_id,instance_id))
        row=cursor.fetchone()
    if row is None or row["user_id"]!=actor.user_id:
        raise PermissionDenied("operation outside authenticated user scope")
    if expected_version is not None and row["version"]!=expected_version:
        raise StaleOperation("operation version changed")
    if audit is not None:
        from .capability_policy import OPERATION_CAPABILITIES
        from .summary_contracts import SUMMARY_OPERATION
        from .cognitive_contracts import COGNITIVE_OPERATION
        from .goal_autonomy_contracts import GOAL_EVALUATION_OPERATION
        if (row["origin"]!="USER" or row["execution_policy"]!="FOREGROUND_ASYNC"
                or row["effect_class"] not in ("NONE","READ_ONLY") or row["task_id"] is not None
                or row["operation_type"] in (*OPERATION_CAPABILITIES,SUMMARY_OPERATION,COGNITIVE_OPERATION,GOAL_EVALUATION_OPERATION)
                or row["checkpoint_ref"] is not None or row["result_ref"] is not None):
            raise InvalidOperation("owner-specific re-admission required")
        cursor.execute("SELECT 1 FROM operation_capabilities WHERE operation_id=%s LIMIT 1",(operation_id,))
        if cursor.fetchone() is not None:
            raise InvalidOperation("capability-bearing work requires owner-specific re-admission")
        cursor.execute("SELECT clock_timestamp() AS now")
        if row["deadline"] is not None and row["deadline"]<=cursor.fetchone()["now"]:
            raise InvalidOperation("operation deadline passed")
    if row["status"]!="SUSPENDED" or row["effect_status"]!="PREPARED":
        raise InvalidOperation("only safely suspended, undispatched work can resume")
    # A suspended claim has already consumed an attempt. Switching
    # personas cannot reset or extend its configured attempt budget.
    if row["attempt_count"]>=row["max_attempts"]:
        raise InvalidOperation("operation attempt budget exhausted; cannot resume")
    if row["input_versions"]:
        raise InvalidOperation("owner must revalidate input versions before resume")
    require_operation_capability(cursor,row)
    cursor.execute(
        """
        SELECT instance_id,generation FROM persona_selection
        WHERE user_id=%s FOR SHARE
        """,(actor.user_id,),
    )
    selected=cursor.fetchone()
    if selected is None or selected["instance_id"] != row["instance_id"]:
        raise StaleOperation("persona must be selected for re-admission")
    cursor.execute(
        """
        UPDATE operations SET status='QUEUED',
            selection_generation=%s,background_epoch=NULL,
            eligible_at=clock_timestamp(),version=version+1,
            updated_at=clock_timestamp()
        WHERE operation_id=%s AND status='SUSPENDED'
          AND effect_status='PREPARED'
          AND attempt_count < max_attempts
        RETURNING *
        """,(selected["generation"],operation_id),
    )
    updated=cursor.fetchone()
    if updated is None:
        raise InvalidOperation("operation attempt budget exhausted or no longer suspended")
    event=event_for(cursor,updated,"operation.resumed.v1",
              {"selection_generation":selected["generation"],**(audit or {})},
              source_id=actor.source_id if audit is not None else "operation.scheduler",
              trust_level="AUTHENTICATED_USER" if audit is not None else "TRUSTED_PLATFORM")
    return "QUEUED",event,updated["version"]



def reconcile_unknown(
    connection: Connection, actor: TrustedPlatformActor,
    *, operation_id: UUID, confirmed: bool, evidence_ref: str,
) -> Status:
    """Operator-confirmed provider reconciliation; not automatic lease recovery."""
    require_idle(connection)
    if type(actor) is not TrustedPlatformActor:
        raise PermissionDenied("reconciliation requires trusted platform authority")
    if not evidence_ref or len(evidence_ref)>1000:
        raise ValueError("provider reconciliation evidence is required")
    with connection.transaction():
        with connection.cursor(row_factory=dict_row) as cursor:
            status,_,_=_reconcile_unknown_in_transaction(cursor,actor,operation_id,
                confirmed=confirmed,evidence_ref=evidence_ref)
            return status


def _reconcile_unknown_in_transaction(cursor,actor,operation_id,*,confirmed,evidence_ref,
                                      instance_id=None,expected_version=None,audit=None):
    """Existing P0 reconciliation owner; no worker claim or new dispatch."""
    if type(actor) is not TrustedPlatformActor:
        raise PermissionDenied("reconciliation requires trusted platform authority")
    if type(confirmed) is not bool or not evidence_ref or len(evidence_ref)>1000:
        raise ValueError("provider reconciliation evidence is required")
    row=lock_operation(cursor,operation_id)
    if row["user_id"]!=actor.user_id or (instance_id is not None and row["instance_id"]!=instance_id):
        raise PermissionDenied("reconciliation outside trusted scope")
    if expected_version is not None and row["version"]!=expected_version:
        raise StaleOperation("operation version changed")
    if row["status"]!="OUTCOME_UNKNOWN":
        raise InvalidOperation("operation does not have unknown outcome")
    release_resources(cursor,row)
    status="COMPLETED" if confirmed else "FAILED"
    cursor.execute(
        """
        UPDATE operations SET status=%s,effect_status=%s,
            result_ref=%s,version=version+1,updated_at=clock_timestamp()
        WHERE operation_id=%s RETURNING *
        """,
        (
            status,"CONFIRMED" if confirmed else "FAILED",
            evidence_ref,operation_id,
        ),
    )
    updated=cursor.fetchone()
    event=event_for(cursor,updated,"operation.reconciled.v1",{
        "status":status,"evidence_ref":evidence_ref,**(audit or {}),
    },source_id=actor.source_id if audit is not None else "operation.scheduler")
    return Status(status),event,updated["version"]

def reap_invalid_background_queue(connection: Connection, *, limit: int=32) -> int:
    """P0 owner retires permanently ineligible, unclaimed P4 operations.

    A stale Task deadline/version, ProcedureRun/Step grant, revoked selected
    epoch or invalidated stage cannot ever be executed on its pinned approval.
    A generic P0 reaper may already have SUSPENDED never-claimed queued P2.
    P4-05d also retires a *stopped* claimed SUSPENDED/PREPARED P2 attempt
    when it has no validated safe-stop checkpoint. Such a crash/lease expiry
    cannot be resumed under P4-05c and must not monopolize the Procedure
    authorization indefinitely. Checkpointed SUSPENDED work is preserved.
    RUNNING claims are always left to P0 lease recovery. This never silently
    mutates Task or Procedure owner state.
    """
    require_idle(connection)
    if not 1<=limit<=128:
        raise ValueError("invalid Background P2 reaper limit")
    with connection.transaction():
        with connection.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """SELECT o.* FROM operations o
                   LEFT JOIN procedure_agent_operation_authorizations a
                     ON a.operation_id=o.operation_id
                   LEFT JOIN goal_tasks task ON task.task_id=o.task_id
                   LEFT JOIN procedure_runs run ON run.run_id=a.run_id
                   LEFT JOIN procedure_run_steps step ON step.run_id=a.run_id
                     AND step.step_id=a.step_id
                   LEFT JOIN persona_selection sel ON sel.user_id=o.user_id
                   LEFT JOIN procedure_agent_checkpoints ck
                     ON ck.checkpoint_ref=o.checkpoint_ref
                    AND ck.operation_id=o.operation_id
                    AND ck.claim_generation=o.claim_generation
                    AND ck.user_id=o.user_id AND ck.instance_id=o.instance_id
                   WHERE o.operation_type=%s AND o.origin='GOAL'
                     AND o.priority_class='P2'
                     AND o.execution_policy='BACKGROUND_RESUMABLE'
                     AND (o.status IN ('QUEUED','RETRY_WAIT')
                       OR (o.status='SUSPENDED'
                           AND o.effect_status='PREPARED'
                           AND ck.checkpoint_ref IS NULL))
                     AND (a.operation_id IS NULL OR a.state<>'AUTHORIZED'
                       OR a.approved_background_epoch IS DISTINCT FROM o.background_epoch
                       OR a.selection_generation<>o.selection_generation
                       OR sel.mode IS DISTINCT FROM 'BACKGROUND'
                       OR sel.instance_id IS DISTINCT FROM o.instance_id
                       OR sel.generation IS DISTINCT FROM o.selection_generation
                       OR sel.background_epoch IS DISTINCT FROM o.background_epoch
                       OR task.task_id IS NULL OR task.status<>'PLANNED'
                       OR task.suspended OR task.version<>a.task_version
                       OR (task.deadline IS NOT NULL
                           AND task.deadline<=clock_timestamp())
                       OR run.run_id IS NULL OR run.status<>'ACTIVE'
                       OR run.version<>a.run_version
                       OR step.run_id IS NULL
                       OR step.version<>a.step_version
                       OR step.status NOT IN ('NOT_STARTED','FAILED','BLOCKED')
                       OR step.executor<>'AGENT' OR step.capability<>a.capability
                       OR o.input_versions->>'task'<>a.task_version::text
                       OR o.input_versions->>'procedure_run'<>a.run_version::text
                       OR o.input_versions->>'procedure_step'<>a.step_version::text
                       OR (o.status='SUSPENDED' AND ck.checkpoint_ref IS NULL))
                   ORDER BY o.created_at,o.operation_id LIMIT %s
                   FOR UPDATE OF o SKIP LOCKED""",
                (PROCEDURE_AGENT_OPERATION,limit),
            )
            operations=cur.fetchall()
            for row in operations:
                # Never release a claimed worker's resources in a QUEUED
                # recovery path: the row lock and guarded status are required.
                cur.execute(
                    """UPDATE operations
                       SET status='BLOCKED',worker_id=NULL,lease_until=NULL,
                           claimed_at=NULL,
                           version=version+1,updated_at=clock_timestamp(),
                           last_error='P4: approval revoked or no restorable checkpoint'
                       WHERE operation_id=%s
                         AND (status IN ('QUEUED','RETRY_WAIT')
                           OR (status='SUSPENDED' AND effect_status='PREPARED'
                               AND NOT EXISTS (
                                  SELECT 1 FROM procedure_agent_checkpoints ck
                                  WHERE ck.checkpoint_ref=operations.checkpoint_ref
                                    AND ck.operation_id=operations.operation_id
                                    AND ck.claim_generation=operations.claim_generation
                                    AND ck.user_id=operations.user_id
                                    AND ck.instance_id=operations.instance_id)))
                       RETURNING *""",
                    (row["operation_id"],),
                )
                updated=cur.fetchone()
                if updated is None:
                    continue
                event_for(cur,updated,"operation.blocked.v1",{
                    "reason":"expired or revoked P4-04 Goal/Task/Procedure authorization",
                })
            return len(operations)


def reap_stale_operations(connection: Connection, *, limit: int=100) -> int:
    """Recover expired/cancelled/invalidated attempts without assuming side effects failed."""
    require_idle(connection)
    if not 1 <= limit <= 1000:
        raise ValueError("limit must be 1..1000")
    processed=0
    # Candidate discovery runs in autocommit: do not retain row/pool locks.
    with connection.cursor(row_factory=dict_row) as cursor:
        cursor.execute(
            """
            SELECT o.operation_id FROM operations o
            LEFT JOIN persona_selection s ON s.user_id=o.user_id
            LEFT JOIN persona_instances i ON i.user_id=o.user_id AND i.id=o.instance_id
            WHERE o.status IN ('RUNNING','CANCEL_REQUESTED','SUSPEND_REQUESTED')
              AND (
                o.lease_until <= clock_timestamp()
                OR s.instance_id IS DISTINCT FROM o.instance_id
                OR s.generation IS DISTINCT FROM o.selection_generation
                OR (o.claimed_at+(o.timeout_seconds*interval '1 second')
                    <= clock_timestamp())
                OR (o.deadline IS NOT NULL AND o.deadline <= clock_timestamp())
                OR (o.input_versions ? 'persona_instance' AND
                    (o.input_versions->>'persona_instance')::bigint
                       IS DISTINCT FROM i.version)
                OR (o.execution_policy <> 'FOREGROUND_ASYNC'
                    AND (s.mode IS DISTINCT FROM 'BACKGROUND'
                         OR s.background_epoch IS DISTINCT FROM o.background_epoch))
              )
            ORDER BY o.lease_until,o.operation_id LIMIT %s
            """,(limit,),
        )
        candidates=[r["operation_id"] for r in cursor.fetchall()]
    for op_id in candidates:
        # One short transaction per operation. Its resource release, state,
        # event and outbox commit before inspecting the next operation.
        with connection.transaction():
            with connection.cursor(row_factory=dict_row) as cursor:
                cursor.execute(
                    """
                    SELECT * FROM operations
                    WHERE operation_id=%s AND status IN (
                       'RUNNING','CANCEL_REQUESTED','SUSPEND_REQUESTED')
                    FOR UPDATE SKIP LOCKED
                    """,(op_id,),
                )
                row=cursor.fetchone()
                if row is None:
                    continue
                cursor.execute(
                    """
                    SELECT instance_id,generation,mode,background_epoch
                    FROM persona_selection WHERE user_id=%s FOR SHARE
                    """,(row["user_id"],),
                )
                selected=cursor.fetchone()
                cursor.execute("SELECT clock_timestamp() AS server_now")
                now=cursor.fetchone()["server_now"]
                revoked=(
                    selected is None or selected["instance_id"]!=row["instance_id"]
                    or selected["generation"]!=row["selection_generation"]
                )
                epoch_invalid=(
                    row["execution_policy"]!="FOREGROUND_ASYNC"
                    and (selected is None or selected["mode"]!="BACKGROUND"
                         or selected["background_epoch"]!=row["background_epoch"])
                )
                expired=(
                    row["lease_until"]<=now
                    or row["claimed_at"] is not None
                    and row["claimed_at"]+timedelta(
                        seconds=row["timeout_seconds"])<=now
                )
                # A retired role prevents future dispatch/commit immediately,
                # but is not evidence that a live provider call has stopped.
                # Only after expiry may this recovery path retire that claim.
                if (expired and not epoch_invalid and row["execution_policy"]!="FOREGROUND_ASYNC"):
                    from .persona_role import epoch_role_current
                    epoch_invalid=not epoch_role_current(cursor,row["user_id"],row["instance_id"],row["background_epoch"])
                deadline_passed=row["deadline"] is not None and row["deadline"]<=now
                input_invalid=False
                # Registered P2 deliberately has operations.deadline=NULL.
                # On an *expired* attempt only, consult the authoritative
                # Task deadline before requeueing. An in-flight, live worker
                # must never lose its resources solely because Task time
                # elapsed while a synchronous read-only tool was executing.
                if (expired and row["operation_type"]==PROCEDURE_AGENT_OPERATION
                    and row["origin"]=="GOAL" and row["priority_class"]=="P2"):
                    cursor.execute(
                        """SELECT deadline FROM goal_tasks
                           WHERE task_id=%s AND user_id=%s AND instance_id=%s
                           FOR SHARE""",
                        (row["task_id"],row["user_id"],row["instance_id"]),
                    )
                    task=cursor.fetchone()
                    if task is None:
                        # Missing owner state is not a valid retry target.
                        input_invalid=True
                    elif task["deadline"] is not None and task["deadline"]<=now:
                        deadline_passed=True
                if "persona_instance" in row["input_versions"]:
                    cursor.execute(
                        """
                        SELECT version FROM persona_instances
                        WHERE user_id=%s AND id=%s FOR SHARE
                        """,(row["user_id"],row["instance_id"]),
                    )
                    input_version=cursor.fetchone()
                    input_invalid=(
                        input_version is None or
                        input_version["version"]!=row["input_versions"]["persona_instance"]
                    )
                if (not revoked and not epoch_invalid and not expired
                    and not deadline_passed and not input_invalid
                    and row["status"]=="RUNNING"):
                    continue
                # A live P2 worker should receive an explicit cooperative
                # suspension signal. Do not prematurely report SUSPENDED
                # while its read-only executor is still running.
                cooperative=(
                    row["priority_class"]=="P2"
                    and row["execution_policy"]=="BACKGROUND_RESUMABLE"
                    and row["effect_status"]=="PREPARED"
                    and not expired and not deadline_passed and not input_invalid
                )
                if cooperative and row["status"] in ("SUSPEND_REQUESTED","CANCEL_REQUESTED"):
                    # A live lease still represents executing work. User
                    # cancellation wins, but must also be acknowledged at a
                    # safe boundary (or recovered after lease expiry).
                    continue
                if (cooperative and row["status"]=="RUNNING"
                    and (revoked or epoch_invalid)):
                    cursor.execute(
                        """UPDATE operations SET status='SUSPEND_REQUESTED',
                               version=version+1,updated_at=clock_timestamp()
                           WHERE operation_id=%s AND status='RUNNING'
                             AND effect_status='PREPARED' RETURNING *""",
                        (op_id,),
                    )
                    requested=cursor.fetchone()
                    if requested is not None:
                        event_for(cursor,requested,"operation.suspend_requested.v1",
                                  {"reason":"background epoch invalidated during recovery"})
                        processed+=1
                    continue
                if row["effect_status"]=="DISPATCHED":
                    _unknown(cursor,row,"worker interrupted after external dispatch")
                else:
                    capability_invalid=not operation_capability_current(cursor,row)
                    if row["status"]=="CANCEL_REQUESTED":
                        status="CANCELLED"
                    elif row["status"]=="SUSPEND_REQUESTED":
                        status="SUSPENDED"
                    elif (revoked or epoch_invalid):
                        status=("CANCELLED" if row["execution_policy"]=="BACKGROUND_EPHEMERAL"
                                else "SUSPENDED")
                    elif deadline_passed or row["attempt_count"]>=row["max_attempts"]:
                        status="FAILED"
                    elif input_invalid or capability_invalid:
                        status="BLOCKED"
                    else:
                        status="RETRY_WAIT"
                    release_resources(cursor,row)
                    updated=_update_state(
                        cursor,row,status,
                        error="worker lease, selection or background epoch invalidated",
                        eligible_delay=(
                            _background_readonly_retry_seconds(row["attempt_count"])
                            if row["operation_type"]==PROCEDURE_AGENT_OPERATION
                               and row["origin"]=="GOAL"
                               and row["priority_class"]=="P2"
                            else min(3600,2**min(row["attempt_count"],10))
                        ) if status=="RETRY_WAIT" else 0,
                    )
                    event_for(cursor,updated,"operation.recovered.v1",{"status":status})
                processed+=1

    # Pending work is discovered separately after processing active claims.
    if processed < limit:
        with connection.cursor(row_factory=dict_row) as cursor:
            cursor.execute(
                """
                SELECT o.operation_id FROM operations o
                LEFT JOIN persona_selection s ON s.user_id=o.user_id
                LEFT JOIN persona_instances i ON i.user_id=o.user_id AND i.id=o.instance_id
                WHERE o.status IN ('QUEUED','RETRY_WAIT')
                  AND (
                    o.attempt_count >= o.max_attempts
                    OR EXISTS (SELECT 1 FROM operational_capability_policy cp
                               WHERE cp.user_id=o.user_id AND cp.instance_id=o.instance_id
                                 AND cp.capability=o.operation_type
                                 AND (NOT cp.enabled OR cp.revision<>o.capability_policy_revision))
                    OR (o.operation_type='procedure.agent.text.statistics.v1'
                        AND EXISTS (SELECT 1 FROM operational_capability_policy cp
                                    WHERE cp.user_id=o.user_id AND cp.instance_id=o.instance_id
                                      AND cp.capability='text.statistics.v1'
                                      AND (NOT cp.enabled OR cp.revision<>o.underlying_capability_revision)))
                    OR (o.deadline IS NOT NULL AND o.deadline <= clock_timestamp())
                    OR s.instance_id IS DISTINCT FROM o.instance_id
                    OR s.generation IS DISTINCT FROM o.selection_generation
                    OR (o.input_versions ? 'persona_instance' AND
                        (o.input_versions->>'persona_instance')::bigint
                           IS DISTINCT FROM i.version)
                    OR (o.execution_policy = 'BACKGROUND_EPHEMERAL'
                        AND (o.background_epoch IS NULL OR NOT (
                            (s.mode = 'BACKGROUND'
                             AND s.background_epoch = o.background_epoch)
                            OR (s.mode = 'FOREGROUND'
                                AND s.background_epoch + 1 = o.background_epoch)
                        )))
                    OR (o.execution_policy = 'BACKGROUND_RESUMABLE'
                        AND o.background_epoch IS NOT NULL
                        AND (s.mode IS DISTINCT FROM 'BACKGROUND'
                             OR s.background_epoch IS DISTINCT FROM o.background_epoch))
                    OR (o.execution_policy<>'FOREGROUND_ASYNC' AND s.mode='BACKGROUND'
                        AND s.background_epoch=o.background_epoch AND EXISTS (
                            SELECT 1 FROM persona_definitions p WHERE p.id=i.persona_id
                              AND p.role_revision<>COALESCE((SELECT e.role_revision FROM background_preparation_epochs e
                                  WHERE e.user_id=o.user_id AND e.instance_id=o.instance_id
                                    AND e.background_epoch=o.background_epoch),0)))
                  )
                ORDER BY o.created_at,o.operation_id LIMIT %s
                """,(limit-processed,),
            )
            pending=[r["operation_id"] for r in cursor.fetchall()]
        for op_id in pending:
            with connection.transaction():
                with connection.cursor(row_factory=dict_row) as cursor:
                    cursor.execute(
                        """
                        SELECT * FROM operations
                        WHERE operation_id=%s AND status IN ('QUEUED','RETRY_WAIT')
                        FOR UPDATE SKIP LOCKED
                        """,(op_id,),
                    )
                    row=cursor.fetchone()
                    if row is None:
                        continue
                    cursor.execute(
                        """
                        SELECT instance_id,generation,mode,background_epoch
                        FROM persona_selection WHERE user_id=%s FOR SHARE
                        """,(row["user_id"],),
                    )
                    selected=cursor.fetchone()
                    cursor.execute("SELECT clock_timestamp() AS server_now")
                    now=cursor.fetchone()["server_now"]
                    revoked=(
                        selected is None or selected["instance_id"]!=row["instance_id"]
                        or selected["generation"]!=row["selection_generation"]
                    )
                    if row["execution_policy"]=="BACKGROUND_EPHEMERAL":
                        epoch_invalid=(
                            row["background_epoch"] is None
                            or selected is None or not (
                                (selected["mode"]=="BACKGROUND"
                                 and selected["background_epoch"]==row["background_epoch"])
                                or (selected["mode"]=="FOREGROUND"
                                    and selected["background_epoch"]+1
                                        ==row["background_epoch"])
                            )
                        )
                    else:
                        epoch_invalid=(
                            row["execution_policy"]=="BACKGROUND_RESUMABLE"
                            and row["background_epoch"] is not None
                            and (selected is None or selected["mode"]!="BACKGROUND"
                                 or selected["background_epoch"]!=row["background_epoch"])
                        )
                    if (not epoch_invalid and row["execution_policy"]!="FOREGROUND_ASYNC"
                            and selected is not None and selected["mode"]=="BACKGROUND"
                            and selected["background_epoch"]==row["background_epoch"]):
                        from .persona_role import epoch_role_current
                        epoch_invalid=not epoch_role_current(cursor,row["user_id"],row["instance_id"],row["background_epoch"])
                    deadline_passed=row["deadline"] is not None and row["deadline"]<=now
                    exhausted=row["attempt_count"]>=row["max_attempts"]
                    input_invalid=False
                    if "persona_instance" in row["input_versions"]:
                        cursor.execute(
                            """
                            SELECT version FROM persona_instances
                            WHERE user_id=%s AND id=%s FOR SHARE
                            """,(row["user_id"],row["instance_id"]),
                        )
                        input_version=cursor.fetchone()
                        input_invalid=(
                            input_version is None or
                            input_version["version"]!=row["input_versions"]["persona_instance"]
                        )
                    capability_invalid=not operation_capability_current(cursor,row)
                    if not (revoked or epoch_invalid or deadline_passed
                            or input_invalid or exhausted or capability_invalid):
                        continue
                    status=(
                        "FAILED" if deadline_passed or exhausted else
                        "BLOCKED" if input_invalid or capability_invalid else
                        "CANCELLED" if row["execution_policy"]=="BACKGROUND_EPHEMERAL"
                        else "SUSPENDED"
                    )
                    release_resources(cursor,row)
                    updated=_update_state(
                        cursor,row,status,error="queued work ineligible after authority, epoch or deadline change",
                    )
                    event_for(cursor,updated,"operation.recovered.v1",{"status":status})
                    processed+=1
    return processed

def _invalidate_withdrawn_operation(cur,actor,instance_id,operation_id,memory_id,expected_version,*,apply=False):
    """P0 safety cancellation for one known, non-dispatched dependent operation.

    Trusted local remediation coordinator must check current reviewed scope
    and confirmation first. This cannot cancel a Task, dispatch a tool,
    resume an operation, or infer that an already running tool has stopped.
    """
    from .runtime import VersionConflict
    from .summary_contracts import SUMMARY_OPERATION
    from .cognitive_contracts import COGNITIVE_OPERATION
    from .tool_contracts import SLOW_TOOL
    from .memory_read_policy import capture_historical_read_fence,require_historical_read_fence
    if type(actor) is not TrustedPlatformActor or actor.source_id!="retention.owner-remediation":
        raise PermissionDenied("trusted P0 retention remediation required")
    uid=actor.user_id
    cur.execute("""SELECT operation_type,version,status,effect_class,effect_status
        FROM operations WHERE user_id=%s AND instance_id=%s AND operation_id=%s"""
        +(" FOR UPDATE NOWAIT" if apply else ""),(uid,instance_id,operation_id))
    row=cur.fetchone()
    if row is None:
        raise PermissionDenied("operation outside remediation scope")
    if (row["version"]!=expected_version or row["effect_class"] not in ("NONE","READ_ONLY")
            or row["effect_status"]!="PREPARED" or row["status"] not in
                ("QUEUED","RETRY_WAIT","SUSPENDED","RUNNING","SUSPEND_REQUESTED")):
        raise VersionConflict("operation is not eligible for safe withdrawn-source cancellation")
    # Independent target-specific proof, not inventory membership alone.
    # Summary/Cognition jobs are cancellable only before committing their
    # output. A later fresh job can rebuild from eligible inputs.
    joins={
        SUMMARY_OPERATION:("conversation_summary_jobs","j.summary_id IS NULL",
            "j.conversation_id=w.conversation_id AND t.sequence BETWEEN j.start_sequence AND j.end_sequence"),
        COGNITIVE_OPERATION:("cognitive_jobs","j.committed_at IS NULL",
            "j.conversation_id=w.conversation_id AND t.sequence BETWEEN j.start_sequence AND j.end_sequence"),
        SLOW_TOOL:("conversation_tool_calls","true","j.turn_id=w.source_turn_id"),
        PROCEDURE_AGENT_OPERATION:("procedure_agent_operation_authorizations","j.state='AUTHORIZED'",
            "(j.source_turn_id=w.source_turn_id OR j.approval_turn_id=w.source_turn_id)"),
    }
    spec=joins.get(row["operation_type"])
    if spec is None:
        raise VersionConflict("operation type has no reviewed withdrawal cancellation contract")
    table,condition,link=spec
    fence=capture_historical_read_fence(cur,uid,instance_id)
    cur.execute(f"""SELECT EXISTS(SELECT 1 FROM {table} j JOIN memory_source_withdrawals w
        ON w.user_id=j.user_id AND w.instance_id=j.instance_id
        JOIN conversation_turns t ON t.user_id=w.user_id AND t.instance_id=w.instance_id
            AND t.conversation_id=w.conversation_id AND t.turn_id=w.source_turn_id
        WHERE j.user_id=%s AND j.instance_id=%s AND j.operation_id=%s AND w.memory_id=%s
            AND ({condition}) AND ({link})) AS linked""",(uid,instance_id,operation_id,memory_id))
    if not cur.fetchone()["linked"]:
        raise VersionConflict("operation has no exact withdrawn target source")
    outcome="CANCEL_REQUESTED" if row["status"] in ("RUNNING","SUSPEND_REQUESTED") else "CANCELLED"
    event_id=None
    if apply:
        require_historical_read_fence(cur,uid,instance_id,fence)
        status,event_id,version=_cancel_operation_in_transaction(cur,actor,instance_id,operation_id,expected_version)
        if status.value!=outcome or version!=expected_version+1:
            raise VersionConflict("P0 cancellation outcome changed")
    return {"previous_version":expected_version,"final_version":expected_version+1,
            "historical_revision":fence.revision,"next_expiry":fence.next_expiry,
            "outcome":outcome,"owner_event_id":event_id}

def withdrawal_cancelled_admission(cur,user_id,instance_id,operation_id):
    """Existing producer retry may replace only a proven stopped safety attempt.

    No retry of unrelated user cancellation, pending cancellation, dispatched
    effect or terminal successful work. Used only on explicit owner retry.
    """
    from .memory_owner_remediation import _RECEIPTS,_parts
    cur.execute(_RECEIPTS+""" JOIN operations o ON o.user_id=r.user_id AND o.instance_id=r.instance_id
        AND o.operation_id=r.object_id
        WHERE r.user_id=%s AND r.instance_id=%s AND r.object_id=%s AND r.owner='RUNTIME'
          AND o.status='CANCELLED' AND o.effect_status='PREPARED' AND o.effect_class='NONE'
          AND o.version>=r.final_version ORDER BY r.recorded_at DESC LIMIT 1""",
        (user_id,instance_id,operation_id))
    row=cur.fetchone()
    if row is None:
        return False
    _parts(cur,row)
    return True
