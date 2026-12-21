"""ADM-4A: bounded, scoped, read-only scheduler and lifecycle projections.

No claim, readiness evaluation, priority arbitration, or resource mutation.
Shared resource occupancy and other persona usage never leave this scope.
"""
from datetime import datetime
from typing import Literal
from uuid import UUID, NAMESPACE_URL, uuid5

from pydantic import Field

from .admin_turns import Cursor
from .admin_dispatches import DispatchObservation, observation, read_dispatch_rows
from .budget_contracts import BudgetRule, BudgetScope
from .execution_budgets import current_budget, window_projection
from .inspection import InspectionAction, _authorized_read
from .inspection_views import PageCursor, _VIEWS, _diagnostic_refs
from .model_admission import dispatch_metadata
from .model_registry_contracts import Contract
from .operation_contracts import Status, Priority, Policy, Origin, EffectClass
from .runtime import PermissionDenied
from .background_inference import stored_failure_category

ACTIVE = ("QUEUED","RUNNING","RETRY_WAIT","CANCEL_REQUESTED","SUSPEND_REQUESTED","SUSPENDED","BLOCKED","OUTCOME_UNKNOWN")
PAGE = 32


def number(value):
    return str(value) if value is not None else None


def stringify(row, keys):
    return {k:number(v) if k in keys else v for k,v in row.items()}


def _read(connection, token, instance_id, query):
    def bounded(cur, identity):
        cur.execute("SET LOCAL statement_timeout='5s'")
        cur.execute("SET LOCAL lock_timeout='2s'")
        cur.execute("SELECT clock_timestamp() AS now")
        return query(cur, identity, cur.fetchone()["now"])
    return _authorized_read(connection,token,instance_id,InspectionAction.READ_METADATA,
                            bounded,live_bound_consent=True)


class QueueRequest(Contract):
    kind: Literal["OPERATIONS","TASKS"] = "OPERATIONS"
    history: bool = Field(default=False,strict=True)
    before: Cursor | None = None


class Operation(Contract):
    operation_id: UUID
    task_id: UUID | None
    status: Status
    version: str
    origin: Origin
    execution_policy: Policy
    priority_class: Priority
    selection_generation: str
    background_epoch: str | None
    claim_generation: str
    attempt_count: int
    max_attempts: int
    eligible_at: datetime
    deadline: datetime | None
    claimed_at: datetime | None
    lease_until: datetime | None
    effect_class: EffectClass
    effect_status: str
    has_checkpoint: bool
    has_result: bool
    has_error: bool
    created_at: datetime
    updated_at: datetime


OP_NUMBERS={"version","selection_generation","background_epoch","claim_generation"}


class Task(Contract):
    task_id: UUID
    goal_id: UUID
    status: str
    version: str
    executor: str
    suspended: bool
    exclusive_only: bool
    preferred_over_task_id: UUID | None
    run_after_task_id: UUID | None
    deadline: datetime | None
    updated_at: datetime


class QueuePage(Contract):
    instance_id: UUID
    observed_at: datetime
    kind: Literal["OPERATIONS","TASKS"]
    history: bool
    operations: list[Operation] = Field(max_length=32)
    tasks: list[Task] = Field(max_length=32)
    next_before: Cursor | None
    truncated: bool


