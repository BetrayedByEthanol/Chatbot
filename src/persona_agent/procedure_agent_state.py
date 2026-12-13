"""P3-04: approved AGENT steps through the existing P0 operation scheduler.

Scope: registered, deterministic READ_ONLY text.statistics.v1 only.
No generic tool runner, self-granted capabilities, external effects, or Task
completion. Persist approval BEFORE enqueue; P0 rechecks authority on enqueue,
claim and completion; reconciliation fences accepted step evidence.
"""
import json
from time import monotonic_ns
from uuid import UUID, uuid4

from psycopg import Connection,Error
from psycopg.rows import dict_row

from .contracts import TrustedActor
from .lifecycle import TrustedPlatformActor
from .operation_contracts import (
    EffectClass, EnqueueOperation, Origin, Policy, Priority,
    require_claim, require_current_authority, require_idle, StaleOperation,
)
from .operation_scheduler import claim_operation, enqueue_operation
from .operation_control import (
    complete_operation, fail_operation, request_background_suspension,
    acknowledge_suspend, acknowledge_cancel,
)
from .procedure_agent_contracts import (
    AgentStepAuthorizationResult, AgentStepReconcileResult,
    AuthorizeAgentStepCommand, AuthorizeBackgroundAgentStepCommand,
    RenewBackgroundAgentStepCommand,RetryBlockedBackgroundAgentStepCommand,
)
from .procedure_agent_gate import (
    require_procedure_agent_gate,require_agent_evidence_current,prerequisite_snapshot,
    require_execution_goal_dependencies,
)
from .procedure_run_state import _run, _step
from .procedure_state import _command, _command_in_transaction, _publish
from .runtime import PermissionDenied, StaleSelection, VersionConflict
from .task_state import _graph_read_lock
from .tool_contracts import (
    PROCEDURE_AGENT_OPERATION, RESOURCE_KEY, SLOW_TOOL,
)
from .tool_gateway import analyze_text
from .worker_diagnostics import observe_attempt
from .diagnostics import DiagnosticCode,DiagnosticDomain,DiagnosticOutcome,DiagnosticReason,ProcessingDecision,Severity


def _result_ref(operation_id: UUID, claim_generation: int) -> str:
    return f"procedure-result:{operation_id}:{claim_generation}"


