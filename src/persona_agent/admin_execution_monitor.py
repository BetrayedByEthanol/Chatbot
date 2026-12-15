"""ADM-4B read-only autonomous-selection and recovery evidence.

Only existing scoped owner records. No evaluation, scheduler probe or recovery.
"""
from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import Field

from .admin_execution import _read, stringify
from .model_registry_contracts import Contract
from .operation_contracts import Status


class SelectionRecord(Contract):
    operation_id: UUID
    task_id: UUID | None
    goal_id: UUID
    background_epoch: str
    event_id: UUID | None
    recorded_at: datetime
    selection: Literal["TASK_ADMITTED","GOAL_STAGED"]
    job_status: str | None
    operation_status: Status | None
    plan_review_id: UUID | None


class AlignmentRejection(Contract):
    task_id: UUID
    goal_id: UUID
    background_epoch: str
    decision: Literal["BLOCKED","REVIEW"]
    reason: str
    verified_at: datetime


class Arbitration(Contract):
    event_id: UUID
    operation_id: UUID
    displaced_operation_id: UUID
    preference_event_id: UUID
    kind: Literal["TASK_PREFER_OVER","GOAL_RESOURCE_PREFERENCE"]
    recorded_at: datetime


class RecoveryEvent(Contract):
    event_id: UUID
    operation_id: UUID
    event_type: str
    stream_sequence: str
    recorded_at: datetime
    recorded_status: Status | None


class PendingOperation(Contract):
    operation_id: UUID
    status: Status
    effect_class: str
    effect_status: str
    claim_generation: str
    attempt_count: int
    max_attempts: int
    eligible_at: datetime
    lease_until: datetime | None
    has_checkpoint: bool
    reserved_units: str
    updated_at: datetime


class Poll(Contract):
    background_epoch: str
    autonomous_polled_at: datetime | None
    goal_autonomy_polled_at: datetime | None


class Monitor(Contract):
    instance_id: UUID
    observed_at: datetime
    selections: list[SelectionRecord] = Field(max_length=32)
    selections_truncated: bool
    alignment_rejections: list[AlignmentRejection] = Field(max_length=32)
    alignment_truncated: bool
    arbitration: list[Arbitration] = Field(max_length=32)
    arbitration_truncated: bool
    recovery: list[RecoveryEvent] = Field(max_length=64)
    recovery_truncated: bool
    unresolved: list[PendingOperation] = Field(max_length=32)
    unresolved_truncated: bool
    polls: list[Poll] = Field(max_length=20)
    polls_truncated: bool