def read_queue(connection,token,instance_id,request:QueueRequest):
    before=PageCursor(request.before.at,request.before.id) if request.before else None
    def query(cur,identity,now):
        spec=_VIEWS["operations" if request.kind=="OPERATIONS" else "tasks"]
        # Task state is not a scheduler operation. Its confirmed/verified/cancelled
        # records are historical; other owner states remain visible.
        predicate=("status=ANY(%s::text[])" if request.kind=="OPERATIONS"
                   else "status IN ('USER_CONFIRMED','AGENT_VERIFIED','CANCELLED')")
        statuses=(list(ACTIVE),) if request.kind=="OPERATIONS" else ()
        if request.history==(request.kind=="OPERATIONS"):
            predicate="NOT ("+predicate+")"
        cur.execute(f"""SELECT {spec.columns} FROM {spec.table}
            WHERE user_id=%s AND instance_id=%s AND ({predicate})
            AND (%s::timestamptz IS NULL OR ({spec.at},{spec.id})<(%s,%s))
            ORDER BY {spec.at} DESC,{spec.id} DESC LIMIT 33""",
            (identity.user_id,identity.instance_id,*statuses,
             before.at if before else None,before.at if before else None,before.id if before else None))
        rows=cur.fetchall()
        cursor=Cursor(at=rows[31][spec.at],id=rows[31][spec.id]) if len(rows)>PAGE else None
        return QueuePage(instance_id=identity.instance_id,observed_at=now,kind=request.kind,
            history=request.history,operations=[Operation(**stringify(r,OP_NUMBERS)) for r in rows[:PAGE]]
                if request.kind=="OPERATIONS" else [],
            tasks=[Task(**stringify(r,{"version"})) for r in rows[:PAGE]] if request.kind=="TASKS" else [],
            next_before=cursor,truncated=cursor is not None)
    return _read(connection,token,instance_id,query)


class Dependency(Contract):
    depends_on_id: UUID
    status: Status
    version: str


class Reservation(Contract):
    resource_key: str = Field(max_length=128)
    requested_units: int | None
    reserved_units: int | None
    claim_generation: str | None
    capacity_units: int
    p0_reserved_units: int


class OperationEvent(Contract):
    event_id: UUID
    event_type: str
    stream_sequence: str
    recorded_at: datetime
    claim_generation: str | None
    attempt_count: str | None
    outbox_id: UUID | None
    dispatched_at: datetime | None
    failure_category: str | None = None


class Diagnostic(Contract):
    record_id: UUID
    trace_id: UUID
    recorded_at: datetime
    code: str
    domain: str
    outcome: str
    reason: str
    duration_ms: str | None
    attempt: int | None


class Checkpoint(Contract):
    claim_generation: str
    task_id: UUID
    run_id: UUID
    task_version: str
    run_version: str
    step_version: str
    selection_generation: str
    background_epoch: str | None
    boundary: str
    created_at: datetime


class Authorization(Contract):
    run_id: UUID
    task_id: UUID
    state: str
    selection_generation: str
    approved_background_epoch: str | None
    authorization_event_id: UUID
    result_event_id: UUID | None
    created_at: datetime


class OperationDetail(Contract):
    instance_id: UUID
    observed_at: datetime
    operation: Operation
    failure_category: str | None = None
    dependencies: list[Dependency] = Field(max_length=200)
    dependencies_truncated: bool
    resources: list[Reservation] = Field(max_length=64)
    resources_truncated: bool
    events: list[OperationEvent] = Field(max_length=100)
    events_truncated: bool
    diagnostics: list[Diagnostic] = Field(max_length=100)
    diagnostics_truncated: bool
    checkpoints: list[Checkpoint] = Field(max_length=32)
    checkpoints_truncated: bool
    authorization: Authorization | None
    model_dispatches: list[DispatchObservation] = Field(max_length=32)
    model_dispatches_truncated: bool


def _integer_field(value):
    # Existing owner payloads are not returned; only these exact numeric
    # claim fields are projected. Malformed/legacy values remain missing.
    return str(value) if type(value) is int and 0<=value<=2**63-1 else None