def authorize_agent_step(connection: Connection, actor: TrustedActor,
                         command: AuthorizeAgentStepCommand
                         ) -> AgentStepAuthorizationResult:
    """Create exact, approved stage; do not enqueue until separately committed."""
    renewal=type(command) is RenewBackgroundAgentStepCommand
    retry=type(command) is RetryBlockedBackgroundAgentStepCommand
    background=type(command) in (
        AuthorizeBackgroundAgentStepCommand,RenewBackgroundAgentStepCommand,
        RetryBlockedBackgroundAgentStepCommand,
    )
    if type(command) not in (
        AuthorizeAgentStepCommand,AuthorizeBackgroundAgentStepCommand,
        RenewBackgroundAgentStepCommand,RetryBlockedBackgroundAgentStepCommand,
    ):
        raise PermissionDenied("unsupported step authorization command")
    if type(actor) is not TrustedActor:
        raise PermissionDenied("authenticated user required")
    app=actor.application_session_id is not None
    if app and not (renewal or retry):
        raise PermissionDenied("application session may only request exact specialized renewal")
    if (renewal and command.operation_id==command.resume_from_operation_id
            or retry and command.operation_id==command.retry_from_operation_id):
        raise PermissionDenied("specialized retry requires a new operation")
    def apply(cur,receipt):
        if background:
            cur.execute(
                """SELECT background_epoch,mode,generation FROM persona_selection
                   WHERE user_id=%s AND instance_id=%s FOR SHARE""",
                (actor.user_id,command.instance_id),
            )
            selected=cur.fetchone()
            if (selected is None or selected["mode"]!="FOREGROUND"
                or selected["generation"]!=command.expected_generation
                or selected["background_epoch"]+1!=command.expected_background_epoch):
                raise StaleSelection("Background permission is only valid for the next epoch")
        # All admission paths acquire stage -> graph -> run/step. In
        # particular, do not lock run and then wait on a staging row:
        # P0 enqueue/claim already locks the stage before the run.
        cur.execute(
            """SELECT operation_id,approved_background_epoch,run_version,step_version,task_version,max_words
               FROM procedure_agent_operation_authorizations
               WHERE run_id=%s AND step_id=%s AND user_id=%s AND instance_id=%s AND state='AUTHORIZED'
               FOR UPDATE""",
            (command.run_id,command.step_id,actor.user_id,command.instance_id),
        )
        pending=cur.fetchone()
        _graph_read_lock(cur,actor,command.instance_id)
        run=_run(cur,actor,command.instance_id,command.run_id)
        if run["status"]!="ACTIVE" or run["version"]!=command.expected_run_version:
            raise VersionConflict("run not active or expected revision stale")
        if run["task_id"] is None:
            raise PermissionDenied("AGENT step requires a task-bound procedure run")
        step=_step(cur,command.run_id,command.step_id)
        if (step["version"]!=command.expected_step_version
            or step["executor"]!="AGENT" or step["capability"]!=SLOW_TOOL):
            raise PermissionDenied("procedure step lacks the registered read-only capability")
        if pending is not None:
            cur.execute(
                "SELECT * FROM operations WHERE operation_id=%s FOR SHARE",
                (pending["operation_id"],),
            )
            old_operation=cur.fetchone()
            if renewal:
                if (pending["operation_id"]!=command.resume_from_operation_id
                    or old_operation is None):
                    raise VersionConflict("renewal must supersede the exact suspended grant")
                # All owner validation and the source checkpoint check occur
                # under this single approval transaction, before supersession.
                from .procedure_agent_checkpoint import require_renewable_source
                require_renewable_source(cur,actor,old_operation,command)
            if retry:
                if (old_operation is None or pending["operation_id"]!=command.retry_from_operation_id
                    or old_operation["version"]!=command.expected_source_version
                    or old_operation["user_id"]!=actor.user_id
                    or old_operation["instance_id"]!=command.instance_id
                    or old_operation["selection_generation"]!=command.expected_generation
                    or old_operation["operation_type"]!=PROCEDURE_AGENT_OPERATION
                    or old_operation["origin"]!="GOAL" or old_operation["priority_class"]!="P2"
                    or old_operation["execution_policy"]!="BACKGROUND_RESUMABLE"
                    or old_operation["status"]!="BLOCKED" or old_operation["effect_class"]!="READ_ONLY"
                    or old_operation["effect_status"]!="PREPARED" or old_operation["checkpoint_ref"] is not None
                    or old_operation["result_ref"] is not None or old_operation["background_epoch"] is None
                    or pending["approved_background_epoch"]!=old_operation["background_epoch"]
                    or old_operation["background_epoch"]>=command.expected_background_epoch
                    or old_operation["task_id"]!=run["task_id"]
                    or (pending["run_version"],pending["step_version"],pending["task_version"],pending["max_words"])
                       !=(command.expected_run_version,command.expected_step_version,command.expected_task_version,command.max_words)
                    or old_operation["input_versions"]!={"task":command.expected_task_version,
                        "procedure_run":command.expected_run_version,"procedure_step":command.expected_step_version}):
                    raise VersionConflict("exact blocked read-only source changed")
            if app and (renewal or retry):
                cur.execute("""SELECT 1 FROM conversation_turns WHERE conversation_id=%s AND turn_id=%s
                               AND user_id=%s AND instance_id=%s AND created_at>=%s""",
                            (command.conversation_id,command.evidence_turn_id,actor.user_id,
                             command.instance_id,old_operation["updated_at"]))
                if cur.fetchone() is None:
                    raise PermissionDenied("retry requires fresh user evidence after safe stop")
            if old_operation is not None and not (
                (background and not renewal
                 and pending["approved_background_epoch"] is not None
                 and old_operation["status"]=="BLOCKED")
                or (renewal and old_operation["status"]=="SUSPENDED")
            ):
                raise VersionConflict(
                    "step has an admitted operation; cancel/reconcile it before replacing"
                )
            # A P0-blocked, never-executed Background operation can be
            # replaced only through NEW authenticated user source/approval.
            # Completed results must be reconciled instead of overwritten.
            # Stage-before-enqueue may crash or encounter a newly revoked
            # Task/Run authorization. A NEW separately approved user command
            # may supersede its orphaned, nonexecutable stage atomically.
            superseded=_publish(
                cur,actor,command.instance_id,"procedure.agent.stage_superseded.v1",{
                    "prior_operation_id":str(pending["operation_id"]),
                    "new_operation_id":str(command.operation_id),
                    "run_id":str(command.run_id),"step_id":command.step_id,
                },receipt,
            )
            cur.execute(
                """UPDATE procedure_agent_operation_authorizations
                   SET state='INVALIDATED',result_event_id=%s
                   WHERE operation_id=%s""",
                (superseded,pending["operation_id"]),
            )
        if (renewal or retry) and pending is None:
            raise VersionConflict("no exact stopped grant to replace")
        cur.execute(
            "SELECT 1 FROM procedure_agent_operation_authorizations WHERE operation_id=%s",
            (command.operation_id,),
        )
        if cur.fetchone() is not None:
            raise VersionConflict("operation identifier already allocated")
        prerequisite_pins=prerequisite_snapshot(cur,actor,command.instance_id,run["task_id"])
        event=_publish(cur,actor,command.instance_id,
                       ("procedure.agent.background_resumption_authorized.v1" if renewal
                        else "procedure.agent.background_authorized.v1" if background
                        else "procedure.agent.authorized.v1"),{
            "operation_id":str(command.operation_id),
            "run_id":str(command.run_id),
            "step_id":command.step_id,
            "task_id":str(run["task_id"]),
            "run_version":command.expected_run_version,
            "step_version":command.expected_step_version,
            "task_version":command.expected_task_version,
            "capability":SLOW_TOOL,
            "effect_class":"READ_ONLY",
            "expected_background_epoch":(command.expected_background_epoch
                                          if background else None),
            "approval_turn_id":str(command.approval_turn_id),
            "resume_from_operation_id":(
                str(command.resume_from_operation_id) if renewal else None
            ),
            "resume_checkpoint_ref":(
                command.resume_checkpoint_ref if renewal else None
            ),
            **({"retry_from_operation_id":str(command.retry_from_operation_id),
                "expected_source_version":command.expected_source_version} if retry else {}),
        },receipt)
        cur.execute(
            """INSERT INTO procedure_agent_operation_authorizations(
                 operation_id,user_id,instance_id,run_id,step_id,task_id,
                 run_version,step_version,task_version,selection_generation,
                 capability,max_words,source_conversation_id,source_turn_id,
                 source_quote,approval_turn_id,authorization_event_id,
                 approved_background_epoch,task_prerequisite_confirmations
               ) VALUES(
                 %s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb
               )""",
            (command.operation_id,actor.user_id,command.instance_id,
             command.run_id,command.step_id,run["task_id"],
             command.expected_run_version,command.expected_step_version,
             command.expected_task_version,command.expected_generation,
             SLOW_TOOL,command.max_words,command.conversation_id,
             command.evidence_turn_id,command.evidence_quote,
             command.approval_turn_id,event,
             command.expected_background_epoch if background else None,json.dumps(prerequisite_pins)),
        )
        if renewal:
            cur.execute(
                """INSERT INTO procedure_agent_resume_links(
                     operation_id,source_operation_id,checkpoint_ref,
                     user_id,instance_id,approved_background_epoch,
                     authorization_event_id
                   ) VALUES(%s,%s,%s,%s,%s,%s,%s)""",
                (command.operation_id,command.resume_from_operation_id,
                 command.resume_checkpoint_ref,actor.user_id,
                 command.instance_id,command.expected_background_epoch,event),
            )
        # Use the identical P0 fence before accepting this stage. A failed
        # gate rolls back its approval journal, receipt and staging row.
        stage=require_procedure_agent_gate(cur,{
            "operation_id":command.operation_id,
            "user_id":actor.user_id,
            "instance_id":command.instance_id,
            "task_id":run["task_id"],
            "operation_type":PROCEDURE_AGENT_OPERATION,
            "selection_generation":command.expected_generation,
            "input_versions":{
                "task":command.expected_task_version,
                "procedure_run":command.expected_run_version,
                "procedure_step":command.expected_step_version,
            },
        },stage_only=True)
        # A Foreground stage is consent, not an ALIGN decision. It may
        # wait for contribution review; P0 still requires the live proof.
        require_agent_evidence_current(cur,stage,serialize=True,check_goal_alignment=False)
        return AgentStepAuthorizationResult(
            operation_id=command.operation_id,run_id=command.run_id,
            task_id=run["task_id"],event_id=event,
        )
    command_type=("procedure.agent.renew_background.v1" if renewal
                  else "procedure.agent.retry_blocked_background.v1" if retry
                  else "procedure.agent.authorize_background.v1" if background
                  else "procedure.agent.authorize.v1")
    if app:
        # Keep the application credential and exact turn scope fenced in
        # the same owner transaction (including historical receipt replay).
        from .conversation import _selection
        require_idle(connection)
        with connection.transaction(),connection.cursor(row_factory=dict_row) as cur:
            cur.execute("SET LOCAL lock_timeout='2s'")
            cur.execute("SET LOCAL statement_timeout='5s'")
            _selection(cur,actor,command.instance_id,command.expected_generation,command.conversation_id)
            if command.approval_turn_id is None or command.approval_turn_id==command.evidence_turn_id:
                raise PermissionDenied("separate exact user approval required")
            cur.execute("""SELECT count(*) AS n FROM conversation_turns
                           WHERE user_id=%s AND instance_id=%s AND conversation_id=%s
                           AND selection_generation=%s AND source_id=%s AND turn_id=ANY(%s)""",
                        (actor.user_id,command.instance_id,command.conversation_id,command.expected_generation,
                         actor.source_id,[command.evidence_turn_id,command.approval_turn_id]))
            if cur.fetchone()["n"]!=2:
                raise PermissionDenied("retry evidence outside application generation")
            result=_command_in_transaction(cur,actor,command,command_type,apply,
                                           result_type=AgentStepAuthorizationResult)
            _selection(cur,actor,command.instance_id,command.expected_generation,command.conversation_id)
            return result
    return _command(connection,actor,command,command_type,apply,result_type=AgentStepAuthorizationResult)


