"""P0-04 operation admission: scoped enqueue, capability/dependency checks, fenced claim."""

import json
from collections import deque
from datetime import datetime, timezone
from uuid import uuid4

from psycopg import Connection
from psycopg.rows import dict_row

from .contracts import TrustedActor
from .lifecycle import TrustedPlatformActor
from .summary_contracts import SUMMARY_OPERATION, SUMMARY_CAPABILITY, SUMMARY_RESOURCE
from .cognitive_contracts import COGNITIVE_OPERATION, COGNITIVE_CAPABILITY, COGNITIVE_RESOURCE
from .goal_autonomy_contracts import (
    GOAL_EVALUATION_OPERATION,GOAL_EVALUATION_CAPABILITY,
    GOAL_EVALUATION_RESOURCE,GOAL_EVALUATION_SOURCE,
)
from .operation_contracts import (
    EffectClass, EnqueueOperation, EnqueueResult, InvalidOperation, Origin,
    OperationLease, Policy, Priority, ResourceUnavailable, Status,
    event_for, require_idle, count_active_background_p2,
)
from .runtime import (
    IdempotencyConflict, PermissionDenied, StaleSelection, VersionConflict,
    _fingerprint,
)
from .tool_contracts import PROCEDURE_AGENT_OPERATION, SLOW_TOOL, RESOURCE_KEY
from .capability_policy import admission_revisions,require_operation_capability
from .external_research_contracts import RESEARCH_OPERATION,RESEARCH_OPERATIONS
from .procedure_agent_gate import (
    require_procedure_agent_gate,require_execution_goal_dependencies,
)


def configure_resource_pool(
    connection: Connection,
    resource_key: str,
    *,
    capacity_units: int,
    p0_reserved_units: int = 0,
) -> None:
    """Trusted deployment configuration; never expose as persona/tool command."""
    require_idle(connection)
    if not 1 <= len(resource_key) <= 128:
        raise ValueError("invalid resource key")
    if not 0 <= p0_reserved_units <= capacity_units or capacity_units <= 0:
        raise ValueError("invalid capacity or P0 reserve")
    with connection.transaction():
        cursor = connection.execute(
            """
            INSERT INTO execution_resource_pools (
                resource_key,capacity_units,p0_reserved_units
            ) VALUES (%s,%s,%s)
            ON CONFLICT(resource_key) DO UPDATE
            SET capacity_units=excluded.capacity_units,
                p0_reserved_units=excluded.p0_reserved_units
            WHERE execution_resource_pools.active_units <= excluded.capacity_units
              AND execution_resource_pools.active_non_p0_units
                    <= excluded.capacity_units - excluded.p0_reserved_units
            RETURNING resource_key
            """,
            (resource_key,capacity_units,p0_reserved_units),
        )
        if cursor.fetchone() is None:
            raise ResourceUnavailable(
                "pool reconfiguration would violate active total or non-P0 reservations"
            )