def read_operation(connection,token,instance_id,operation_id,*,configuration_user_id=None):
    if type(operation_id) is not UUID:
        raise ValueError("invalid operation ID")
    def query(cur,identity,now):
        scope=(identity.user_id,identity.instance_id)
        cur.execute(f"""SELECT {_VIEWS["operations"].columns},operation_type,last_error FROM operations
            WHERE user_id=%s AND instance_id=%s AND operation_id=%s""",(*scope,operation_id))
        row=cur.fetchone()
        if row is None:
            raise PermissionDenied("operation unavailable")
        operation_type=row.pop("operation_type")
        failure_category=stored_failure_category(operation_type,row.pop("last_error"))
        op=Operation(**stringify(row,OP_NUMBERS))
        cur.execute("""SELECT d.depends_on_id,o.status,o.version FROM operation_dependencies d
            JOIN operations o ON o.operation_id=d.depends_on_id
            WHERE d.operation_id=%s AND o.user_id=%s AND o.instance_id=%s
            ORDER BY d.depends_on_id LIMIT 201""",(operation_id,*scope))
        deps=cur.fetchall()
        # Unknown external outcomes may retain reservations after the
        # worker lease disappears. Observe the actual reservation rows.
        cur.execute("""SELECT p.resource_key,req.units AS requested_units,res.units AS reserved_units,
            res.claim_generation,p.capacity_units,p.p0_reserved_units
            FROM execution_resource_pools p
            LEFT JOIN operation_resource_requests req ON req.resource_key=p.resource_key AND req.operation_id=%s
            LEFT JOIN operation_resource_reservations res ON res.resource_key=p.resource_key AND res.operation_id=%s
            WHERE req.operation_id IS NOT NULL OR res.operation_id IS NOT NULL
            ORDER BY p.resource_key LIMIT 65""",(operation_id,operation_id))
        resources=cur.fetchall()
        stream=uuid5(NAMESPACE_URL,f"persona-agent/operation/{operation_id}")
        cur.execute("""SELECT e.event_id,e.event_type,e.stream_sequence,e.recorded_at,
            CASE WHEN e.event_type='operation.claimed.v1' THEN e.payload->'claim_generation' END AS claim_generation,
            CASE WHEN e.event_type='operation.claimed.v1' THEN e.payload->'attempt_count' END AS attempt_count,
            CASE WHEN e.event_type IN ('operation.retry_wait.v1','operation.failed.v1','operation.blocked.v1')
                THEN e.payload->>'reason' END AS private_reason,
            o.outbox_id,o.dispatched_at
            FROM events e LEFT JOIN outbox o ON o.event_id=e.event_id
            WHERE e.user_id=%s AND e.instance_id=%s AND e.stream_id=%s
            ORDER BY e.stream_sequence DESC LIMIT 101""",(*scope,stream))
        events=cur.fetchall()
        diag=_diagnostic_refs(cur,identity,operation_id=operation_id,limit=100)
        cur.execute("""SELECT claim_generation,task_id,run_id,task_version,run_version,step_version,
            selection_generation,background_epoch,boundary,created_at FROM procedure_agent_checkpoints
            WHERE user_id=%s AND instance_id=%s AND operation_id=%s ORDER BY claim_generation DESC LIMIT 33""",
            (*scope,operation_id))
        checkpoints=cur.fetchall()
        cur.execute("""SELECT run_id,task_id,state,selection_generation,approved_background_epoch,
            authorization_event_id,result_event_id,created_at FROM procedure_agent_operation_authorizations
            WHERE user_id=%s AND instance_id=%s AND operation_id=%s""",(*scope,operation_id))
        auth=cur.fetchone()
        dispatches=read_dispatch_rows(cur,*scope,operation_id=operation_id)
        return OperationDetail(instance_id=scope[1],observed_at=now,operation=op,
            failure_category=failure_category,
            dependencies=[Dependency(**stringify(r,{"version"})) for r in deps[:200]],dependencies_truncated=len(deps)>200,
            resources=[Reservation(**stringify(r,{"claim_generation"})) for r in resources[:64]],resources_truncated=len(resources)>64,
            events=[OperationEvent(**{**stringify({k:v for k,v in r.items() if k!="private_reason"},{"stream_sequence"}),
                "claim_generation":_integer_field(r["claim_generation"]),
                "attempt_count":_integer_field(r["attempt_count"]),
                "failure_category":stored_failure_category(operation_type,r["private_reason"])}) for r in reversed(events[:100])],events_truncated=len(events)>100,
            diagnostics=[Diagnostic(**{k:number(r[k]) if k=="duration_ms" else r[k]
                for k in Diagnostic.model_fields}) for r in diag["records"]],diagnostics_truncated=diag["truncated"],
            checkpoints=[Checkpoint(**stringify(r,{"claim_generation","task_version","run_version","step_version",
                "selection_generation","background_epoch"})) for r in checkpoints[:32]],checkpoints_truncated=len(checkpoints)>32,
            authorization=Authorization(**stringify(auth,{"selection_generation","approved_background_epoch"})) if auth else None,
            model_dispatches=[observation(r,include_model_configuration=configuration_user_id==scope[0]) for r in dispatches[:32]],model_dispatches_truncated=len(dispatches)>32)
    return _read(connection,token,instance_id,query)