def authorize_background_agent_step(connection: Connection, actor: TrustedActor,
                                    command: AuthorizeBackgroundAgentStepCommand
                                    ) -> AgentStepAuthorizationResult:
    """Authenticated P4-04 one-epoch permission, NEVER immediate dispatch."""
    if type(command) is not AuthorizeBackgroundAgentStepCommand:
        raise PermissionDenied("explicit Background authorization required")
    return authorize_agent_step(connection,actor,command)


def renew_background_agent_step(connection: Connection, actor: TrustedActor,
                                command: RenewBackgroundAgentStepCommand
                                ) -> AgentStepAuthorizationResult:
    """New one-epoch approval linked to an immutable stopped source attempt.

    A different operation ID is mandatory; P0's old SUSPENDED attempt
    remains historical and never inherits this new permission.
    """
    if type(command) is not RenewBackgroundAgentStepCommand:
        raise PermissionDenied("renewed Background step requires explicit resume command")
    if command.operation_id==command.resume_from_operation_id:
        raise PermissionDenied("renewal must create a new operation")
    return authorize_agent_step(connection,actor,command)


def schedule_agent_step(connection: Connection, actor: TrustedActor,
                        command: AuthorizeAgentStepCommand):
    """Crash-recoverable stage-before-enqueue, using P0's ordinary receipt."""
    authorized=authorize_agent_step(connection,actor,command)
    operation=EnqueueOperation(
        operation_id=authorized.operation_id,
        instance_id=command.instance_id,
        expected_generation=command.expected_generation,
        idempotency_key=f"procedure-agent:{authorized.operation_id}",
        operation_type=PROCEDURE_AGENT_OPERATION,
        origin=Origin.USER,
        execution_policy=Policy.FOREGROUND_ASYNC,
        priority_class=Priority.P1,
        effect_class=EffectClass.READ_ONLY,
        resources={RESOURCE_KEY:1},
        capabilities=(SLOW_TOOL,),
        concurrency_group=f"procedure.agent:{authorized.operation_id}",
        input_versions={
            "task":command.expected_task_version,
            "procedure_run":command.expected_run_version,
            "procedure_step":command.expected_step_version,
        },
        task_id=authorized.task_id,
    )
    return enqueue_operation(connection,actor,operation)