def enqueue_operation(
    connection: Connection,
    actor: TrustedActor | TrustedPlatformActor,
    command: EnqueueOperation,
) -> EnqueueResult:
    """Idempotent admission to durable queue; actual worker eligibility is rechecked."""
    require_idle(connection)
    platform = type(actor) is TrustedPlatformActor
    if type(actor) is not TrustedActor and not platform:
        raise PermissionDenied("enqueue requires a trusted user or platform actor")
    if type(actor) is TrustedActor and actor.application_session_id is not None:
        raise PermissionDenied("application session has no durable operation admission grant")
    # P2-03 grants the internal automation worker ONLY non-effecting summary
    # admission. It is not a generic platform permission to enqueue tools,
    # goals, external effects or arbitrary cognitive operations.
    is_summary_admission=(
        command.operation_type == SUMMARY_OPERATION
        and command.origin in (Origin.USER,Origin.COGNITIVE)
        and command.effect_class is EffectClass.NONE
        and command.execution_policy is Policy.FOREGROUND_ASYNC
        and command.priority_class is Priority.P1
        and command.resources == {SUMMARY_RESOURCE: 1}
        and command.capabilities == (SUMMARY_CAPABILITY,)
        and not command.dependencies
        and command.task_id is None
        and command.eligible_at is None
        and command.deadline is None
        and command.timeout_seconds == 300
        and command.max_attempts == 3
        and not command.input_versions
    )
    is_cognitive_admission=(
        platform
        and command.operation_type==COGNITIVE_OPERATION
        and command.origin is Origin.COGNITIVE
        and command.effect_class is EffectClass.NONE
        and command.execution_policy is Policy.FOREGROUND_ASYNC
        and command.priority_class is Priority.P1
        and command.resources=={COGNITIVE_RESOURCE:1}
        and command.capabilities==(COGNITIVE_CAPABILITY,)
        and command.concurrency_group is not None
        and not command.dependencies and command.task_id is None
        and command.eligible_at is None and command.deadline is None
        and command.timeout_seconds==300 and command.max_attempts==3
        and not command.input_versions
        and command.idempotency_key==f"cognition:{command.operation_id}"
    )
    is_background_agent_admission=(
        platform and actor.source_id=="background.autonomous.dispatch"
        and command.operation_type==PROCEDURE_AGENT_OPERATION
        and command.origin is Origin.GOAL
        and command.execution_policy is Policy.BACKGROUND_RESUMABLE
        and command.priority_class is Priority.P2
        and command.effect_class is EffectClass.READ_ONLY
        and command.capabilities==(SLOW_TOOL,)
        and command.resources=={RESOURCE_KEY:1}
        and command.task_id is not None
        and not command.dependencies and command.eligible_at is None
        and command.deadline is None
        and command.timeout_seconds==300 and command.max_attempts==3
        and set(command.input_versions)=={
            "task","procedure_run","procedure_step"}
        and command.concurrency_group==f"procedure.agent:{command.operation_id}"
        and command.idempotency_key==f"procedure-agent:{command.operation_id}"
    )
    is_goal_evaluation_admission=(
        platform and actor.source_id=="goal.autonomy.scheduler"
        and command.operation_type==GOAL_EVALUATION_OPERATION
        and command.origin is Origin.GOAL
        and command.effect_class is EffectClass.NONE
        and command.execution_policy is Policy.BACKGROUND_RESUMABLE
        and command.priority_class is Priority.P2
        and command.resources=={GOAL_EVALUATION_RESOURCE:1}
        and command.capabilities==(GOAL_EVALUATION_CAPABILITY,)
        and command.concurrency_group==f"goal.evaluation:{command.instance_id}"
        and not command.dependencies and command.task_id is None
        and command.eligible_at is None and command.deadline is None
        and command.timeout_seconds==300 and command.max_attempts==3
        and not command.input_versions
        and command.idempotency_key==f"goal-eval:{command.operation_id}"
    )
    if platform and not (
        is_summary_admission or is_cognitive_admission
        or is_background_agent_admission or is_goal_evaluation_admission
    ):
        raise PermissionDenied("platform admission is restricted to staged summary or cognitive operations or exact approved Background steps")
    # A caller can repair a job staged by the OTHER authorized producer,
    # but may not create fresh operations with that producer's origin.
    # Validate the immutable P2-03 staged job before a cross-origin enqueue.
    cross_origin=(
        (platform and command.origin is Origin.USER)
        or (not platform and command.origin is Origin.COGNITIVE)
    )
    cross_origin_denied=(
        "cross-origin admission requires a staged summary" if platform else
        "agent-originated operation requires a platform actor"
    )
    if cross_origin and (
        not is_summary_admission
        or command.idempotency_key!=f"summary:{command.operation_id}"
    ):
        raise PermissionDenied(cross_origin_denied)
    fingerprint = _fingerprint(command)
    receipt_id=uuid4()

    with connection.transaction():
        with connection.cursor(row_factory=dict_row) as cur:
            if is_goal_evaluation_admission:
                # No generic P2 Goal-origin grant. An immutable staged job
                # must be bound to this exact READY Background epoch.
                cur.execute(
                    """SELECT 1 FROM goal_autonomy_jobs j
                       JOIN persona_selection selected
                         ON selected.user_id=j.user_id
                        AND selected.instance_id=j.instance_id
                        AND selected.generation=j.expected_generation
                        AND selected.background_epoch=j.background_epoch
                        AND selected.mode='BACKGROUND'
                       JOIN background_preparation_epochs epoch
                         ON epoch.user_id=j.user_id
                        AND epoch.instance_id=j.instance_id
                        AND epoch.background_epoch=j.background_epoch
                        AND epoch.selection_generation=selected.generation
                       JOIN background_ready_epochs ready
                         ON ready.user_id=j.user_id
                        AND ready.instance_id=j.instance_id
                        AND ready.background_epoch=j.background_epoch
                       JOIN goal_records g
                         ON g.goal_id=j.goal_id AND g.user_id=j.user_id
                        AND g.instance_id=j.instance_id
                       WHERE j.operation_id=%s AND j.user_id=%s
                         AND j.instance_id=%s
                         AND j.expected_generation=%s AND j.status='STAGED'
                         AND epoch.status='PENDING'
                         AND epoch.preparation_stage='READY'
                         AND g.status='ACTIVE' AND g.version=j.parent_version
                         AND g.created_event_id=j.parent_created_event_id""",
                    (command.operation_id,actor.user_id,command.instance_id,
                     command.expected_generation),
                )
                if cur.fetchone() is None:
                    raise PermissionDenied("Goal evaluation lacks staged READY epoch grant")
            if is_cognitive_admission:
                # Stage-before-enqueue is a separately committed Cognitive
                # domain authorization, not a blanket platform permission.
                cur.execute(
                    """SELECT conversation_id FROM cognitive_jobs
                       WHERE operation_id=%s AND user_id=%s AND instance_id=%s
                         AND expected_generation=%s""",
                    (command.operation_id,actor.user_id,command.instance_id,
                     command.expected_generation),
                )
                staged=cur.fetchone()
                if (staged is None or command.concurrency_group
                    !=f"cognition:{staged['conversation_id']}"):
                    raise PermissionDenied("cognitive operation has no matching staged range")
            if cross_origin:
                cur.execute(
                    """SELECT conversation_id FROM conversation_summary_jobs
                       WHERE operation_id=%s AND user_id=%s AND instance_id=%s
                         AND expected_generation=%s AND admission_origin=%s""",
                    (command.operation_id,actor.user_id,command.instance_id,
                     command.expected_generation,command.origin.value),
                )
                staged=cur.fetchone()
                if (staged is None or command.concurrency_group
                    !=f"summary:{staged['conversation_id']}"):
                    raise PermissionDenied(cross_origin_denied)
            cur.execute(
                "SELECT 1 FROM persona_instances WHERE user_id=%s AND id=%s",
                (actor.user_id,command.instance_id),
            )
            if cur.fetchone() is None:
                raise PermissionDenied("operation instance outside authenticated scope")
            cur.execute(
                """
                INSERT INTO command_receipts (
                    receipt_id,user_id,instance_id,command_type,
                    idempotency_key,request_fingerprint
                ) VALUES (%s,%s,%s,'operation.enqueue.v1',%s,%s)
                ON CONFLICT(user_id,instance_id,command_type,idempotency_key)
                DO NOTHING RETURNING receipt_id
                """,
                (
                    receipt_id,actor.user_id,command.instance_id,
                    command.idempotency_key,fingerprint,
                ),
            )
            if cur.fetchone() is None:
                cur.execute(
                    """
                    SELECT request_fingerprint,result_json
                    FROM command_receipts
                    WHERE user_id=%s AND instance_id=%s
                      AND command_type='operation.enqueue.v1'
                      AND idempotency_key=%s
                    """,
                    (actor.user_id,command.instance_id,command.idempotency_key),
                )
                prior=cur.fetchone()
                if prior is None or prior["request_fingerprint"] != fingerprint:
                    raise IdempotencyConflict("same enqueue key with different content")
                if prior["result_json"] is None:
                    raise InvalidOperation("committed enqueue is missing durable result")
                return EnqueueResult.model_validate(prior["result_json"]).model_copy(
                    update={"replayed":True},
                )

            cur.execute(
                """
                SELECT instance_id,generation,mode,background_epoch
                FROM persona_selection WHERE user_id=%s FOR SHARE
                """,
                (actor.user_id,),
            )
            selected=cur.fetchone()
            if (
                selected is None or selected["instance_id"] != command.instance_id
                or selected["generation"] != command.expected_generation
            ):
                raise StaleSelection("enqueue selection generation invalid")

            if is_background_agent_admission or is_goal_evaluation_admission:
                from .persona_role import epoch_role_current
                if not epoch_role_current(cur,actor.user_id,command.instance_id,selected["background_epoch"]):
                    raise PermissionDenied("Background persona role revision retired")
            if is_goal_evaluation_admission:
                if selected["mode"]!="BACKGROUND":
                    raise PermissionDenied("Goal evaluation requires Background")
                # A goal evaluation uses the same bounded P2 capacity as
                # registered autonomous agent operations.
                cur.execute(
                    """SELECT pg_advisory_xact_lock(
                         hashtextextended(%s::text||':'||%s::text,41))""",
                    (actor.user_id,command.instance_id),
                )
                if count_active_background_p2(
                    cur,actor.user_id,command.instance_id,
                    selected["background_epoch"],
                )>=2:
                    raise ResourceUnavailable("Background P2 admission budget is full")
            procedure_stage=None
            if command.operation_type==PROCEDURE_AGENT_OPERATION:
                if is_background_agent_admission:
                    if selected["mode"]!="BACKGROUND":
                        raise PermissionDenied("P2 needs selected Background authority")
                    # Serialize P2 admission budgets for a selected persona.
                    # A shared selection lock alone permits multiple enqueues
                    # to both observe a free slot before either inserts.
                    cur.execute(
                        """SELECT pg_advisory_xact_lock(
                             hashtextextended(%s::text||':'||%s::text,41))""",
                        (actor.user_id,command.instance_id),
                    )
                    # Fixed epoch, immutable step consent and task-specific
                    # ALIGN-01 proof: generic trusted platform cannot forge P2.
                    if count_active_background_p2(
                        cur,actor.user_id,command.instance_id,
                        selected["background_epoch"],
                    )>=2:
                        raise ResourceUnavailable("Background P2 admission budget is full")
                elif selected["mode"]!="FOREGROUND":
                    raise PermissionDenied("new P1 AGENT work needs selected Foreground")
                procedure_stage=require_procedure_agent_gate(cur,{
                    "operation_id":command.operation_id,
                    "user_id":actor.user_id,
                    "instance_id":command.instance_id,
                    "operation_type":command.operation_type,
                    "task_id":command.task_id,
                    "input_versions":command.input_versions,
                    "selection_generation":command.expected_generation,
                    "execution_policy":command.execution_policy.value,
                    "origin":command.origin.value,
                    "priority_class":command.priority_class.value,
                    "effect_class":command.effect_class.value,
                    "background_epoch":(
                        selected["background_epoch"]
                        if is_background_agent_admission else None),
                },execution_admission=is_background_agent_admission)

            external_stage=None
            if command.operation_type in RESEARCH_OPERATIONS:
                if selected["mode"]!="FOREGROUND":
                    raise PermissionDenied("external research admission requires selected Foreground")
                from .external_research_gate import require_external_stage
                external_stage=require_external_stage(cur,{
                    "operation_id":command.operation_id,"user_id":actor.user_id,
                    "instance_id":command.instance_id,"selection_generation":command.expected_generation,
                    "operation_type":command.operation_type,"task_id":command.task_id,
                    "input_versions":command.input_versions,
                })

            # Check mutable input versions only for a NEW admission, after
            # idempotency replay and while holding the selection authority gate.
            if "persona_instance" in command.input_versions:
                cur.execute(
                    "SELECT version FROM persona_instances "
                    "WHERE user_id=%s AND id=%s FOR SHARE",
                    (actor.user_id, command.instance_id),
                )
                current_instance = cur.fetchone()
                if (current_instance is None or current_instance["version"]
                    != command.input_versions["persona_instance"]):
                    raise VersionConflict("enqueue input state version already changed")

            # A historical retry already returned above, even if its deadline
            # has now elapsed. New admissions must still have a future deadline.
            if command.deadline is not None and command.deadline <= datetime.now(timezone.utc):
                raise InvalidOperation("operation deadline has already passed")
            if (not platform and command.origin is not Origin.USER
                and not cross_origin):
                raise PermissionDenied("agent-originated operation requires a platform actor")

            # Bind ephemeral work to one Background epoch from admission.
            # An operation queued in Foreground targets only the next epoch.
            admitted_background_epoch = None
            if is_background_agent_admission or is_goal_evaluation_admission:
                admitted_background_epoch = selected["background_epoch"]
            elif command.execution_policy == Policy.BACKGROUND_EPHEMERAL:
                admitted_background_epoch = selected["background_epoch"] + (
                    0 if selected["mode"] == "BACKGROUND" else 1
                )

            for dependency_id in command.dependencies:
                cur.execute(
                    """
                    SELECT 1 FROM operations
                    WHERE operation_id=%s AND user_id=%s AND instance_id=%s
                    """,
                    (dependency_id,actor.user_id,command.instance_id),
                )
                if cur.fetchone() is None:
                    raise PermissionDenied("dependency not owned by this persona instance")
            for key,units in sorted(command.resources.items()):
                cur.execute(
                    """
                    SELECT capacity_units,p0_reserved_units
                    FROM execution_resource_pools WHERE resource_key=%s FOR SHARE
                    """,
                    (key,),
                )
                pool=cur.fetchone()
                if pool is None:
                    raise ResourceUnavailable(f"resource pool not configured: {key}")
                usable=(pool["capacity_units"] if command.priority_class == Priority.P0
                        else pool["capacity_units"]-pool["p0_reserved_units"])
                if units > usable:
                    raise ResourceUnavailable(f"request exceeds available {key} tier capacity")

            if is_background_agent_admission:
                # The producer's selection is advisory. P0 owns new P2
                # admission, after resource locks and under the late Memory
                # fence. Denial rolls back the enqueue receipt as well.
                require_execution_goal_dependencies(cur,procedure_stage)
            if external_stage is not None:
                from .external_research_gate import require_external_evidence
                require_external_evidence(cur,external_stage)

            capability_revision,underlying_revision=admission_revisions(
                cur,actor.user_id,command.instance_id,command.operation_type)
            cur.execute(
                """
                INSERT INTO operations (
                    operation_id,user_id,instance_id,operation_type,origin,
                    execution_policy,priority_class,eligible_at,deadline,
                    timeout_seconds,max_attempts,selection_generation,
                    background_epoch,effect_class,request_fingerprint,source_id,
                    idempotency_key,input_versions,concurrency_group,task_id,capability_policy_revision,underlying_capability_revision
                ) VALUES (
                    %s,%s,%s,%s,%s,%s,%s,coalesce(%s,clock_timestamp()),%s,
                    %s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s,%s,%s,%s
                )
                RETURNING *
                """,
                (
                    command.operation_id,actor.user_id,command.instance_id,
                    command.operation_type,command.origin.value,
                    command.execution_policy.value,command.priority_class.value,
                    command.eligible_at,command.deadline,command.timeout_seconds,
                    command.max_attempts,command.expected_generation,
                    admitted_background_epoch,command.effect_class.value,
                    fingerprint,actor.source_id,
                    command.idempotency_key,json.dumps(command.input_versions),
                    command.concurrency_group,command.task_id,capability_revision,underlying_revision,
                ),
            )
            operation=cur.fetchone()
            for key,units in sorted(command.resources.items()):
                cur.execute(
                    """
                    INSERT INTO operation_resource_requests(operation_id,resource_key,units)
                    VALUES (%s,%s,%s)
                    """,
                    (command.operation_id,key,units),
                )
            for cap in sorted(command.capabilities):
                cur.execute(
                    """
                    INSERT INTO operation_capabilities(operation_id,capability)
                    VALUES (%s,%s)
                    """,
                    (command.operation_id,cap),
                )
            for dependency_id in command.dependencies:
                cur.execute(
                    """
                    INSERT INTO operation_dependencies(operation_id,depends_on_id)
                    VALUES (%s,%s)
                    """,
                    (command.operation_id,dependency_id),
                )
            event_id=event_for(
                cur,operation,"operation.queued.v1",
                {"status":"QUEUED","origin":command.origin.value,
                 "execution_policy":command.execution_policy.value,
                 "background_epoch":admitted_background_epoch},
                source_id=actor.source_id,
                trust_level="TRUSTED_PLATFORM" if platform else "AUTHENTICATED_USER",
            )
            result=EnqueueResult(
                operation_id=command.operation_id,event_id=event_id,
                status=Status.QUEUED,
            )
            cur.execute(
                """
                UPDATE command_receipts
                SET event_id=%s,result_json=%s::jsonb WHERE receipt_id=%s
                """,
                (event_id,result.model_dump_json(),receipt_id),
            )
            return result