class Selection(Contract):
    mode: Literal["FOREGROUND","BACKGROUND","INACTIVE"]
    generation: str | None
    background_epoch: str | None
    presence_revision: str | None


class Transition(Contract):
    event_id: UUID
    event_type: str
    recorded_at: datetime
    mode: Literal["FOREGROUND","BACKGROUND","INACTIVE"] | None
    previous_mode: Literal["FOREGROUND","BACKGROUND"] | None
    generation: str | None
    background_epoch: str | None
    presence_revision: str | None
    reason: Literal["IDLE_TIMEOUT","EXPLICIT_DEPARTURE","CONNECTION_CLOSED"] | None


class Epoch(Contract):
    background_epoch: str
    selection_generation: str
    presence_revision: str
    status: str
    preparation_stage: str
    preparation_updated_at: datetime
    captured_conversation_count: int
    alignment_scanned_count: str
    created_at: datetime
    superseded_at: datetime | None
    certified_at: datetime | None
    checked_tasks: str | None
    eligible_tasks: str | None
    blocked_tasks: str | None
    review_tasks: str | None
    ready_at: datetime | None
    selected_epoch_matches: bool


class Pool(Contract):
    resource_key: str = Field(max_length=128)
    capacity_units: int
    p0_reserved_units: int
    instance_reserved_units: str
    instance_non_p0_reserved_units: str


class Overview(Contract):
    instance_id: UUID
    observed_at: datetime
    selection: Selection
    transitions: list[Transition] = Field(max_length=32)
    transitions_truncated: bool
    epochs: list[Epoch] = Field(max_length=20)
    epochs_truncated: bool
    pools: list[Pool] = Field(max_length=32)
    pools_truncated: bool


def _mode(value, allowed):
    return value if isinstance(value,str) and value in allowed else None