def read_monitor(connection,token,instance_id):
    def query(cur,identity,now):
        scope=(identity.user_id,identity.instance_id)
        # A committed queue event from the exact Background producer is
        # evidence of admitted selection; an approval alone is not selection.
        # The Goal owner stages before P0 enqueue, so preserve that distinction.
        cur.execute("""SELECT * FROM (
            SELECT o.operation_id,a.task_id,t.goal_id,o.background_epoch,e.event_id,
                e.recorded_at,'TASK_ADMITTED' AS selection,NULL::text AS job_status,
                o.status AS operation_status,NULL::uuid AS plan_review_id
            FROM operations o JOIN procedure_agent_operation_authorizations a
                ON a.operation_id=o.operation_id AND a.user_id=o.user_id AND a.instance_id=o.instance_id
            JOIN goal_tasks t ON t.task_id=a.task_id AND t.user_id=a.user_id AND t.instance_id=a.instance_id
            JOIN events e ON e.user_id=o.user_id AND e.instance_id=o.instance_id
                AND e.payload->>'operation_id'=o.operation_id::text
                AND e.event_type='operation.queued.v1' AND e.source_id='background.autonomous.dispatch'
                AND e.trust_level='TRUSTED_PLATFORM'
            WHERE o.user_id=%s AND o.instance_id=%s AND o.origin='GOAL'
                AND o.priority_class='P2' AND o.background_epoch IS NOT NULL
            UNION ALL
            SELECT j.operation_id,NULL::uuid,j.goal_id,j.background_epoch,NULL::uuid,
                j.staged_at,'GOAL_STAGED',j.status,o.status,j.plan_review_id
            FROM goal_autonomy_jobs j LEFT JOIN operations o ON o.operation_id=j.operation_id
                AND o.user_id=j.user_id AND o.instance_id=j.instance_id
            WHERE j.user_id=%s AND j.instance_id=%s
            ) s ORDER BY recorded_at DESC,operation_id DESC LIMIT 33""",(*scope,*scope))
        selections=cur.fetchall()
        cur.execute("""SELECT task_id,goal_id,background_epoch,decision,reason,verified_at
            FROM background_alignment_task_checks WHERE user_id=%s AND instance_id=%s
            AND decision IN ('BLOCKED','REVIEW')
            ORDER BY verified_at DESC,background_epoch DESC,task_id LIMIT 33""",scope)
        checks=cur.fetchall()
        # Only actual claim preference proof, with all referenced IDs
        # re-scoped by their owners. No arbitrary event payload leaves here.
        cur.execute("""SELECT e.event_id,o.operation_id,d.operation_id AS displaced_operation_id,
            p.event_id AS preference_event_id,e.payload->'priority_arbitration'->>'kind' AS kind,e.recorded_at
            FROM events e JOIN operations o ON o.user_id=e.user_id AND o.instance_id=e.instance_id
                AND o.operation_id::text=e.payload->>'operation_id'
            JOIN operations d ON d.user_id=e.user_id AND d.instance_id=e.instance_id
                AND d.operation_id::text=e.payload->'priority_arbitration'->>'displaced_operation_id'
            JOIN events p ON p.user_id=e.user_id AND p.instance_id=e.instance_id
                AND p.event_id::text=e.payload->'priority_arbitration'->>'event_id'
            WHERE e.user_id=%s AND e.instance_id=%s AND e.event_type='operation.claimed.v1' AND e.trust_level='TRUSTED_PLATFORM'
                AND e.payload->'priority_arbitration'->>'kind' IN ('TASK_PREFER_OVER','GOAL_RESOURCE_PREFERENCE')
            ORDER BY e.recorded_at DESC,e.event_id DESC LIMIT 33""",scope)
        arbitration=cur.fetchall()
        cur.execute("""SELECT e.event_id,o.operation_id,e.event_type,e.stream_sequence,e.recorded_at,
            CASE e.event_type
                WHEN 'operation.cancel_requested.v1' THEN 'CANCEL_REQUESTED'
                WHEN 'operation.cancelled.v1' THEN 'CANCELLED'
                WHEN 'operation.suspend_requested.v1' THEN 'SUSPEND_REQUESTED'
                WHEN 'operation.suspended.v1' THEN 'SUSPENDED'
                WHEN 'operation.resumed.v1' THEN 'QUEUED'
                WHEN 'operation.retry_wait.v1' THEN 'RETRY_WAIT'
                WHEN 'operation.outcome_unknown.v1' THEN 'OUTCOME_UNKNOWN'
                WHEN 'operation.failed.v1' THEN 'FAILED'
                WHEN 'operation.blocked.v1' THEN 'BLOCKED'
                WHEN 'operation.recovered.v1' THEN e.payload->>'status'
                WHEN 'operation.reconciled.v1' THEN e.payload->>'status' END AS recorded_status
            FROM events e JOIN operations o ON o.user_id=e.user_id AND o.instance_id=e.instance_id
                AND o.operation_id::text=e.payload->>'operation_id'
            WHERE e.user_id=%s AND e.instance_id=%s AND e.event_type=ANY(%s::text[])
            ORDER BY e.recorded_at DESC,e.event_id DESC LIMIT 65""",(*scope,[
                "operation.cancel_requested.v1","operation.cancelled.v1","operation.suspend_requested.v1",
                "operation.suspended.v1","operation.checkpointed.v1","operation.resumed.v1",
                "operation.retry_wait.v1","operation.recovered.v1","operation.outcome_unknown.v1",
                "operation.reconciled.v1","operation.failed.v1","operation.blocked.v1"]))
        recovery=cur.fetchall()
        cur.execute("""SELECT o.operation_id,o.status,o.effect_class,o.effect_status,o.claim_generation,
            o.attempt_count,o.max_attempts,o.eligible_at,o.lease_until,o.checkpoint_ref IS NOT NULL AS has_checkpoint,
            coalesce((SELECT sum(r.units) FROM operation_resource_reservations r
                WHERE r.operation_id=o.operation_id),0) AS reserved_units,o.updated_at
            FROM operations o WHERE o.user_id=%s AND o.instance_id=%s
            AND (o.status IN ('CANCEL_REQUESTED','SUSPEND_REQUESTED','SUSPENDED','RETRY_WAIT','OUTCOME_UNKNOWN','BLOCKED')
                OR (o.status='RUNNING' AND o.lease_until<=%s))
            ORDER BY o.updated_at DESC,o.operation_id DESC LIMIT 33""",(*scope,now))
        pending=cur.fetchall()
        cur.execute("""SELECT background_epoch,autonomous_polled_at,goal_autonomy_polled_at
            FROM background_preparation_epochs WHERE user_id=%s AND instance_id=%s
            ORDER BY background_epoch DESC LIMIT 21""",scope)
        polls=cur.fetchall()
        return Monitor(instance_id=scope[1],observed_at=now,
            selections=[SelectionRecord(**stringify(r,{"background_epoch"})) for r in selections[:32]],
            selections_truncated=len(selections)>32,
            alignment_rejections=[AlignmentRejection(**stringify(r,{"background_epoch"})) for r in checks[:32]],
            alignment_truncated=len(checks)>32,
            arbitration=[Arbitration(**r) for r in arbitration[:32]],arbitration_truncated=len(arbitration)>32,
            recovery=[RecoveryEvent(**{**stringify(r,{"stream_sequence"}),"recorded_status":
                r["recorded_status"] if r["recorded_status"] in {s.value for s in Status} else None})
                for r in recovery[:64]],recovery_truncated=len(recovery)>64,
            unresolved=[PendingOperation(**stringify(r,{"claim_generation","reserved_units"})) for r in pending[:32]],
            unresolved_truncated=len(pending)>32,
            polls=[Poll(**stringify(r,{"background_epoch"})) for r in polls[:20]],polls_truncated=len(polls)>20)
    return _read(connection,token,instance_id,query)