def _read_authorized_execution(cur, lease):
    row=require_claim(cur,lease)
    require_current_authority(cur,row)
    stage=require_procedure_agent_gate(cur,row,execution_admission=True)
    cur.execute(
        """SELECT instruction FROM procedure_run_steps
           WHERE run_id=%s AND step_id=%s""",
        (stage["run_id"],stage["step_id"]),
    )
    item=cur.fetchone()
    if item is None:
        raise VersionConflict("AGENT step input vanished")
    # Selection, goal, graph and step locks may have blocked past either
    # the P0 lease or the Task deadline. Recheck BOTH against PostgreSQL's
    # live clock after those waits, immediately before dispatch admission.
    # operations.deadline is intentionally NULL for this registered tool.
    require_agent_evidence_current(cur,stage,serialize=True)
    require_execution_goal_dependencies(cur,stage)
    require_claim(cur,lease)
    cur.execute(
        """SELECT (deadline IS NULL OR deadline>clock_timestamp()) AS eligible
           FROM goal_tasks
           WHERE task_id=%s AND user_id=%s AND instance_id=%s""",
        (stage["task_id"],row["user_id"],row["instance_id"]),
    )
    deadline=cur.fetchone()
    if deadline is None or not deadline["eligible"]:
        raise VersionConflict("task deadline expired before AGENT dispatch")
    from .capability_policy import require_operation_capability
    require_operation_capability(cur,row)
    require_claim(cur,lease)
    # No LLM/tool runs while these locks are held.
    return item["instruction"],stage["max_words"]