def read_overview(connection,token,instance_id):
    def query(cur,identity,now):
        scope=(identity.user_id,identity.instance_id)
        cur.execute("""SELECT coalesce(s.mode,'INACTIVE') AS mode,s.generation,s.background_epoch,s.presence_revision
            FROM persona_instances i LEFT JOIN persona_selection s ON s.user_id=i.user_id AND s.instance_id=i.id
            WHERE i.user_id=%s AND i.id=%s""",scope)
        row=cur.fetchone()
        if row is None:
            raise PermissionDenied("instance unavailable")
        selection=Selection(**stringify(row,{"generation","background_epoch","presence_revision"}))
        # Switch events are stored on the destination. Read only the
        # outgoing transition referring to this instance, never the sibling
        # identity, new generation, epoch or presence of that destination.
        cur.execute("""SELECT event_id,event_type,recorded_at,instance_id=%s AS target,
            payload->'mode' AS mode,payload->'previous_mode' AS previous_mode,
            payload->'generation' AS generation,payload->'previous_generation' AS previous_generation,
            payload->'background_epoch' AS background_epoch,payload->'presence_revision' AS presence_revision,
            payload->'reason' AS reason
            FROM events WHERE user_id=%s AND
            ((instance_id=%s AND event_type IN ('persona.selection.changed.v1','persona.mode.changed.v1','persona.presence.observed.v1'))
            OR (event_type='persona.selection.changed.v1' AND payload->>'previous_instance_id'=%s))
            ORDER BY recorded_at DESC,event_id DESC LIMIT 33""",(scope[1],*scope,str(scope[1])))
        transitions=cur.fetchall()
        modes=("FOREGROUND","BACKGROUND")
        events=[Transition(event_id=r["event_id"],event_type=r["event_type"],recorded_at=r["recorded_at"],
            mode=_mode(r["mode"],modes) if r["target"] else "INACTIVE",
            previous_mode=_mode(r["previous_mode"],modes) if r["target"] else None,
            generation=_integer_field(r["generation"] if r["target"] else r["previous_generation"]),
            background_epoch=_integer_field(r["background_epoch"]) if r["target"] else None,
            presence_revision=_integer_field(r["presence_revision"]) if r["target"] else None,
            reason=_mode(r["reason"],("IDLE_TIMEOUT","EXPLICIT_DEPARTURE","CONNECTION_CLOSED")) if r["target"] else None)
            for r in transitions[:32]]
        cur.execute("""SELECT p.background_epoch,p.selection_generation,p.presence_revision,p.status,
            p.preparation_stage,p.preparation_updated_at,p.captured_conversation_count,p.alignment_scanned_count,
            p.created_at,p.superseded_at,c.certified_at,c.checked_tasks,c.eligible_tasks,c.blocked_tasks,c.review_tasks,
            r.ready_at,coalesce(s.mode='BACKGROUND' AND s.background_epoch=p.background_epoch
                AND s.generation=p.selection_generation,false) AS selected_epoch_matches
            FROM background_preparation_epochs p
            LEFT JOIN background_alignment_certificates c USING(user_id,instance_id,background_epoch)
            LEFT JOIN background_ready_epochs r USING(user_id,instance_id,background_epoch)
            LEFT JOIN persona_selection s ON s.user_id=p.user_id AND s.instance_id=p.instance_id
            WHERE p.user_id=%s AND p.instance_id=%s ORDER BY p.background_epoch DESC LIMIT 21""",scope)
        epochs=cur.fetchall()
        # Only pools with requests/reservations in this instance. Capacity
        # and P0 reserve are configuration, not global utilization. Never
        # subtract local occupancy and call it available shared capacity.
        cur.execute("""WITH local AS (
            SELECT r.resource_key,sum(r.units) AS reserved,
                sum(r.units) FILTER (WHERE o.priority_class<>'P0') AS non_p0
            FROM operation_resource_reservations r JOIN operations o USING(operation_id)
            WHERE o.user_id=%s AND o.instance_id=%s GROUP BY r.resource_key)
            SELECT p.resource_key,p.capacity_units,p.p0_reserved_units,
                coalesce(local.reserved,0) AS instance_reserved_units,
                coalesce(local.non_p0,0) AS instance_non_p0_reserved_units
            FROM execution_resource_pools p LEFT JOIN local USING(resource_key)
            WHERE local.resource_key IS NOT NULL OR EXISTS(
                SELECT 1 FROM operation_resource_requests r JOIN operations o USING(operation_id)
                WHERE r.resource_key=p.resource_key AND o.user_id=%s AND o.instance_id=%s)
            ORDER BY p.resource_key LIMIT 33""",(*scope,*scope))
        pools=cur.fetchall()
        return Overview(instance_id=scope[1],observed_at=now,selection=selection,
            transitions=events,transitions_truncated=len(transitions)>32,
            epochs=[Epoch(**stringify(r,{"background_epoch","selection_generation","presence_revision",
                "alignment_scanned_count","checked_tasks","eligible_tasks","blocked_tasks","review_tasks"})) for r in epochs[:20]],
            epochs_truncated=len(epochs)>20,
            pools=[Pool(**stringify(r,{"instance_reserved_units","instance_non_p0_reserved_units"})) for r in pools[:32]],
            pools_truncated=len(pools)>32)
    return _read(connection,token,instance_id,query)


class BudgetRequest(Contract):
    offset: int = Field(default=0,ge=0,le=128,strict=True)
    expected_revision: str | None = Field(default=None,pattern=r"^(0|[1-9][0-9]{0,18})$")


class BudgetWindow(Contract):
    rule: BudgetRule
    window_start: datetime
    window_end: datetime
    scope_complete: bool
    accounted_unknown: bool
    totals: dict[str,str | None]
    hard_remaining: str | None
    non_p0_remaining: str | None
    soft_exceeded: bool | None


class DispatchUsage(Contract):
    dispatch_id: UUID
    source_kind: str
    source_id: UUID
    workload: str | None
    profile_id: UUID | None
    priority_class: str | None
    status: str
    reason: str
    created_at: datetime
    finished_at: datetime | None
    budget_policy_revision: str | None
    input_bound_kind: str | None
    input_tokens_reserved: str | None
    output_tokens_reserved: str | None
    input_tokens_reported: str | None
    output_tokens_reported: str | None
    invocation_duration_ms: str | None
    soft_limit_findings: int


