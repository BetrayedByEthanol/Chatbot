"""P0-04 typed operation contracts and shared PostgreSQL commit primitives."""

import json
from datetime import datetime, timedelta
from enum import Enum
from uuid import UUID, NAMESPACE_URL, uuid4, uuid5

from pydantic import BaseModel, ConfigDict, Field, model_validator
from psycopg import Connection
from psycopg.pq import TransactionStatus

from .tool_contracts import PROCEDURE_AGENT_OPERATION, SLOW_TOOL, RESOURCE_KEY
from .goal_autonomy_contracts import GOAL_EVALUATION_OPERATION


class Priority(str, Enum):
    P0 = "P0"
    P1 = "P1"
    P2 = "P2"


class Policy(str, Enum):
    FOREGROUND_ASYNC = "FOREGROUND_ASYNC"
    BACKGROUND_EPHEMERAL = "BACKGROUND_EPHEMERAL"
    BACKGROUND_RESUMABLE = "BACKGROUND_RESUMABLE"


class Origin(str, Enum):
    USER = "USER"
    COGNITIVE = "COGNITIVE"
    GOAL = "GOAL"


class EffectClass(str, Enum):
    NONE = "NONE"
    READ_ONLY = "READ_ONLY"
    EXTERNAL = "EXTERNAL"


class Status(str, Enum):
    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    RETRY_WAIT = "RETRY_WAIT"
    CANCEL_REQUESTED = "CANCEL_REQUESTED"
    CANCELLED = "CANCELLED"
    SUSPEND_REQUESTED = "SUSPEND_REQUESTED"
    SUSPENDED = "SUSPENDED"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    BLOCKED = "BLOCKED"
    OUTCOME_UNKNOWN = "OUTCOME_UNKNOWN"