def _settle_preempted_background_attempt(connection: Connection, lease) -> bool:
    """Stop P2 at a safe boundary without accepting a revoked tool result.

    The P4-04 text tool is synchronous and cannot be interrupted mid-call.
    This runs before and after that call. P1 cancellation behavior is left
    unchanged by this Phase 4-only increment.
    """
    if lease.background_epoch is None:
        return False
    request_background_suspension(
        connection,TrustedPlatformActor(
            user_id=lease.user_id,source_id="background.preemption",
        ),lease.operation_id,
    )
    with connection.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """SELECT status FROM operations WHERE operation_id=%s
               AND user_id=%s AND instance_id=%s
               AND claim_generation=%s AND worker_id=%s""",
            (lease.operation_id,lease.user_id,lease.instance_id,
             lease.claim_generation,lease.worker_id),
        )
        row=cur.fetchone()
    if row is None:
        return True
    if row["status"]=="SUSPEND_REQUESTED":
        try:
            acknowledge_suspend(connection,lease)
        except StaleOperation:
            # Cancellation may commit after our status read and win the
            # suspension race. acknowledge_cancel re-reads and fences the
            # exact live claim; on an expired/replaced claim it has no effect.
            try:
                acknowledge_cancel(connection,lease)
            except StaleOperation:
                pass  # P0 recovery owns an expired or replaced attempt.
        return True
    if row["status"]=="CANCEL_REQUESTED":
        try:
            acknowledge_cancel(connection,lease)
        except StaleOperation:
            pass
        return True
    return row["status"]!="RUNNING"


def run_one_agent_step(connection: Connection, *, worker_id: str,
                       executor=analyze_text, lease_seconds: int=120,diagnostics=None):
    """Claim/read under locks, run registered read-only code OUTSIDE locks."""
    require_idle(connection)
    lease=claim_operation(
        connection,worker_id=worker_id,capabilities=(SLOW_TOOL,),
        operation_types=(PROCEDURE_AGENT_OPERATION,),
        lease_seconds=lease_seconds,
    )
    if lease is None:
        return None
    with observe_attempt(diagnostics,lease,DiagnosticDomain.PROCEDURE) as observation:
        return _run_claimed_agent_step(connection,lease,executor,observation)