class Budgets(Contract):
    instance_id: UUID
    observed_at: datetime
    budget_revision: str
    windows: list[BudgetWindow] = Field(max_length=16)
    next_offset: int | None
    revision_changed: bool
    dispatches: list[DispatchUsage] = Field(max_length=32)
    dispatches_truncated: bool


def read_budgets(connection,token,instance_id,request:BudgetRequest):
    def query(cur,identity,now):
        uid,iid=identity.user_id,identity.instance_id
        snapshot=current_budget(cur,uid)
        revision=str(snapshot.revision)
        changed=request.expected_revision is not None and revision!=request.expected_revision
        if request.offset and request.expected_revision is None:
            raise ValueError("budget revision required for continuation")
        # Existing owner filters: never reveal sibling-instance rules or
        # operations. Shared windows contain only this instance's totals.
        scoped=[]
        for rule in snapshot.spec.rules:
            if rule.scope is BudgetScope.INSTANCE and rule.target_id!=iid:
                continue
            if rule.scope is BudgetScope.OPERATION:
                cur.execute("SELECT 1 FROM operations WHERE user_id=%s AND instance_id=%s AND operation_id=%s",
                            (uid,iid,rule.target_id))
                if cur.fetchone() is None:
                    continue
            scoped.append(rule)
        offset=0 if changed else request.offset
        windows=[]
        for rule in scoped[offset:offset+16]:
            p=window_projection(cur,uid,rule,now,instance_id=iid,
                scope_complete=rule.scope in (BudgetScope.INSTANCE,BudgetScope.OPERATION))
            windows.append(BudgetWindow(rule=rule,window_start=p["window_start"],window_end=p["window_end"],
                scope_complete=p["scope_complete"],accounted_unknown=p["accounted_unknown"],
                totals={k:number(v) for k,v in p["totals"].items()},hard_remaining=number(p["hard_remaining"]),
                non_p0_remaining=number(p["non_p0_remaining"]),soft_exceeded=p["soft_exceeded"]))
        d=dispatch_metadata(cur,uid,iid)
        keys={"budget_policy_revision","input_tokens_reserved","output_tokens_reserved","input_tokens_reported",
              "output_tokens_reported","invocation_duration_ms"}
        return Budgets(instance_id=iid,observed_at=now,budget_revision=revision,windows=windows,
            next_offset=offset+16 if len(scoped)>offset+16 else None,revision_changed=changed,
            dispatches=[DispatchUsage(**{k:number(r[k]) if k in keys else r[k] for k in DispatchUsage.model_fields
                if k!="soft_limit_findings"},soft_limit_findings=len(r["budget_findings"])) for r in d["records"]],
            dispatches_truncated=d["truncated"])
    return _read(connection,token,instance_id,query)


class AlignmentRequest(Contract):
    epoch: str = Field(pattern=r"^[1-9][0-9]{0,18}$")
    after_task: UUID | None = None


class AlignmentCheck(Contract):
    task_id: UUID
    task_version: str
    goal_id: UUID
    procedure_run_id: UUID | None
    procedure_run_version: str | None
    decision: str
    reason: str
    priority_rank: int
    verified_at: datetime
    observed_task_version: str | None
    observed_run_version: str | None
    task_version_matches: bool | None
    run_version_matches: bool | None
    recorded_goal_versions_match: bool
    dependency_pins_recorded: bool


class CriticalUpdate(Contract):
    conversation_id: UUID
    source_turn_id: UUID
    source_sequence: str
    domain: str
    status: str
    decided_at: datetime | None
    created_at: datetime


class PreparationRange(Contract):
    conversation_id: UUID
    target_sequence: str
    summary_watermark: str
    cognitive_watermark: str
    critical_committed_watermark: str
    critical_scan_sequence: str


class StageEvent(Contract):
    event_id: UUID
    stream_sequence: str
    recorded_at: datetime
    previous_stage: str | None
    stage: str | None
    reason: str | None


class Alignment(Contract):
    instance_id: UUID
    observed_at: datetime
    background_epoch: str
    checks: list[AlignmentCheck] = Field(max_length=32)
    next_after_task: UUID | None
    truncated: bool
    critical: list[CriticalUpdate] = Field(max_length=20)
    critical_truncated: bool
    conversations: list[PreparationRange] = Field(max_length=32)
    conversations_truncated: bool
    stages: list[StageEvent] = Field(max_length=32)
    stages_truncated: bool
    execution_authorized: Literal[False] = False