def _eligible_for_policy(cursor, operation: dict, selected: dict | None) -> bool:
    if (
        selected is None or selected["instance_id"] != operation["instance_id"]
        or selected["generation"] != operation["selection_generation"]
    ):
        return False
    if operation["execution_policy"] == Policy.FOREGROUND_ASYNC.value:
        return selected["mode"] in ("FOREGROUND","BACKGROUND")
    if selected["mode"] != "BACKGROUND":
        return False
    from .persona_role import epoch_role_current
    if not epoch_role_current(cursor,operation["user_id"],operation["instance_id"],selected["background_epoch"]):
        return False
    if operation["execution_policy"] == Policy.BACKGROUND_EPHEMERAL.value:
        return operation["background_epoch"] == selected["background_epoch"]
    if operation["execution_policy"] == Policy.BACKGROUND_RESUMABLE.value:
        # P4-04: P2 can NEVER float to an unrelated later Background epoch.
        if operation["background_epoch"] != selected["background_epoch"]:
            return False
    elif (operation["background_epoch"] is not None
          and operation["background_epoch"] != selected["background_epoch"]):
        return False
    if operation.get("operation_type")==GOAL_EVALUATION_OPERATION:
        # A goal assessment is NOT an AGENT task, and never grants tools.
        # It has its own exact staged Goal + READY epoch admission gate.
        cursor.execute(
            """SELECT 1 FROM goal_autonomy_jobs j
               JOIN background_ready_epochs ready
                 ON ready.user_id=j.user_id
                AND ready.instance_id=j.instance_id
                AND ready.background_epoch=j.background_epoch
               JOIN background_preparation_epochs epoch
                 ON epoch.user_id=j.user_id
                AND epoch.instance_id=j.instance_id
                AND epoch.background_epoch=j.background_epoch
               JOIN goal_records g ON g.goal_id=j.goal_id
                 AND g.user_id=j.user_id AND g.instance_id=j.instance_id
               WHERE j.operation_id=%s AND j.user_id=%s
                 AND j.instance_id=%s AND j.status='STAGED'
                 AND j.expected_generation=%s
                 AND j.background_epoch=%s
                 AND epoch.selection_generation=%s
                 AND epoch.status='PENDING'
                 AND epoch.preparation_stage='READY'
                 AND g.status='ACTIVE'
                 AND g.version=j.parent_version
                 AND g.created_event_id=j.parent_created_event_id""",
            (operation["operation_id"],operation["user_id"],
             operation["instance_id"],selected["generation"],
             selected["background_epoch"],selected["generation"]),
        )
        return cursor.fetchone() is not None
    # P4-03: a global epoch seal alone is insufficient. Autonomous work
    # must target an explicitly aligned task and its exact checked version.
    if (operation["task_id"] is None
        or operation["input_versions"].get("task") is None):
        return False
    cursor.execute(
        """SELECT 1 FROM background_ready_epochs ready
           JOIN background_alignment_certificates cert
             ON cert.user_id=ready.user_id
            AND cert.instance_id=ready.instance_id
            AND cert.background_epoch=ready.background_epoch
           JOIN background_preparation_epochs epoch
             ON epoch.user_id=cert.user_id
            AND epoch.instance_id=cert.instance_id
            AND epoch.background_epoch=cert.background_epoch
           JOIN background_alignment_task_checks checked
             ON checked.user_id=cert.user_id
            AND checked.instance_id=cert.instance_id
            AND checked.background_epoch=cert.background_epoch
            AND checked.task_id=%s
           JOIN goal_tasks task ON task.task_id=checked.task_id
            AND task.user_id=checked.user_id
            AND task.instance_id=checked.instance_id
           WHERE ready.user_id=%s AND ready.instance_id=%s
             AND ready.background_epoch=%s
             AND cert.selection_generation=%s
             AND epoch.selection_generation=%s
             AND epoch.status='PENDING' AND epoch.preparation_stage='READY'
             AND checked.decision='ELIGIBLE'
             AND checked.task_version=task.version
             AND checked.task_version=%s
             AND task.status='PLANNED' AND NOT task.suspended
             AND NOT EXISTS (
                 SELECT 1 FROM jsonb_each_text(checked.goal_versions)
                   AS pin(id,ver)
                 LEFT JOIN goal_records goal
                   ON goal.goal_id=pin.id::uuid
                  AND goal.user_id=checked.user_id
                  AND goal.instance_id=checked.instance_id
                 WHERE goal.goal_id IS NULL
                    OR goal.version<>pin.ver::bigint OR goal.status<>'ACTIVE'
             )
             AND EXISTS (
                 SELECT 1 FROM procedure_runs run
                 WHERE run.run_id=checked.procedure_run_id
                   AND run.user_id=checked.user_id
                   AND run.instance_id=checked.instance_id
                   AND run.version=checked.procedure_run_version
                   AND run.status='ACTIVE'
             )
           LIMIT 1""",
        (operation["task_id"],operation["user_id"],operation["instance_id"],
         selected["background_epoch"],selected["generation"],
         selected["generation"],operation["input_versions"]["task"]),
    )
    return cursor.fetchone() is not None