def _run_claimed_agent_step(connection,lease,executor,observation):
    def observe(code,**kwargs):
        if observation is not None:
            observation.observe(code,**kwargs)

    def deferred(reason=DiagnosticReason.STALE):
        observe(DiagnosticCode.EXECUTION_GATE_DECISION,domain=DiagnosticDomain.EXECUTION,
                outcome=DiagnosticOutcome.DEFERRED,reason=reason,
                processing_decision=ProcessingDecision.STALE if reason is DiagnosticReason.STALE
                    else ProcessingDecision.BLOCKED)

    try:
        with connection.transaction():
            with connection.cursor(row_factory=dict_row) as cur:
                instruction,max_words=_read_authorized_execution(cur,lease)
    except (VersionConflict,PermissionDenied,StaleOperation) as exc:
        # No invocation happened. Preserve the existing preemption settlement.
        deferred(DiagnosticReason.NOT_AUTHORIZED if isinstance(exc,PermissionDenied) else DiagnosticReason.STALE)
        stopped=_settle_preempted_background_attempt(connection,lease)
        from .capability_policy import CapabilityRestricted
        if not stopped and isinstance(exc,CapabilityRestricted):
            try:
                fail_operation(connection,lease,reason="registered capability restricted")
            except (VersionConflict,PermissionDenied,StaleOperation):
                _settle_preempted_background_attempt(connection,lease)
        return lease
    if _settle_preempted_background_attempt(connection,lease):
        deferred()
        return lease
    if lease.background_epoch is not None:
        # Revalidate after the preemption check, before entering the executor.
        try:
            with connection.transaction():
                with connection.cursor(row_factory=dict_row) as cur:
                    instruction,max_words=_read_authorized_execution(cur,lease)
        except (VersionConflict,PermissionDenied,StaleOperation) as exc:
            deferred(DiagnosticReason.NOT_AUTHORIZED if isinstance(exc,PermissionDenied) else DiagnosticReason.STALE)
            stopped=_settle_preempted_background_attempt(connection,lease)
            from .capability_policy import CapabilityRestricted
            if not stopped and isinstance(exc,CapabilityRestricted):
                try:
                    fail_operation(connection,lease,reason="registered capability restricted")
                except (VersionConflict,PermissionDenied,StaleOperation):
                    _settle_preempted_background_attempt(connection,lease)
            return lease
    observe(DiagnosticCode.EXECUTION_GATE_DECISION,domain=DiagnosticDomain.EXECUTION,
            processing_decision=ProcessingDecision.AUTHORIZED)
    started=monotonic_ns() if observation is not None else None
    try:
        result=executor(instruction,max_words)
        if not isinstance(result,str) or not 1<=len(result)<=12000:
            raise ValueError("registered tool returned invalid text")
    except Exception as exc:
        if observation is not None:
            observe(DiagnosticCode.TOOL_INVOCATION_FINISHED,domain=DiagnosticDomain.TOOL,
                    outcome=DiagnosticOutcome.FAILED,reason=DiagnosticReason.UNKNOWN,
                    severity=Severity.WARNING,duration_ms=(monotonic_ns()-started)//1_000_000)
        if _settle_preempted_background_attempt(connection,lease):
            return lease
        try:
            fail_operation(
                connection,lease,reason=f"read-only tool failed: {type(exc).__name__}",
            )
        except (VersionConflict,PermissionDenied,StaleOperation):
            _settle_preempted_background_attempt(connection,lease)
        return lease
    if observation is not None:
        observe(DiagnosticCode.TOOL_INVOCATION_FINISHED,domain=DiagnosticDomain.TOOL,
                duration_ms=(monotonic_ns()-started)//1_000_000)
    if _settle_preempted_background_attempt(connection,lease):
        deferred()
        return lease
    try:
        with connection.transaction():
            staged=connection.execute(
                """INSERT INTO procedure_agent_operation_results(
                     operation_id,claim_generation,result_text
                   ) VALUES(%s,%s,%s) ON CONFLICT DO NOTHING""",
                (lease.operation_id,lease.claim_generation,result),
            )
    except Error as exc:
        # The deferred owner fence can reject a result after the tool has
        # returned. Do not retain it or make an unrelated DB failure look stale.
        if exc.sqlstate!="P7501":
            raise
        deferred()
        if not _settle_preempted_background_attempt(connection,lease):
            try:
                fail_operation(connection,lease,reason="procedure result source withdrawn")
            except (VersionConflict,PermissionDenied,StaleOperation):
                try:
                    acknowledge_cancel(connection,lease)
                except StaleOperation:
                    pass
        return lease
    observe(DiagnosticCode.TOOL_RESULT_STAGED,domain=DiagnosticDomain.TOOL,
            reason=DiagnosticReason.REPLAYED if staged.rowcount==0 else DiagnosticReason.COMPLETED)
    # P0 completion still enforces the exact live claim and owner versions.
    try:
        complete_operation(connection,lease,
                           result_ref=_result_ref(lease.operation_id,
                                                  lease.claim_generation))
    except (VersionConflict,PermissionDenied,StaleOperation) as exc:
        deferred()
        stopped=_settle_preempted_background_attempt(connection,lease)
        from .capability_policy import CapabilityRestricted
        if not stopped and isinstance(exc,CapabilityRestricted):
            try:
                fail_operation(connection,lease,reason="registered capability restricted")
            except (VersionConflict,PermissionDenied,StaleOperation):
                _settle_preempted_background_attempt(connection,lease)
    else:
        if observation is not None:
            observation.finished()
    return lease


def reconcile_agent_step(connection: Connection, actor: TrustedPlatformActor,
                         operation_id: UUID) -> AgentStepReconcileResult:
    """Promote only P0-fenced results into procedure-owned step evidence.

    Called on worker completion or after restart. No tool call or LLM happens
    under locks. Stale approvals are invalidated without changing steps.
    """
    require_idle(connection)
    if type(actor) is not TrustedPlatformActor:
        raise PermissionDenied("procedure result reconciliation requires platform authority")
    with connection.transaction():
        with connection.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """SELECT * FROM operations WHERE operation_id=%s AND user_id=%s
                   FOR SHARE""",(operation_id,actor.user_id),
            )
            operation=cur.fetchone()
            if operation is None or operation["operation_type"]!=PROCEDURE_AGENT_OPERATION:
                raise PermissionDenied("not an owned procedure agent operation")
            cur.execute(
                """SELECT * FROM procedure_agent_operation_authorizations
                   WHERE operation_id=%s AND user_id=%s AND instance_id=%s
                   FOR UPDATE""",
                (operation_id,actor.user_id,operation["instance_id"]),
            )
            stage=cur.fetchone()
            if stage is None:
                raise PermissionDenied("operation has no approved stage")
            if stage["state"]!="AUTHORIZED":
                cur.execute(
                    """SELECT step_event_id,new_status
                       FROM procedure_run_step_events
                       WHERE event_id=%s""",
                    (stage["result_event_id"],),
                )
                prior=cur.fetchone()
                return AgentStepReconcileResult(
                    operation_id=operation_id,run_id=stage["run_id"],
                    resolution=("INVALIDATED" if stage["state"]=="INVALIDATED"
                                else prior["new_status"] if prior else "INVALIDATED"),
                    step_event_id=prior["step_event_id"] if prior else None,
                    replayed=True,
                )
            # Only the selected persona may accept new procedure state.
            # A fully completed P0 result is retained and may be reconciled
            # after this persona is selected again; no automatic activation.
            cur.execute(
                """SELECT instance_id FROM persona_selection
                   WHERE user_id=%s FOR SHARE""",
                (actor.user_id,),
            )
            selected=cur.fetchone()
            if selected is None or selected["instance_id"]!=operation["instance_id"]:
                raise StaleSelection("defer AGENT result until persona is selected")
            if operation["status"] not in (
                "COMPLETED","FAILED","BLOCKED","CANCELLED","OUTCOME_UNKNOWN"
            ):
                raise VersionConflict("operation result not terminal")
            after={
                "COMPLETED":"VERIFIED","FAILED":"FAILED",
                "BLOCKED":"BLOCKED","CANCELLED":"BLOCKED",
                "OUTCOME_UNKNOWN":"OUTCOME_UNKNOWN",
            }[operation["status"]]
            result_ref=None
            if after=="VERIFIED":
                result_ref=_result_ref(operation_id,operation["claim_generation"])
                cur.execute(
                    """SELECT 1 FROM procedure_agent_operation_results
                       WHERE operation_id=%s AND claim_generation=%s
                         AND length(result_text) BETWEEN 1 AND 12000""",
                    (operation_id,operation["claim_generation"]),
                )
                if (operation["effect_status"]!="CONFIRMED"
                    or operation["result_ref"]!=result_ref
                    or cur.fetchone() is None):
                    raise VersionConflict("completed operation lacks fenced trusted result")
            # Lock order must match admission/claim: operation -> stage ->
            # persona selection -> graph -> RUN -> step/task. The shared
            # gate reads the run FOR SHARE; taking an exclusive run lock
            # afterwards would make two different completed AGENT steps
            # deadlock while upgrading their shared locks. Serialize here
            # before either reconciliation enters the shared gate.
            _graph_read_lock(cur,actor,operation["instance_id"])
            cur.execute(
                """SELECT * FROM procedure_runs
                   WHERE run_id=%s AND user_id=%s AND instance_id=%s
                   FOR UPDATE""",
                (stage["run_id"],actor.user_id,operation["instance_id"]),
            )
            run=cur.fetchone()
            if run is None:
                raise PermissionDenied("procedure run outside operation scope")
            try:
                # P0 already accepted completion under its live deadline
                # fence. Late reconciliation is evidence admission, not
                # permission to execute a new operation after the deadline.
                # Its FOR SHARE run check now observes the exclusive lock
                # already owned by this transaction.
                require_procedure_agent_gate(
                    cur,operation,allow_past_deadline_evidence=True,
                    allow_completed_background_evidence=True,
                )
            except (VersionConflict,PermissionDenied):
                event=_publish(
                    cur,actor,operation["instance_id"],
                    "procedure.agent.result_invalidated.v1",{
                        "operation_id":str(operation_id),
                        "run_id":str(stage["run_id"]),
                        "reason":"Task, run or step execution grant is no longer current",
                    },uuid4(),trust_level="TRUSTED_PLATFORM",
                )
                cur.execute(
                    """UPDATE procedure_agent_operation_authorizations
                       SET state='INVALIDATED',result_event_id=%s
                       WHERE operation_id=%s""",(event,operation_id),
                )
                return AgentStepReconcileResult(
                    operation_id=operation_id,run_id=stage["run_id"],
                    resolution="INVALIDATED",
                )
            cur.execute(
                """SELECT * FROM procedure_run_steps
                   WHERE run_id=%s AND step_id=%s FOR UPDATE""",
                (stage["run_id"],stage["step_id"]),
            )
            step=cur.fetchone()
            next_run=run["version"]+1
            next_step=step["version"]+1
            step_event_id=uuid4()
            event=_publish(
                cur,actor,operation["instance_id"],
                "procedure.agent.result_accepted.v1",{
                    "operation_id":str(operation_id),
                    "run_id":str(stage["run_id"]),
                    "step_id":stage["step_id"],
                    "step_event_id":str(step_event_id),
                    "claim_generation":operation["claim_generation"],
                    "result_ref":result_ref,
                    "status":after,
                    "task_completion_changed":False,
                },uuid4(),trust_level="TRUSTED_PLATFORM",
            )
            cur.execute(
                """INSERT INTO procedure_run_step_events(
                     step_event_id,run_id,step_id,user_id,instance_id,
                     run_version,step_version,kind,old_status,new_status,
                     detail,source_conversation_id,source_turn_id,source_quote,
                     approval_turn_id,event_id
                   ) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                (step_event_id,stage["run_id"],stage["step_id"],actor.user_id,
                 operation["instance_id"],next_run,next_step,after,
                 step["status"],after,None,stage["source_conversation_id"],
                 stage["source_turn_id"],stage["source_quote"],
                 stage["approval_turn_id"],event),
            )
            cur.execute(
                """UPDATE procedure_run_steps SET status=%s,version=%s,
                     last_step_event_id=%s WHERE run_id=%s AND step_id=%s""",
                (after,next_step,step_event_id,stage["run_id"],stage["step_id"]),
            )
            cur.execute(
                """UPDATE procedure_runs SET version=%s,
                     updated_at=clock_timestamp() WHERE run_id=%s""",
                (next_run,stage["run_id"]),
            )
            cur.execute(
                """UPDATE procedure_agent_operation_authorizations
                   SET state='RECONCILED',result_event_id=%s WHERE operation_id=%s""",
                (event,operation_id),
            )
            # If Memory invalidates the grant during these writes, roll back
            # progress; a subsequent reconciliation records INVALIDATED.
            require_agent_evidence_current(cur,stage,serialize=True,
                                           check_method_alignment=after!="VERIFIED")
            return AgentStepReconcileResult(
                operation_id=operation_id,run_id=stage["run_id"],
                resolution=after,step_event_id=step_event_id,
            )


def _withdraw_agent_grant_in_transaction(cur,actor,instance_id,operation_id,expected_version,request_id,audit):
    """Negative-only owner transition for one immutable approved AGENT stage.

    Caller holds the selected authenticated application fence. Stage lock
    serializes against the existing P0 enqueue/claim/dispatch/commit gate.
    Do not lock or change the operation after taking the stage lock: P0
    owns cancellation/recovery and may already hold its operation row.
    """
    if type(actor) is not TrustedActor or actor.application_session_id is None:
        raise PermissionDenied("grant withdrawal requires application authority")
    cur.execute("""SELECT state,run_id,task_id,step_id FROM procedure_agent_operation_authorizations
                   WHERE user_id=%s AND instance_id=%s AND operation_id=%s FOR UPDATE""",
                (actor.user_id,instance_id,operation_id))
    row=cur.fetchone()
    if row is None:
        raise PermissionDenied("procedure grant unavailable")
    if row["state"]!="AUTHORIZED" or expected_version!=1:
        raise VersionConflict("procedure grant already resolved or changed")
    # Completed results are historical P0 evidence; do not invalidate a
    # finished action awaiting Procedure reconciliation. A pending P0
    # completion needs the stage SHARE lock, so the two cannot cross.
    cur.execute("""SELECT status FROM operations WHERE user_id=%s AND instance_id=%s
                   AND operation_id=%s""",(actor.user_id,instance_id,operation_id))
    operation=cur.fetchone()
    if operation is not None and operation["status"]=="COMPLETED":
        raise VersionConflict("completed procedure result requires owner reconciliation")
    event=_publish(cur,actor,instance_id,"procedure.agent.grant_withdrawn.v1",{
        "operation_id":str(operation_id),"run_id":str(row["run_id"]),"task_id":str(row["task_id"]),
        "step_id":row["step_id"],"previous_version":1,"new_version":2,**audit},request_id)
    cur.execute("""UPDATE procedure_agent_operation_authorizations
                   SET state='INVALIDATED',result_event_id=%s
                   WHERE user_id=%s AND instance_id=%s AND operation_id=%s AND state='AUTHORIZED'""",
                (event,actor.user_id,instance_id,operation_id))
    if cur.rowcount!=1:
        raise VersionConflict("procedure grant changed")
    cur.execute("""INSERT INTO procedure_admin_grant_withdrawals(user_id,instance_id,operation_id,request_id,event_id)
                   VALUES(%s,%s,%s,%s,%s)""",(actor.user_id,instance_id,operation_id,request_id,event))
    return "INVALIDATED",event,2