class EnqueueOperation(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    operation_id: UUID
    instance_id: UUID
    expected_generation: int = Field(ge=1)
    idempotency_key: str = Field(min_length=1, max_length=128)
    operation_type: str = Field(min_length=1, max_length=128)
    origin: Origin = Origin.USER
    execution_policy: Policy = Policy.FOREGROUND_ASYNC
    priority_class: Priority = Priority.P1
    effect_class: EffectClass = EffectClass.NONE
    resources: dict[str, int] = Field(min_length=1)
    capabilities: tuple[str, ...] = ()
    dependencies: tuple[UUID, ...] = ()
    concurrency_group: str | None = Field(default=None, min_length=1, max_length=128)
    eligible_at: datetime | None = None
    deadline: datetime | None = None
    timeout_seconds: int = Field(default=300, ge=1, le=86400)
    max_attempts: int = Field(default=3, ge=1, le=30)
    input_versions: dict[str, int] = Field(default_factory=dict)
    task_id: UUID | None = None  # Registered Procedure or research Task gate.

    @model_validator(mode="after")
    def validate_operation(self):
        from .external_research_contracts import (
            RESEARCH_OPERATION,RESEARCH_OPERATIONS,RESEARCH_RESOURCE,SYNTHESIS_RESOURCE,
        )
        expected_resources=({RESEARCH_RESOURCE:1} if self.operation_type==RESEARCH_OPERATION
                            else {RESEARCH_RESOURCE:1,SYNTHESIS_RESOURCE:1})
        expected_timeout=60 if self.operation_type==RESEARCH_OPERATION else 180
        research_task=self.operation_type==RESEARCH_OPERATION and self.task_id is not None
        if self.operation_type in RESEARCH_OPERATIONS and (
            self.origin is not Origin.USER or self.execution_policy is not Policy.FOREGROUND_ASYNC
            or self.priority_class is not Priority.P1 or self.effect_class is not EffectClass.READ_ONLY
            or self.resources!=expected_resources or self.capabilities!=(self.operation_type,)
            or self.dependencies
            or (not research_task and (self.task_id is not None or self.input_versions))
            or (research_task and (set(self.input_versions)!={"task"} or self.input_versions["task"]<1))
            or self.eligible_at is not None or self.deadline is not None
            or self.timeout_seconds!=expected_timeout or self.max_attempts!=1
            or self.concurrency_group!=f"external-research:{self.instance_id}"
            or self.idempotency_key!=f"external-research:{self.operation_id}"):
            raise ValueError("external research operation must match the registered research gate")
        agent_step=self.operation_type==PROCEDURE_AGENT_OPERATION
        if self.task_id is not None and not (agent_step or research_task):
            raise ValueError("task-owned operations require the registered procedure gate or research Task gate")
        if agent_step:
            # P4-04 adds ONLY a separately approved GOAL/P2 single-epoch
            # variant of the preexisting READ_ONLY registered tool.
            valid_mode=(
                (self.origin is Origin.USER
                 and self.execution_policy is Policy.FOREGROUND_ASYNC
                 and self.priority_class is Priority.P1)
                or
                (self.origin is Origin.GOAL
                 and self.execution_policy is Policy.BACKGROUND_RESUMABLE
                 and self.priority_class is Priority.P2)
            )
            if (
                self.task_id is None
                or not valid_mode
                or self.effect_class is not EffectClass.READ_ONLY
                or self.capabilities!=(SLOW_TOOL,)
                or self.resources!={RESOURCE_KEY:1}
                or self.dependencies or self.eligible_at is not None
                or self.deadline is not None
                or self.timeout_seconds!=300 or self.max_attempts!=3
                or self.concurrency_group!=f"procedure.agent:{self.operation_id}"
                or self.idempotency_key!=f"procedure-agent:{self.operation_id}"
                or set(self.input_versions)
                    !={"task","procedure_run","procedure_step"}
                or any(v<1 for v in self.input_versions.values())
            ):
                raise ValueError("procedure AGENT operation does not match the restricted tool gate")
        if self.execution_policy == Policy.BACKGROUND_EPHEMERAL and self.priority_class != Priority.P1:
            raise ValueError("Background ephemeral operation must use P1")
        if self.execution_policy == Policy.BACKGROUND_RESUMABLE and self.priority_class != Priority.P2:
            raise ValueError("Background resumable operation must use P2")
        if self.priority_class == Priority.P2 and self.execution_policy != Policy.BACKGROUND_RESUMABLE:
            raise ValueError("P2 requires Background resumable policy")
        if self.execution_policy == Policy.FOREGROUND_ASYNC and self.priority_class == Priority.P2:
            raise ValueError("Foreground work cannot be P2")
        if self.effect_class == EffectClass.EXTERNAL and self.origin != Origin.USER:
            raise ValueError("external effects require explicit user-origin admission")
        if len(set(self.dependencies)) != len(self.dependencies) or self.operation_id in self.dependencies:
            raise ValueError("dependency list contains duplicate or self-reference")
        if any(not (1 <= len(name) <= 128) or units <= 0
               for name, units in self.resources.items()):
            raise ValueError("invalid resource key or units")
        if any(not (1 <= len(c) <= 128) for c in self.capabilities):
            raise ValueError("capability names must be 1..128 characters")
        if len(set(self.capabilities)) != len(self.capabilities):
            raise ValueError("duplicate capabilities")
        if any(v < 0 for v in self.input_versions.values()):
            raise ValueError("negative dependency version")
        permitted_versions=(
            {"task","procedure_run","procedure_step"}
            if agent_step else {"task"} if research_task else {"persona_instance"}
        )
        if set(self.input_versions) - permitted_versions:
            raise ValueError("unknown input version owner")
        for dt in (self.eligible_at, self.deadline):
            if dt is not None and (dt.tzinfo is None or dt.utcoffset() is None):
                raise ValueError("timestamps must be timezone-aware")
        # Deadline validity relative to the current clock is checked only
        # after scoped idempotency lookup, so historical retries still replay.
        return self


class EnqueueResult(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    operation_id: UUID
    event_id: UUID
    status: Status
    replayed: bool = False


class OperationLease(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    operation_id: UUID
    user_id: UUID
    instance_id: UUID
    worker_id: str
    claim_generation: int
    selection_generation: int
    background_epoch: int | None
    attempt_count: int
    lease_until: datetime


class InvalidOperation(Exception):
    pass


class StaleOperation(Exception):
    pass


class ResourceUnavailable(Exception):
    pass


def require_idle(connection: Connection) -> None:
    if not connection.autocommit or connection.info.transaction_status != TransactionStatus.IDLE:
        raise ValueError("operation commands require an idle autocommit connection")



def count_active_background_p2(cursor, user_id: UUID, instance_id: UUID,
                               background_epoch: int) -> int:
    """P0 admission budget: stale queued P2 is not a permanent reservation.

    RUNNING/CANCEL_REQUESTED/SUSPEND_REQUESTED always consume a slot until P0
    releases the active claim. QUEUED/RETRY_WAIT consume a slot only while
    their exact user-approved Task/Run/Step grant remains executable. P0's
    separate recovery pass journals permanently stale queued operations.
    """
    cursor.execute(
        """SELECT count(*) AS active
           FROM operations o
           LEFT JOIN procedure_agent_operation_authorizations a
             ON a.operation_id=o.operation_id AND a.user_id=o.user_id
            AND a.instance_id=o.instance_id
           LEFT JOIN goal_tasks task ON task.task_id=o.task_id
             AND task.user_id=o.user_id AND task.instance_id=o.instance_id
           LEFT JOIN procedure_runs run ON run.run_id=a.run_id
             AND run.user_id=a.user_id AND run.instance_id=a.instance_id
           LEFT JOIN procedure_run_steps step ON step.run_id=a.run_id
             AND step.step_id=a.step_id
             AND step.user_id=a.user_id AND step.instance_id=a.instance_id
           WHERE o.user_id=%s AND o.instance_id=%s
             AND o.background_epoch=%s AND o.priority_class='P2'
             AND o.status IN ('QUEUED','RETRY_WAIT','RUNNING',
                              'CANCEL_REQUESTED','SUSPEND_REQUESTED')
             AND (o.status IN ('RUNNING','CANCEL_REQUESTED','SUSPEND_REQUESTED')
                  OR (
                    o.operation_type=%s AND a.state='AUTHORIZED'
                    AND a.approved_background_epoch=o.background_epoch
                    AND a.selection_generation=o.selection_generation
                    AND task.status='PLANNED' AND NOT task.suspended
                    AND task.version=a.task_version
                    AND (task.deadline IS NULL OR task.deadline>clock_timestamp())
                    AND run.status='ACTIVE' AND run.version=a.run_version
                    AND step.status IN ('NOT_STARTED','FAILED','BLOCKED')
                    AND step.version=a.step_version
                    AND step.executor='AGENT' AND step.capability=a.capability
                    AND o.input_versions->>'task'=a.task_version::text
                    AND o.input_versions->>'procedure_run'=a.run_version::text
                    AND o.input_versions->>'procedure_step'=a.step_version::text
                  )
                  OR (o.operation_type=%s AND EXISTS(
                    SELECT 1 FROM goal_autonomy_jobs job
                    JOIN background_ready_epochs ready
                      ON ready.user_id=job.user_id
                     AND ready.instance_id=job.instance_id
                     AND ready.background_epoch=job.background_epoch
                    JOIN background_preparation_epochs epoch
                      ON epoch.user_id=job.user_id
                     AND epoch.instance_id=job.instance_id
                     AND epoch.background_epoch=job.background_epoch
                    JOIN goal_records goal
                      ON goal.goal_id=job.goal_id
                     AND goal.user_id=job.user_id
                     AND goal.instance_id=job.instance_id
                    WHERE job.operation_id=o.operation_id
                      AND job.status='STAGED'
                      AND job.expected_generation=o.selection_generation
                      AND job.background_epoch=o.background_epoch
                      AND epoch.selection_generation=o.selection_generation
                      AND epoch.status='PENDING'
                      AND epoch.preparation_stage='READY'
                      AND goal.status='ACTIVE'
                      AND goal.version=job.parent_version
                      AND goal.created_event_id=job.parent_created_event_id
                  ))
                  )""",
        (user_id,instance_id,background_epoch,PROCEDURE_AGENT_OPERATION,
         GOAL_EVALUATION_OPERATION),
    )
    return cursor.fetchone()["active"]


def event_for(cursor, row: dict, event_type: str, detail: dict | None = None, *, source_id: str = 'operation.scheduler', trust_level: str = 'TRUSTED_PLATFORM') -> UUID:
    """Append operation domain event + matching outbox inside caller's transaction."""
    operation_id = row["operation_id"]
    instance_id = row["instance_id"]
    user_id = row["user_id"]
    stream_id = uuid5(NAMESPACE_URL, f"persona-agent/operation/{operation_id}")
    cursor.execute(
        """
        INSERT INTO event_streams(stream_id,user_id,instance_id,domain)
        VALUES (%s,%s,%s,%s) ON CONFLICT (stream_id) DO NOTHING
        """,
        (stream_id, user_id, instance_id, f"operation:{operation_id}"),
    )
    cursor.execute(
        """
        UPDATE event_streams SET last_sequence=last_sequence+1
        WHERE stream_id=%s AND user_id=%s AND instance_id=%s
        RETURNING last_sequence
        """,
        (stream_id, user_id, instance_id),
    )
    seq = cursor.fetchone()
    if seq is None:
        raise InvalidOperation("event stream scope mismatch")
    event_id = uuid4()
    cursor.execute(
        """
        INSERT INTO events (
            event_id,event_type,schema_version,user_id,instance_id,
            stream_id,stream_sequence,source_id,trust_level,payload
        ) VALUES (%s,%s,1,%s,%s,%s,%s,%s,%s,%s::jsonb)
        """,
        (
            event_id,event_type,user_id,instance_id,stream_id,
            seq["last_sequence"],source_id,trust_level,
            json.dumps({"operation_id":str(operation_id),**(detail or {})}),
        ),
    )
    cursor.execute(
        "INSERT INTO outbox(outbox_id,event_id) VALUES (%s,%s)",
        (uuid4(),event_id),
    )
    return event_id


def lock_operation(cursor, operation_id: UUID) -> dict:
    cursor.execute(
        "SELECT * FROM operations WHERE operation_id=%s FOR UPDATE",
        (operation_id,),
    )
    row = cursor.fetchone()
    if row is None:
        raise InvalidOperation("operation not found")
    return row


def require_claim(cursor, lease: OperationLease, *, statuses=("RUNNING",)) -> dict:
    """Check full fencing token and current PostgreSQL time under operation lock."""
    row = lock_operation(cursor, lease.operation_id)
    cursor.execute("SELECT clock_timestamp() AS server_now")
    now = cursor.fetchone()["server_now"]
    if (
        row["status"] not in statuses or row["worker_id"] != lease.worker_id
        or row["claim_generation"] != lease.claim_generation
        or row["selection_generation"] != lease.selection_generation
        or row["user_id"] != lease.user_id or row["instance_id"] != lease.instance_id
        or row["background_epoch"] != lease.background_epoch
        or row["lease_until"] is None or row["lease_until"] <= now
        or (row["deadline"] is not None and row["deadline"] <= now)
        or (
            row["claimed_at"] is not None
            and row["claimed_at"] + timedelta(
                seconds=row["timeout_seconds"]
            ) <= now
        )
    ):
        raise StaleOperation("attempt is no longer valid")
    return row


def require_current_authority(cursor, row: dict) -> None:
    """Same row lock as persona selection/switch; reject obsolete generations."""
    cursor.execute(
        """
        SELECT instance_id,generation,mode,background_epoch
        FROM persona_selection WHERE user_id=%s FOR SHARE
        """,
        (row["user_id"],),
    )
    state = cursor.fetchone()
    if (
        state is None or state["instance_id"] != row["instance_id"]
        or state["generation"] != row["selection_generation"]
    ):
        raise StaleOperation("persona execution generation revoked")
    if row["execution_policy"] != Policy.FOREGROUND_ASYNC.value and (
        state["mode"] != "BACKGROUND"
        or state["background_epoch"] != row["background_epoch"]
    ):
        raise StaleOperation("background epoch or mode invalidated")
    if row["execution_policy"] != Policy.FOREGROUND_ASYNC.value:
        from .persona_role import epoch_role_current
        if not epoch_role_current(cursor,row["user_id"],row["instance_id"],row["background_epoch"]):
            raise StaleOperation("Background persona role revision retired")
    if "persona_instance" in row["input_versions"]:
        cursor.execute(
            """
            SELECT version FROM persona_instances
            WHERE user_id=%s AND id=%s FOR SHARE
            """,
            (row["user_id"],row["instance_id"]),
        )
        version=cursor.fetchone()
        if version is None or version["version"] != row["input_versions"]["persona_instance"]:
            raise StaleOperation("operation input state version changed")


def release_resources(cursor, row: dict) -> None:
    """Only callers holding the operation row lock may release its resources."""
    cursor.execute(
        """
        DELETE FROM operation_resource_reservations
        WHERE operation_id=%s RETURNING resource_key,units
        """,
        (row["operation_id"],),
    )
    units = sorted(cursor.fetchall(), key=lambda x:x["resource_key"])
    for reservation in units:
        cursor.execute(
            """
            UPDATE execution_resource_pools
            SET active_units=active_units-%s,
                active_non_p0_units=active_non_p0_units-%s
            WHERE resource_key=%s
              AND active_units >= %s
              AND active_non_p0_units >= %s
            RETURNING resource_key
            """,
            (
                reservation["units"],
                reservation["units"] if row["priority_class"]!="P0" else 0,
                reservation["resource_key"],reservation["units"],
                reservation["units"] if row["priority_class"]!="P0" else 0,
            ),
        )
        if cursor.fetchone() is None:
            raise InvalidOperation("resource reservation accounting mismatch")
    cursor.execute(
        "DELETE FROM operation_concurrency_locks WHERE operation_id=%s",
        (row["operation_id"],),
    )