def claim_operation(
    connection: Connection,
    *,
    worker_id: str,
    capabilities: tuple[str,...]=(),
    lease_seconds: int=30,
    scan_limit: int=40,
    operation_types: tuple[str,...] | None=None,
) -> OperationLease | None:
    """Admission under row locks: lifecycle, deps, capabilities and resources."""
    require_idle(connection)
    if not 1 <= len(worker_id) <= 128:
        raise ValueError("worker_id must contain 1–128 characters")
    if not 1 <= lease_seconds <= 3600 or not 1 <= scan_limit <= 200:
        raise ValueError("invalid lease_seconds or scan_limit")
    if operation_types is not None and (
        not operation_types or any(not 1 <= len(t) <= 128 for t in operation_types)
    ):
        raise ValueError("invalid operation_types filter")
    allowed_types=list(operation_types) if operation_types is not None else None

    with connection.transaction():
        with connection.cursor(row_factory=dict_row) as cur:
            # scan_limit is PAGE size, not a global truncation. Older operations
            # blocked on resources or Background mode must never hide later
            # runnable work (including work for other users/worker types).
            # Keyset pagination keeps a stable priority/order cursor and avoids
            # re-reading the same ineligible prefix on every page.
            cursor_key = (None, None, None, None)
            deferred=set()
            while True:
                cur.execute(
                    """
                    WITH eligible AS (
                        SELECT o.operation_id, o.eligible_at, o.created_at,
                               CASE o.priority_class WHEN 'P0' THEN 0
                                                     WHEN 'P1' THEN 1 ELSE 2
                               END AS priority_rank
                        FROM operations o
                        WHERE o.status IN ('QUEUED','RETRY_WAIT')
                          AND (%s::text[] IS NULL OR o.operation_type=ANY(%s::text[]))
                          AND o.attempt_count < o.max_attempts
                          AND o.eligible_at <= clock_timestamp()
                          AND (o.deadline IS NULL OR o.deadline > clock_timestamp())
                          AND NOT EXISTS (
                              SELECT 1 FROM operation_capabilities required
                              WHERE required.operation_id = o.operation_id
                                AND NOT (required.capability = ANY(%s::text[]))
                          )
                          AND NOT EXISTS (
                              SELECT 1
                              FROM operation_dependencies dep
                              JOIN operations parent
                                  ON parent.operation_id = dep.depends_on_id
                              WHERE dep.operation_id = o.operation_id
                                AND parent.status <> 'COMPLETED'
                          )
                    )
                    SELECT operation_id, priority_rank, eligible_at, created_at
                    FROM eligible
                    WHERE (
                        %s::integer IS NULL OR
                        (priority_rank, eligible_at, created_at, operation_id)
                            > (%s::integer, %s::timestamptz,
                               %s::timestamptz, %s::uuid)
                    )
                    ORDER BY priority_rank, eligible_at, created_at, operation_id
                    LIMIT %s
                    """,
                    (allowed_types,allowed_types,list(capabilities),
                     cursor_key[0], *cursor_key, scan_limit),
                )
                page = cur.fetchall()
                if not page:
                    return None
                # Preserve the global FIFO keyset. A contested candidate
                # may yield its next slot to an explicitly preferred peer
                # of the same scope/class/resource. Every attempt starts
                # with a fresh savepoint; no two Operation rows are locked.
                pending=deque((candidate,None,frozenset()) for candidate in page)
                while pending:
                    candidate,displaced,attempted_peers=pending.popleft()
                    op_id = candidate["operation_id"]
                    if op_id in deferred:
                        if displaced is not None:
                            deferred.add(displaced["operation_id"])
                        continue
                    # Release skipped candidates' row, graph and Memory
                    # fences before considering a different user's work.
                    cur.execute("SAVEPOINT claim_candidate")
                    cur.execute(
                        """
                        SELECT * FROM operations
                        WHERE operation_id=%s
                          AND (%s::text[] IS NULL OR operation_type=ANY(%s::text[]))
                          AND status IN ('QUEUED','RETRY_WAIT')
                          AND attempt_count < max_attempts
                          AND eligible_at <= clock_timestamp()
                          AND (deadline IS NULL OR deadline > clock_timestamp())
                        FOR UPDATE SKIP LOCKED
                        """,
                        (op_id,allowed_types,allowed_types),
                    )
                    op=cur.fetchone()
                    if op is None:
                        cur.execute("ROLLBACK TO SAVEPOINT claim_candidate")
                        cur.execute("RELEASE SAVEPOINT claim_candidate")
                        if displaced is not None:
                            # SKIP LOCKED may mean another worker is already
                            # attempting the preferred peer. Do not steal its
                            # last slot using the fallback in this same pass.
                            cur.execute(
                                """SELECT 1 FROM operations WHERE operation_id=%s
                                   AND status IN ('QUEUED','RETRY_WAIT')
                                   AND attempt_count<max_attempts
                                   AND eligible_at<=clock_timestamp()
                                   AND (deadline IS NULL OR deadline>clock_timestamp())""",
                                (op_id,))
                            if cur.fetchone() is not None:
                                deferred.add(displaced["operation_id"])
                        continue
                    if op["task_id"] is not None and op["operation_type"] not in (PROCEDURE_AGENT_OPERATION,RESEARCH_OPERATION):
                        cur.execute("ROLLBACK TO SAVEPOINT claim_candidate")
                        cur.execute("RELEASE SAVEPOINT claim_candidate")
                        continue
                    if op["operation_type"] in (PROCEDURE_AGENT_OPERATION,*RESEARCH_OPERATIONS) and (
                        allowed_types is None or op["operation_type"] not in allowed_types
                    ):
                        cur.execute("ROLLBACK TO SAVEPOINT claim_candidate")
                        cur.execute("RELEASE SAVEPOINT claim_candidate")
                        continue
                    cur.execute(
                        "SELECT capability FROM operation_capabilities WHERE operation_id=%s",
                        (op_id,),
                    )
                    if not {r["capability"] for r in cur.fetchall()}.issubset(capabilities):
                        cur.execute("ROLLBACK TO SAVEPOINT claim_candidate")
                        cur.execute("RELEASE SAVEPOINT claim_candidate")
                        continue
                    cur.execute(
                        """
                        SELECT 1 FROM operation_dependencies dep
                        JOIN operations parent ON parent.operation_id=dep.depends_on_id
                        WHERE dep.operation_id=%s AND parent.status <> 'COMPLETED'
                        LIMIT 1
                        """,
                        (op_id,),
                    )
                    if cur.fetchone() is not None:
                        cur.execute("ROLLBACK TO SAVEPOINT claim_candidate")
                        cur.execute("RELEASE SAVEPOINT claim_candidate")
                        continue
                    cur.execute(
                        """
                        SELECT instance_id,generation,mode,background_epoch
                        FROM persona_selection WHERE user_id=%s FOR SHARE
                        """,
                        (op["user_id"],),
                    )
                    selected=cur.fetchone()
                    if not _eligible_for_policy(cur,op,selected):
                        cur.execute("ROLLBACK TO SAVEPOINT claim_candidate")
                        cur.execute("RELEASE SAVEPOINT claim_candidate")
                        continue
                    procedure_stage=None
                    if op["operation_type"]==PROCEDURE_AGENT_OPERATION:
                        try:
                            procedure_stage=require_procedure_agent_gate(
                                cur,op,execution_admission=True,
                                claim_priority=True)
                        except (PermissionDenied,VersionConflict):
                            # Stale/cancelled work cannot be claimed.
                            cur.execute("ROLLBACK TO SAVEPOINT claim_candidate")
                            cur.execute("RELEASE SAVEPOINT claim_candidate")
                            continue
                    external_stage=None
                    if op["operation_type"] in RESEARCH_OPERATIONS:
                        from .external_research_gate import require_external_stage
                        try:
                            external_stage=require_external_stage(cur,op)
                        except (PermissionDenied,VersionConflict):
                            cur.execute("ROLLBACK TO SAVEPOINT claim_candidate")
                            cur.execute("RELEASE SAVEPOINT claim_candidate")
                            continue
                    if "persona_instance" in op["input_versions"]:
                        cur.execute(
                            "SELECT version FROM persona_instances "
                            "WHERE id=%s AND user_id=%s FOR SHARE",
                            (op["instance_id"],op["user_id"]),
                        )
                        state_version=cur.fetchone()
                        if (state_version is None or
                            state_version["version"]!=op["input_versions"]["persona_instance"]):
                            cur.execute("ROLLBACK TO SAVEPOINT claim_candidate")
                            cur.execute("RELEASE SAVEPOINT claim_candidate")
                            continue
                    # Selection and input-state locks may have waited until
                    # after the admission deadline without revoking authority.
                    if op["deadline"] is not None:
                        cur.execute("SELECT clock_timestamp() AS server_now")
                        if op["deadline"] <= cur.fetchone()["server_now"]:
                            cur.execute("ROLLBACK TO SAVEPOINT claim_candidate")
                            cur.execute("RELEASE SAVEPOINT claim_candidate")
                            continue
                    cur.execute(
                        """
                        SELECT resource_key,units FROM operation_resource_requests
                        WHERE operation_id=%s ORDER BY resource_key
                        """,
                        (op_id,),
                    )
                    req=cur.fetchall()
                    if not req:
                        raise InvalidOperation("operation missing resource request")
                    pools=[]
                    allowed=True
                    for requested in req:
                        cur.execute(
                            """
                            SELECT resource_key,capacity_units,p0_reserved_units,active_units,
                                   active_non_p0_units
                            FROM execution_resource_pools
                            WHERE resource_key=%s FOR UPDATE SKIP LOCKED
                            """,
                            (requested["resource_key"],),
                        )
                        pool=cur.fetchone()
                        if pool is None:
                            allowed=False
                            break
                        # All priorities share physical capacity. Only P1/P2
                        # usage counts against the non-reserved quota.
                        # P0 activity must not consume that quota merely
                        # because it was claimed before a P1 operation.
                        if pool["active_units"]+requested["units"]>pool["capacity_units"]:
                            allowed=False
                            break
                        if (
                            op["priority_class"]!="P0"
                            and pool["active_non_p0_units"]+requested["units"]
                                >pool["capacity_units"]-pool["p0_reserved_units"]
                        ):
                            allowed=False
                            break
                        pools.append((pool,requested["units"]))
                    if not allowed:
                        cur.execute("ROLLBACK TO SAVEPOINT claim_candidate")
                        cur.execute("RELEASE SAVEPOINT claim_candidate")
                        if displaced is not None:
                            # Same one-unit resource: retry ordering on the
                            # next pass rather than bypass a transient lock.
                            deferred.add(displaced["operation_id"])
                        continue
                    # Candidate writes are also covered by its savepoint.
                    if op["concurrency_group"] is not None:
                        cur.execute(
                            """
                            INSERT INTO operation_concurrency_locks(
                                user_id,instance_id,group_key,operation_id,claim_generation
                            ) VALUES (%s,%s,%s,%s,%s)
                            ON CONFLICT DO NOTHING RETURNING operation_id
                            """,
                            (
                                op["user_id"],op["instance_id"],op["concurrency_group"],
                                op_id,op["claim_generation"]+1,
                            ),
                        )
                        if cur.fetchone() is None:
                            cur.execute("ROLLBACK TO SAVEPOINT claim_candidate")
                            cur.execute("RELEASE SAVEPOINT claim_candidate")
                            continue
                    for pool,units in pools:
                        cur.execute(
                            """
                            UPDATE execution_resource_pools
                            SET active_units=active_units+%s,
                                active_non_p0_units=active_non_p0_units+%s
                            WHERE resource_key=%s
                            """,
                            (units, units if op["priority_class"]!="P0" else 0,
                             pool["resource_key"]),
                        )
                        cur.execute(
                            """
                            INSERT INTO operation_resource_reservations(
                                operation_id,resource_key,claim_generation,units
                            ) VALUES (%s,%s,%s,%s)
                            """,
                            (op_id,pool["resource_key"],op["claim_generation"]+1,units),
                        )
                    # Resource/group locks and reservations are acquired
                    # before the late Memory fence (as at completion).
                    # Denial rolls back ALL candidate writes and locks.
                    if procedure_stage is not None:
                        try:
                            require_execution_goal_dependencies(cur,procedure_stage)
                        except (PermissionDenied,VersionConflict):
                            cur.execute("ROLLBACK TO SAVEPOINT claim_candidate")
                            cur.execute("RELEASE SAVEPOINT claim_candidate")
                            continue
                    if external_stage is not None:
                        from .external_research_gate import require_external_evidence
                        try:
                            require_external_evidence(cur,external_stage)
                        except (PermissionDenied,VersionConflict):
                            cur.execute("ROLLBACK TO SAVEPOINT claim_candidate")
                            cur.execute("RELEASE SAVEPOINT claim_candidate")
                            continue
                    # Only the registered one-unit read-only Procedure
                    # resource is in scope. Use the pre-reservation pool
                    # counts while holding the same resource row lock.
                    arbitration=None
                    if procedure_stage is not None:
                        from .operation_priority import (
                            MAX_PROMOTION_PEERS,contested_slot,preferred_peers,revalidate_promotion,
                        )
                        contested=contested_slot(op,pools)
                        if displaced is not None:
                            # Re-read the current preference and the displaced
                            # queued peer under the late fence. A vanished
                            # preference/competition is not authority to jump
                            # the FIFO queue. Fall back to the original slot.
                            try:
                                arbitration=(revalidate_promotion(cur,op,procedure_stage,displaced)
                                             if contested else None)
                            except (PermissionDenied,VersionConflict):
                                arbitration=None
                            if arbitration is None:
                                cur.execute("ROLLBACK TO SAVEPOINT claim_candidate")
                                cur.execute("RELEASE SAVEPOINT claim_candidate")
                                continue
                        elif contested:
                            try:
                                # Recompute after a failed promotion: another
                                # preference may have committed between probes.
                                peers=tuple(peer for peer in preferred_peers(cur,op,procedure_stage)
                                            if peer not in attempted_peers)
                            except (PermissionDenied,VersionConflict):
                                # A current candidate whose own source became
                                # stale under the priority fence is not a
                                # runnable FIFO fallback either.
                                cur.execute("ROLLBACK TO SAVEPOINT claim_candidate")
                                cur.execute("RELEASE SAVEPOINT claim_candidate")
                                continue
                            if peers and len(attempted_peers)>=MAX_PROMOTION_PEERS:
                                # A rapidly changing queue/preference cannot
                                # expand one arbitration without bound.
                                cur.execute("ROLLBACK TO SAVEPOINT claim_candidate")
                                cur.execute("RELEASE SAVEPOINT claim_candidate")
                                deferred.add(op_id)
                                continue
                            peers=peers[:MAX_PROMOTION_PEERS-len(attempted_peers)]
                            if peers:
                                # Undo tentative resource/group reservations
                                # and ALL candidate locks before trying peers.
                                # A stale/locked peer consumes no attempt.
                                fallback=(candidate,None,attempted_peers.union(peers))
                                original={"operation_id":op_id,"version":op["version"]}
                                cur.execute("ROLLBACK TO SAVEPOINT claim_candidate")
                                cur.execute("RELEASE SAVEPOINT claim_candidate")
                                pending.extendleft(reversed(
                                    [({"operation_id":peer},original,frozenset()) for peer in peers]
                                    +[fallback]))
                                continue
                    try:
                        require_operation_capability(cur,op)
                    except PermissionDenied:
                        cur.execute("ROLLBACK TO SAVEPOINT claim_candidate")
                        cur.execute("RELEASE SAVEPOINT claim_candidate")
                        continue
                    cur.execute(
                        """
                        UPDATE operations SET
                            status='RUNNING',worker_id=%s,
                            claim_generation=claim_generation+1,
                            attempt_count=attempt_count+1,
                            lease_until=LEAST(
                                clock_timestamp()+(%s*interval '1 second'),
                                clock_timestamp()+(timeout_seconds*interval '1 second'),
                                COALESCE(deadline,'infinity'::timestamptz)
                            ),
                            claimed_at=clock_timestamp(),
                            background_epoch=%s,
                            version=version+1,updated_at=clock_timestamp()
                        WHERE operation_id=%s
                          AND status IN ('QUEUED','RETRY_WAIT')
                          AND attempt_count < max_attempts
                          AND eligible_at <= clock_timestamp()
                          AND (deadline IS NULL OR deadline > clock_timestamp())
                        RETURNING *
                        """,
                        (
                            worker_id,lease_seconds,
                            None if op["execution_policy"]==Policy.FOREGROUND_ASYNC.value
                            else selected["background_epoch"],
                            op_id,
                        ),
                    )
                    running=cur.fetchone()
                    if running is None:
                        # Revert the claim's group and resource writes.
                        # Without this savepoint rollback, an expired claim
                        # would strand capacity despite never becoming RUNNING.
                        cur.execute("ROLLBACK TO SAVEPOINT claim_candidate")
                        cur.execute("RELEASE SAVEPOINT claim_candidate")
                        continue
                    cur.execute("RELEASE SAVEPOINT claim_candidate")
                    event_for(cur,running,"operation.claimed.v1",{
                        "worker_id":worker_id,
                        "claim_generation":running["claim_generation"],
                        "attempt_count":running["attempt_count"],
                        **({"priority_arbitration":arbitration} if arbitration else {}),
                    })
                    return OperationLease(
                        operation_id=op_id,user_id=running["user_id"],
                        instance_id=running["instance_id"],worker_id=worker_id,
                        claim_generation=running["claim_generation"],
                        selection_generation=running["selection_generation"],
                        background_epoch=running["background_epoch"],
                        attempt_count=running["attempt_count"],
                        lease_until=running["lease_until"],
                    )
                last = page[-1]
                cursor_key = (
                    last["priority_rank"], last["eligible_at"],
                    last["created_at"], last["operation_id"],
                )