def read_alignment(connection,token,instance_id,request:AlignmentRequest):
    epoch=int(request.epoch)
    if epoch>2**63-1:
        raise ValueError("invalid epoch")
    from .subsystem_inspection import _alignment_projection
    from .memory_read_policy import capture_historical_read_fence, require_historical_read_fence
    from .conversation_contracts import StaleConversation
    from .runtime import VersionConflict

    def query(cur,identity,now):
        scope=(identity.user_id,identity.instance_id,epoch)
        try:
            fence=capture_historical_read_fence(cur,*scope[:2])
            p=_alignment_projection(cur,identity,epoch,PAGE,request.after_task)
            cur.execute("""SELECT b.conversation_id,b.target_sequence,b.critical_scan_sequence,
                c.summary_watermark,c.cognitive_watermark,c.critical_committed_watermark
                FROM background_preparation_conversations b JOIN conversations c
                ON c.user_id=b.user_id AND c.instance_id=b.instance_id AND c.conversation_id=b.conversation_id
                WHERE b.user_id=%s AND b.instance_id=%s AND b.background_epoch=%s
                ORDER BY b.conversation_id LIMIT 33""",scope)
            ranges=cur.fetchall()
            cur.execute("""SELECT event_id,stream_sequence,recorded_at,payload->'previous_stage' AS previous_stage,
                payload->'stage' AS stage,payload->'reason' AS reason
                FROM events WHERE user_id=%s AND instance_id=%s
                AND event_type='background.preparation.stage_changed.v1' AND stream_id=%s
                AND payload->>'background_epoch'=%s
                ORDER BY stream_sequence DESC LIMIT 33""",(*scope[:2],
                    uuid5(NAMESPACE_URL,f"persona-agent/background-preparation/{scope[1]}"),str(epoch)))
            stage_rows=cur.fetchall()
            require_historical_read_fence(cur,*scope[:2],fence)
        except (StaleConversation,VersionConflict):
            raise PermissionDenied("alignment evidence changed") from None
        stages=("SUMMARIZE","EVALUATE","CRITICAL_PENDING","ALIGNMENT_PENDING","READY","BLOCKED")
        # Only known coordinator-generated reasons; never expose arbitrary
        # exception text, owner_ref, or the complete event payload.
        reasons={"PERSONA_ROLE_REVISION_RETIRED","SOURCE_UNVERIFIED","CRITICAL_UNRESOLVED","frozen critical input range has missing turns",
            "incomplete frozen conversation snapshot",
            *(f"{stage}: {status} operation" for stage in ("SUMMARIZE","EVALUATE")
                for status in ("FAILED","CANCELLED","BLOCKED","OUTCOME_UNKNOWN"))}
        return Alignment(instance_id=scope[1],observed_at=now,background_epoch=str(epoch),
            checks=[AlignmentCheck(**stringify(r,{"task_version","procedure_run_version",
                "observed_task_version","observed_run_version"})) for r in p["records"]],
            next_after_task=p["next_after_task"],truncated=p["truncated"],
            critical=[CriticalUpdate(**{k:number(r[k]) if k=="source_sequence" else r[k]
                for k in CriticalUpdate.model_fields}) for r in p["critical_updates"]],
            critical_truncated=p["critical_truncated"],
            conversations=[PreparationRange(**stringify(r,{"target_sequence","critical_scan_sequence",
                "summary_watermark","cognitive_watermark","critical_committed_watermark"})) for r in ranges[:32]],
            conversations_truncated=len(ranges)>32,
            stages=[StageEvent(event_id=r["event_id"],stream_sequence=str(r["stream_sequence"]),recorded_at=r["recorded_at"],
                previous_stage=_mode(r["previous_stage"],stages),stage=_mode(r["stage"],stages),
                reason=_mode(r["reason"],reasons)) for r in reversed(stage_rows[:32])],
            stages_truncated=len(stage_rows)>32)
    return _read(connection,token,instance_id,query)
