"""P3-04 durable ProcedureRun state and step evidence.

The Procedure Manager owns run progress; Conversation owns thread attention,
Task owns completion, and P0 owns operations. No operation dispatch here.
"""
import hashlib
import json
from datetime import datetime, timezone
from uuid import UUID, uuid4
from psycopg import Connection
from psycopg.rows import dict_row

from .contracts import TrustedActor
from .conversation import _require_actor
from .goal_state import _read_selected
from .operation_contracts import require_idle
from .procedure_contracts import ProcedureStep
from .procedure_composition import ProcedurePathView
from .procedure_state import (
    _command, _current_persona, _definition, _publish, _selected_strategy, _render_plan,
)
from .procedure_run_contracts import (
    AcknowledgeProcedureInstructionCommand, CorrectProcedureStepCommand,
    LinkProcedureThreadCommand, ProcedureRunResult, ProcedureRunStepView,
    ProcedureRunThreadLink, ProcedureRunView, RenderedProcedureStep,
    RecordProcedureStepCommand,
    SetProcedureRunStatusCommand, StartProcedureRunCommand,
)
from .runtime import PermissionDenied, VersionConflict
from .workflow_evidence import current as evidence_current,lock_scope,require_current,require_command_source
from .task_state import (
    _confirmation_state, _graph_read_lock, _graph_lock, _task,
    require_current_recurring_window,
)


def _run(cur, actor: TrustedActor, instance_id: UUID, run_id: UUID,
         *, lock: bool = True) -> dict:
    suffix="FOR UPDATE" if lock else "FOR SHARE"
    cur.execute(
        f"""SELECT * FROM procedure_runs WHERE run_id=%s
            AND user_id=%s AND instance_id=%s {suffix}""",
        (run_id,actor.user_id,instance_id),
    )
    run=cur.fetchone()
    if run is None:
        raise PermissionDenied("procedure run outside selected user/persona")
    return run


def _step(cur, run_id: UUID, step_id: str, *, lock: bool = True) -> dict:
    suffix="FOR UPDATE" if lock else "FOR SHARE"
    cur.execute(
        f"""SELECT * FROM procedure_run_steps
            WHERE run_id=%s AND step_id=%s {suffix}""",
        (run_id,step_id),
    )
    step=cur.fetchone()
    if step is None:
        raise PermissionDenied("step is not in the pinned procedure run")
    return step


def _expected(run: dict, expected: int) -> None:
    if run["version"]!=expected:
        raise VersionConflict("procedure run version changed")


def _evidence_step_event(cur, actor: TrustedActor, cmd, run: dict,
                         step: dict, receipt: UUID, *, kind: str, after: str,
                         detail: str | None = None, response_id: UUID | None = None,
                         corrected_event_id: UUID | None = None,
                         context_reference_response_id: UUID | None = None,
                         ) -> ProcedureRunResult:
    event_uuid=uuid4()
    next_run=run["version"]+1
    next_step=step["version"]+1
    event=_publish(cur,actor,cmd.instance_id,"procedure.run.step.v1",{
        "run_id":str(run["run_id"]),"step_id":step["step_id"],
        "step_event_id":str(event_uuid),"transition":kind,
        "from":step["status"],"to":after,
        "run_version":next_run,"step_version":next_step,
        "response_id":str(response_id) if response_id else None,
        "corrected_step_event_id":str(corrected_event_id) if corrected_event_id else None,
        "source_turn_id":str(cmd.evidence_turn_id),
        "approval_turn_id":str(cmd.approval_turn_id) if cmd.approval_turn_id else None,
        **({"context_reference_response_id":str(context_reference_response_id)}
           if context_reference_response_id is not None else {}),
    },receipt)
    cur.execute(
        """INSERT INTO procedure_run_step_events(
             step_event_id,run_id,step_id,user_id,instance_id,run_version,
             step_version,kind,old_status,new_status,detail,
             corrected_step_event_id,source_conversation_id,source_turn_id,
             source_quote,approval_turn_id,response_id,event_id
           ) VALUES(
             %s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s
           )""",
        (event_uuid,run["run_id"],step["step_id"],actor.user_id,
         cmd.instance_id,next_run,next_step,kind,step["status"],after,
         detail,corrected_event_id,cmd.conversation_id,cmd.evidence_turn_id,
         cmd.evidence_quote,cmd.approval_turn_id,response_id,event),
    )
    cur.execute(
        """UPDATE procedure_run_steps SET status=%s,version=%s,
             last_step_event_id=%s
           WHERE run_id=%s AND step_id=%s""",
        (after,next_step,event_uuid,run["run_id"],step["step_id"]),
    )
    # Corrections reopen a finished run. A different step's progress must
    # NOT clear the review gate while any step still needs reassessment.
    status=run["status"]
    if kind=="CORRECTED":
        # An evidence correction never resumes or uncancels a run.
        status=(run["status"] if run["status"] in ("PAUSED","CANCELLED")
                else "NEEDS_REVIEW")
    elif run["status"]=="NEEDS_REVIEW":
        cur.execute(
            """SELECT EXISTS(
                 SELECT 1 FROM procedure_run_steps
                 WHERE run_id=%s AND status='NEEDS_REVIEW'
               ) AS unresolved""",
            (run["run_id"],),
        )
        if not cur.fetchone()["unresolved"]:
            status="ACTIVE"
    cur.execute(
        """UPDATE procedure_runs SET version=%s,status=%s,
             updated_at=clock_timestamp() WHERE run_id=%s""",
        (next_run,status,run["run_id"]),
    )
    # A corrective owner action always remains available. New progress
    # must still have eligible sources at the transaction boundary.
    if kind!="CORRECTED":
        lock_scope(cur,actor.user_id,cmd.instance_id)
        require_current(cur,actor.user_id,cmd.instance_id,"run_base",run["run_id"])
        from .procedure_runtime_branch import require_branch_step
        require_branch_step(cur,run,step["step_id"])
    action=("STEP_CORRECTED" if kind=="CORRECTED"
            else "INSTRUCTION_DELIVERED" if kind=="INSTRUCTION_DELIVERED"
            else "STEP_RECORDED")
    return ProcedureRunResult(
        run_id=run["run_id"],version=next_run,event_id=event,action=action,
        step_id=step["step_id"],step_version=next_step,step_event_id=event_uuid,
    )


class ClosedRunGoal(VersionConflict):
    """Existing run's associated Goal is closed."""


def _require_run_goal_not_achieved(cur,actor,instance_id,run):
    """Check both Task-bound and personalized Goal-bound work.

    A variant may be linked to a Goal even when the run has no Task.
    Retain the source pins; closing a Goal does not rewrite a Procedure.
    """
    if run["task_id"] is None and run["variant_id"] is None:
        return
    cur.execute(
        """SELECT g.status FROM goal_records g
           WHERE g.user_id=%s AND g.instance_id=%s AND (
               g.goal_id=(SELECT t.goal_id FROM goal_tasks t WHERE t.task_id=%s
                   AND t.user_id=g.user_id AND t.instance_id=g.instance_id)
               OR g.goal_id=(SELECT p.goal_id FROM personalized_procedures p WHERE p.variant_id=%s
                   AND p.user_id=g.user_id AND p.instance_id=g.instance_id))
           ORDER BY g.goal_id FOR SHARE""",
        (actor.user_id,instance_id,run["task_id"],run["variant_id"]))
    if any(row["status"]=="ACHIEVED" for row in cur.fetchall()):
        raise ClosedRunGoal("Goal is closed; explicit reopening required")


def _run_goal_ids(cur,actor,instance_id,run):
    """Both independently owned bindings matter, including a variant-only run."""
    cur.execute(
        """SELECT goal_id FROM goal_tasks
           WHERE task_id=%s AND user_id=%s AND instance_id=%s
           UNION
           SELECT goal_id FROM personalized_procedures
           WHERE variant_id=%s AND user_id=%s AND instance_id=%s AND goal_id IS NOT NULL""",
        (run["task_id"],actor.user_id,instance_id,run["variant_id"],actor.user_id,instance_id))
    return tuple(row["goal_id"] for row in cur.fetchall())


def _step_admission(cur, actor, cmd, *, allow_finished: bool=False,
                    allow_inactive_correction: bool=False):
    run=_run(cur,actor,cmd.instance_id,cmd.run_id)
    _expected(run,cmd.expected_run_version)
    if (run["status"]=="CANCELLED" and not allow_inactive_correction) or (
        run["status"]=="USER_CONFIRMED" and not allow_finished
    ):
        raise VersionConflict("procedure run is terminal")
    if run["status"]=="PAUSED" and not allow_inactive_correction:
        raise VersionConflict("resume procedure before recording new step progress")
    if not allow_inactive_correction:
        _require_run_goal_not_achieved(cur,actor,cmd.instance_id,run)
    step=_step(cur,cmd.run_id,cmd.step_id)
    if step["version"]!=cmd.expected_step_version:
        raise VersionConflict("procedure step version changed")
    if not allow_inactive_correction:
        from .procedure_runtime_branch import require_branch_step
        require_branch_step(cur,run,step["step_id"])
    return run,step


def start_procedure_run(connection: Connection, actor: TrustedActor,
                        command: StartProcedureRunCommand) -> ProcedureRunResult:
    """Explicitly track a pinned method; never select/execute a tool."""
    def apply(cur,receipt):
        persona=_current_persona(cur,actor,command.instance_id)
        definition=_definition(cur,command.template_id,command.template_version,persona)
        # Match the Task graph -> Goal lock order even for variant-only runs.
        if command.task_id is not None or command.variant_id is not None:
            _graph_read_lock(cur,actor,command.instance_id)
        pinned=None
        if command.variant_id is not None:
            cur.execute(
                """SELECT p.template_id,p.persona_id,p.goal_id,p.strategy_id,
                          r.template_version,r.parameters,r.step_text_overrides,
                          r.adaptation_reason
                   FROM personalized_procedures p
                   JOIN personalized_procedure_revisions r
                     ON r.variant_id=p.variant_id
                   WHERE p.variant_id=%s AND r.revision=%s
                     AND p.user_id=%s AND p.instance_id=%s""",
                (command.variant_id,command.variant_revision,actor.user_id,
                 command.instance_id),
            )
            pinned=cur.fetchone()
            if (pinned is None or pinned["template_id"]!=command.template_id
                or pinned["persona_id"]!=persona
                or pinned["template_version"]!=command.template_version):
                raise PermissionDenied("requested private revision does not match run pin")
            steps,path=_render_plan(cur,definition,persona,pinned["parameters"],
                                    pinned["step_text_overrides"],pinned["adaptation_reason"])
        else:
            steps,path=_render_plan(cur,definition,persona,command.parameters,{},None)
        task=(_task(cur,actor,command.instance_id,command.task_id,lock="SHARE")
              if command.task_id is not None else None)
        goal_ids=[row["goal_id"] for row in (pinned,task)
                  if row is not None and row["goal_id"] is not None]
        from .goal_dependency_readiness import lock_dependency_reads,require_dependency_admission
        lineages,dependency_contexts=lock_dependency_reads(cur,actor,command.instance_id,goal_ids)
        if pinned is not None:
            _selected_strategy(cur,actor,command.instance_id,
                               pinned["goal_id"],pinned["strategy_id"])
        if task is not None:
            # A tracked method is allowed only for an actionable task.
            # This does not authorize any AGENT tool execution.
            if any(g["status"]!="ACTIVE" for g in lineages[task["goal_id"]]):
                raise VersionConflict("goal or ancestor paused, abandoned or changed")
            if (task["status"]!="PLANNED" or task["suspended"]):
                raise VersionConflict("task is not actionable for guided run")
            # Task execution authority cannot be smuggled through a USER
            # task that happens to reference an AGENT procedure step.
            executors={step.executor for step in steps}
            if (task["executor"]=="USER" and "AGENT" in executors):
                raise PermissionDenied("AGENT procedure needs an AGENT-owned task")
            if (task["executor"]=="AGENT" and (
                "AGENT" not in executors or any(
                    step.executor=="AGENT" and step.capability!=task["capability"]
                    for step in steps
                )
            )):
                raise PermissionDenied("task AGENT capability must match procedure steps")
            # Use the same deadline rule as Task.list_tasks. Starting new work
            # is distinct from admitting truthful evidence of prior work.
            if (task["deadline"] is not None
                and task["deadline"]<=datetime.now(timezone.utc)):
                raise VersionConflict("task deadline expired; guided run not actionable")
            cur.execute(
                """SELECT task_id FROM goal_tasks
                   WHERE user_id=%s AND instance_id=%s AND exclusive_only
                     AND task_id<>%s""",
                (actor.user_id,command.instance_id,command.task_id),
            )
            if cur.fetchone() is not None:
                raise VersionConflict("another task has exclusive priority")
            unmet,_,_,_=_confirmation_state(
                cur,actor,command.instance_id,[command.task_id],
            )
            if unmet.get(command.task_id):
                raise VersionConflict("task dependencies not satisfied")
            require_current_recurring_window(cur,actor,command.instance_id,command.task_id)
        runtime_optional=definition.runtime_optional_step
        optional_id=runtime_optional.step_id if runtime_optional else None
        if optional_id is not None and (
            steps[-1].step_id!=optional_id or len(steps)<2 or
            any(step.executor!="USER" for step in steps)
        ):
            raise VersionConflict("invalid materialized runtime branch")
        encoded=json.dumps([s.model_dump(mode="json") for s in steps],
                           sort_keys=True,separators=(",",":"))
        digest=hashlib.sha256(encoded.encode()).hexdigest()
        event=_publish(cur,actor,command.instance_id,"procedure.run.started.v1",{
            "run_id":str(command.run_id),"template_id":str(command.template_id),
            "template_version":command.template_version,
            "variant_id":str(command.variant_id) if command.variant_id else None,
            "variant_revision":command.variant_revision,
            "task_id":str(command.task_id) if command.task_id else None,
            "steps_sha256":digest,
            **({"path":path.model_dump(mode="json")} if path is not None else {}),
            **({"runtime_optional_step":runtime_optional.model_dump(mode="json")} if runtime_optional else {}),
        },receipt)
        cur.execute(
            """INSERT INTO procedure_runs(
                 run_id,user_id,instance_id,persona_id,template_id,
                 template_version,variant_id,variant_revision,task_id,
                 steps_sha256,source_conversation_id,source_turn_id,
                 approval_turn_id,created_event_id,runtime_optional_step_id
               ) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (command.run_id,actor.user_id,command.instance_id,persona,
             command.template_id,command.template_version,command.variant_id,
             command.variant_revision,command.task_id,digest,
             command.conversation_id,command.evidence_turn_id,
             command.approval_turn_id,event,optional_id),
        )
        for index,step in enumerate(steps,1):
            cur.execute(
                """INSERT INTO procedure_run_steps(
                     run_id,user_id,instance_id,step_id,position,
                     instruction,success_test,executor,capability,status
                   ) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                (command.run_id,actor.user_id,command.instance_id,
                 step.step_id,index,step.instruction,step.success_test,
                 step.executor,step.capability,
                 "AWAITING_DECISION" if step.step_id==optional_id else "NOT_STARTED"),
            )
        lock_scope(cur,actor.user_id,command.instance_id)
        require_current(cur,actor.user_id,command.instance_id,"run",command.run_id)
        if command.task_id is not None:
            unmet,_,_,_=_confirmation_state(cur,actor,command.instance_id,[command.task_id])
            if unmet.get(command.task_id):
                raise VersionConflict("task dependency source evidence changed before run start")
        for dependency in dependency_contexts:
            require_dependency_admission(cur,actor,dependency)
        return ProcedureRunResult(
            run_id=command.run_id,version=1,event_id=event,action="RUN_STARTED",
        )
    return _command(connection,actor,command,"procedure.run.start.v1",apply,
                    result_type=ProcedureRunResult)


def _record_step_apply(cur,actor,command,receipt,*,context_reference_response_id=None):
    run,step=_step_admission(cur,actor,command)
    if step["executor"]!="USER":
        raise PermissionDenied("agent steps require future operation-result gate")
    require_current(cur,actor.user_id,command.instance_id,"run_base",run["run_id"])
    before=step["status"]
    after=command.outcome
    if before==after:
        if after not in ("FAILED","BLOCKED"):
            raise VersionConflict("procedure step progress unchanged")
        # A new obstacle report is new evidence even if the outcome does
        # not change. The run lock in _step_admission serializes this
        # check and append; a different receipt cannot reuse the same
        # authenticated report to manufacture a second observation.
        cur.execute(
            """SELECT 1 FROM procedure_run_step_events
               WHERE run_id=%s AND step_id=%s AND user_id=%s AND instance_id=%s
                 AND source_turn_id=%s AND kind=%s LIMIT 1""",
            (command.run_id,command.step_id,actor.user_id,command.instance_id,
             command.evidence_turn_id,after),
        )
        if cur.fetchone() is not None:
            raise VersionConflict("obstacle evidence already recorded")
    if before=="USER_CONFIRMED":
        raise VersionConflict("correct confirmed step before new evidence")
    if after=="USER_CONFIRMED" and before!="USER_REPORTED_DONE":
        raise VersionConflict("step user confirmation needs a current user report")
    if after!="USER_CONFIRMED" and before=="USER_REPORTED_DONE":
        # A contradictory statement must append an explicit correction,
        # rather than quietly overwrite the recorded DONE claim.
        raise VersionConflict("correct the user report before changing it")
    return _evidence_step_event(
        cur,actor,command,run,step,receipt,kind=after,after=after,
        detail=command.detail,context_reference_response_id=context_reference_response_id,
    )


def record_procedure_step(connection: Connection, actor: TrustedActor,
                          command: RecordProcedureStepCommand) -> ProcedureRunResult:
    """User reports and explicit confirmations; never independently VERIFIED."""
    return _command(
        connection,actor,command,"procedure.run.step.record.v1",lambda cur,receipt: _record_step_apply(cur,actor,command,receipt),
        result_type=ProcedureRunResult,
        requires_approval=(command.outcome=="USER_CONFIRMED"),
    )


def _lock_run_dependencies(cur,actor,instance_id,run):
    """Task graph and run already fenced; acquire Goal union before Memory."""
    from .goal_dependency_readiness import lock_dependency_reads
    _,contexts=lock_dependency_reads(cur,actor,instance_id,
        _run_goal_ids(cur,actor,instance_id,run))
    return contexts


def _instruction_apply(cur,actor,command,receipt,*,dependency_contexts=None):
    if dependency_contexts is None:
        # Typed delivery admission has no surrounding Conversation fence.
        _graph_read_lock(cur,actor,command.instance_id)
        locked_run=_run(cur,actor,command.instance_id,command.run_id)
        dependency_contexts=_lock_run_dependencies(cur,actor,command.instance_id,locked_run)
    run,step=_step_admission(cur,actor,command)
    if step["executor"]!="USER":
        raise PermissionDenied("agent instruction cannot be user-delivered")
    cur.execute(
        """SELECT turn_id,response_text,delivery_status FROM conversation_responses
           WHERE response_id=%s AND conversation_id=%s
             AND user_id=%s AND instance_id=%s""",
        (command.response_id,command.conversation_id,
         actor.user_id,command.instance_id),
    )
    response=cur.fetchone()
    if (response is None or response["turn_id"]!=command.evidence_turn_id
        or response["delivery_status"]!="DELIVERED"):
        raise VersionConflict("instruction response was not acknowledged as delivered")
    cur.execute("SELECT response_lineage_current(%s,%s,%s) AS eligible",
                (command.response_id,actor.user_id,command.instance_id))
    if not cur.fetchone()["eligible"]:
        raise VersionConflict("instruction response source evidence requires reassessment")
    if step["instruction"] not in response["response_text"]:
        raise PermissionDenied("delivered response did not contain pinned instruction")
    if step["status"] in ("USER_CONFIRMED","NEEDS_REVIEW"):
        raise VersionConflict("cannot rewrite confirmed or corrected step delivery")
    after=("INSTRUCTED" if step["status"]=="NOT_STARTED" else step["status"])
    result=_evidence_step_event(
        cur,actor,command,run,step,receipt,kind="INSTRUCTION_DELIVERED",
        after=after,response_id=command.response_id,
    )
    # The event writer holds the historical scope fence at this boundary.
    cur.execute("SELECT response_lineage_current(%s,%s,%s) AS eligible",
                (command.response_id,actor.user_id,command.instance_id))
    if not cur.fetchone()["eligible"]:
        raise VersionConflict("instruction response source evidence requires reassessment")
    from .goal_dependency_readiness import require_dependency_admission
    for dependency in dependency_contexts:
        require_dependency_admission(cur,actor,dependency)
    return result


def acknowledge_procedure_instruction(connection: Connection, actor: TrustedActor,
                                      command: AcknowledgeProcedureInstructionCommand
                                      ) -> ProcedureRunResult:
    """Only an actually delivered response containing the precise step text.

    Generated or interrupted/unconfirmed speech must never count as heard.
    No user report, success, task state or tool execution is inferred.
    """
    return _command(
        connection,actor,command,"procedure.run.step.delivery.v1",lambda cur,receipt: _instruction_apply(cur,actor,command,receipt),
        result_type=ProcedureRunResult,requires_approval=False,
    )


def _correct_step_apply(cur,actor,command,receipt):
    # A corrected verified step can revoke a Task dependency. Acquire
    # the graph writer fence before the run lock, as Task admission does.
    _graph_lock(cur,actor,command.instance_id)
    run,step=_step_admission(
        cur,actor,command,allow_finished=True,
        allow_inactive_correction=True,
    )
    if step["status"] in ("NOT_STARTED","NEEDS_REVIEW","AWAITING_DECISION","SKIPPED"):
        raise VersionConflict("step has no current claim to correct")
    if step["last_step_event_id"]!=command.superseded_step_event_id:
        raise VersionConflict("step correction must cite the latest evidence")
    return _evidence_step_event(
        cur,actor,command,run,step,receipt,kind="CORRECTED",
        after="NEEDS_REVIEW",detail=command.reason.strip(),
        corrected_event_id=command.superseded_step_event_id,
    )


def correct_procedure_step(connection: Connection, actor: TrustedActor,
                           command: CorrectProcedureStepCommand) -> ProcedureRunResult:
    """Amend effective progress, preserving every old report/event."""
    return _command(
        connection,actor,command,"procedure.run.step.correct.v1",
        lambda cur,receipt:_correct_step_apply(cur,actor,command,receipt),
        result_type=ProcedureRunResult,
    )


def link_procedure_thread(connection: Connection, actor: TrustedActor,
                          command: LinkProcedureThreadCommand) -> ProcedureRunResult:
    """Link a conversation-owned thread without rewriting its focus or state."""
    def apply(cur,receipt):
        run=_run(cur,actor,command.instance_id,command.run_id)
        _expected(run,command.expected_run_version)
        cur.execute(
            """SELECT thread_id FROM dialogue_threads
               WHERE thread_id=%s AND conversation_id=%s
                 AND user_id=%s AND instance_id=%s""",
            (command.thread_id,command.conversation_id,
             actor.user_id,command.instance_id),
        )
        if cur.fetchone() is None:
            raise PermissionDenied("dialogue thread outside selected persona/conversation")
        cur.execute(
            """SELECT 1 FROM procedure_run_thread_links
               WHERE run_id=%s AND conversation_id=%s AND thread_id=%s""",
            (command.run_id,command.conversation_id,command.thread_id),
        )
        if cur.fetchone() is not None:
            raise VersionConflict("procedure run is already linked to this thread")
        event=_publish(cur,actor,command.instance_id,"procedure.run.thread.linked.v1",{
            "run_id":str(command.run_id),
            "thread_id":str(command.thread_id),
            "conversation_id":str(command.conversation_id),
        },receipt)
        cur.execute(
            """INSERT INTO procedure_run_thread_links(
                 run_id,conversation_id,thread_id,user_id,instance_id,
                 source_turn_id,event_id
               ) VALUES(%s,%s,%s,%s,%s,%s,%s)""",
            (command.run_id,command.conversation_id,command.thread_id,
             actor.user_id,command.instance_id,
             command.evidence_turn_id,event),
        )
        new=run["version"]+1
        cur.execute(
            """UPDATE procedure_runs SET version=%s,updated_at=clock_timestamp()
               WHERE run_id=%s""",(new,command.run_id),
        )
        return ProcedureRunResult(run_id=command.run_id,version=new,
                                  event_id=event,action="THREAD_LINKED")
    return _command(
        connection,actor,command,"procedure.run.thread.link.v1",apply,
        result_type=ProcedureRunResult,requires_approval=False,
    )


def _status_apply(cur,actor,command,receipt):
    run=_run(cur,actor,command.instance_id,command.run_id)
    _expected(run,command.expected_run_version)
    old=run["status"]
    statuses={
        "PAUSE":("PAUSED",("ACTIVE","NEEDS_REVIEW")),
        "RESUME":("ACTIVE",("PAUSED",)),
        "CANCEL":("CANCELLED",("ACTIVE","PAUSED","NEEDS_REVIEW")),
        "FINISH":("USER_CONFIRMED",("ACTIVE",)),
    }
    new,eligible=statuses[command.action]
    if old not in eligible:
        raise VersionConflict("invalid procedure run status transition")
    dependency_contexts=()
    if command.action=="RESUME":
        from .goal_dependency_readiness import lock_dependency_reads,require_dependency_admission
        _,dependency_contexts=lock_dependency_reads(cur,actor,command.instance_id,
            _run_goal_ids(cur,actor,command.instance_id,run))
    if command.action in ("FINISH","RESUME"):
        _require_run_goal_not_achieved(cur,actor,command.instance_id,run)
        require_current(cur,actor.user_id,command.instance_id,
                        "run" if command.action=="FINISH" else "run_base",run["run_id"])
        cur.execute(
            """SELECT status,executor FROM procedure_run_steps WHERE run_id=%s""",
            (command.run_id,),
        )
        steps=cur.fetchall()
        if command.action=="FINISH" and (not steps or any(
            not (
                (step["executor"]=="USER" and step["status"] in ("USER_CONFIRMED","SKIPPED"))
                or (step["executor"]=="AGENT" and step["status"]=="VERIFIED")
            )
            for step in steps
        )):
            raise VersionConflict("all user steps require explicit confirmation")
        if command.action=="RESUME" and any(
            step["status"]=="NEEDS_REVIEW" for step in steps
        ):
            new="NEEDS_REVIEW"
    event=_publish(cur,actor,command.instance_id,"procedure.run.status.v1",{
        "run_id":str(command.run_id),"old_status":old,
        "new_status":new,"action":command.action,
        "task_status_not_modified":True,
    },receipt)
    version=run["version"]+1
    cur.execute(
        """UPDATE procedure_runs SET status=%s,version=%s,
             updated_at=clock_timestamp() WHERE run_id=%s""",
        (new,version,command.run_id),
    )
    if command.action in ("FINISH","RESUME"):
        lock_scope(cur,actor.user_id,command.instance_id)
        require_command_source(cur,actor,command)
        require_current(cur,actor.user_id,command.instance_id,
                        "run" if command.action=="FINISH" else "run_base",run["run_id"])
        for dependency in dependency_contexts:
            require_dependency_admission(cur,actor,dependency)
    action={
        "PAUSE":"RUN_PAUSED","RESUME":"RUN_RESUMED",
        "CANCEL":"RUN_CANCELLED","FINISH":"RUN_USER_CONFIRMED",
    }[command.action]
    return ProcedureRunResult(run_id=command.run_id,version=version,
                              event_id=event,action=action)


def set_procedure_run_status(connection: Connection, actor: TrustedActor,
                             command: SetProcedureRunStatusCommand
                             ) -> ProcedureRunResult:
    def apply(cur,receipt):
        if command.action=="CANCEL":
            _graph_lock(cur,actor,command.instance_id)
        elif command.action=="RESUME":
            _graph_read_lock(cur,actor,command.instance_id)
        return _status_apply(cur,actor,command,receipt)
    return _command(
        connection,actor,command,"procedure.run.status.v1",apply,
        result_type=ProcedureRunResult,
    )


def _verified_step_current(cur,run,step):
    """Project the existing P2 accepted result, never infer from status.

    No operation locks or new admission checks: this is historical evidence
    currentness, not permission to execute or Task/Goal achievement.
    """
    if (step["executor"]!="AGENT" or step["status"]!="VERIFIED"
            or not step["evidence_current"]):
        return False
    cur.execute(
        """SELECT EXISTS (
            SELECT 1 FROM procedure_run_step_events se
            JOIN events e ON e.event_id=se.event_id AND e.user_id=se.user_id AND e.instance_id=se.instance_id
            JOIN procedure_agent_operation_authorizations a
              ON a.result_event_id=se.event_id AND a.user_id=se.user_id AND a.instance_id=se.instance_id
              AND a.run_id=se.run_id AND a.step_id=se.step_id
            JOIN operations o ON o.operation_id=a.operation_id AND o.user_id=a.user_id AND o.instance_id=a.instance_id
            JOIN procedure_agent_operation_results result
              ON result.operation_id=o.operation_id AND result.claim_generation=o.claim_generation
            WHERE se.step_event_id=%s AND se.user_id=%s AND se.instance_id=%s
              AND se.run_id=%s AND se.step_id=%s AND se.step_version=%s
              AND se.kind='VERIFIED' AND se.new_status='VERIFIED'
              AND se.step_version=a.step_version+1 AND se.run_version=a.run_version+1
              AND a.state='RECONCILED' AND a.capability=%s
              AND o.status='COMPLETED' AND o.effect_status='CONFIRMED'
              AND o.result_ref='procedure-result:'||o.operation_id::text||':'||o.claim_generation::text
              AND length(result.result_text) BETWEEN 1 AND 12000
              AND e.event_type='procedure.agent.result_accepted.v1' AND e.trust_level='TRUSTED_PLATFORM'
              AND e.payload->>'operation_id'=o.operation_id::text
              AND e.payload->>'run_id'=se.run_id::text AND e.payload->>'step_id'=se.step_id
              AND e.payload->>'step_event_id'=se.step_event_id::text
              AND e.payload->>'claim_generation'=o.claim_generation::text
              AND e.payload->>'result_ref'=o.result_ref AND e.payload->>'status'='VERIFIED'
              AND workflow_agent_grant_current(se.user_id,se.instance_id,a.operation_id)
              AND workflow_run_base_current(se.user_id,se.instance_id,se.run_id)
              AND workflow_step_event_current(se.user_id,se.instance_id,se.step_event_id)
        ) AS eligible""",
        (step["last_step_event_id"],run["user_id"],run["instance_id"],run["run_id"],
         step["step_id"],step["version"],step["capability"]))
    return bool(cur.fetchone()["eligible"])


def read_procedure_run(connection: Connection, actor: TrustedActor,
                       instance_id: UUID, run_id: UUID) -> ProcedureRunView:
    """Recover authoritative run/step progress after a restart or session gap."""
    require_idle(connection)
    _require_actor(actor)
    with connection.transaction():
        with connection.cursor(row_factory=dict_row) as cur:
            _read_selected(cur,actor,instance_id)
            run=_run(cur,actor,instance_id,run_id,lock=False)
            lock_scope(cur,actor.user_id,instance_id)
            cur.execute(
                """SELECT s.*,
                          (s.status IN ('NOT_STARTED','NEEDS_REVIEW','AWAITING_DECISION','SKIPPED') OR
                           workflow_step_event_current(s.user_id,s.instance_id,s.last_step_event_id)) AS evidence_current
                   FROM procedure_run_steps s WHERE run_id=%s ORDER BY position""",(run_id,),
            )
            rows=cur.fetchall()
            steps=tuple(ProcedureRunStepView(
                step_id=row["step_id"],position=row["position"],
                step=RenderedProcedureStep(
                    step_id=row["step_id"],instruction=row["instruction"],
                    executor=row["executor"],success_test=row["success_test"],
                    capability=row["capability"],
                ),status=row["status"],version=row["version"],
                last_step_event_id=row["last_step_event_id"],evidence_current=row["evidence_current"],
                independently_verified=_verified_step_current(cur,run,row),
            ) for row in rows)
            cur.execute(
                """SELECT conversation_id,thread_id FROM procedure_run_thread_links
                   WHERE run_id=%s ORDER BY linked_at,conversation_id,thread_id""",
                (run_id,),
            )
            links=tuple(ProcedureRunThreadLink(**x) for x in cur.fetchall())
            from .procedure_runtime_branch import read_branch
            branch=read_branch(cur,run)
            next_step=next(
                (x.step_id for x in steps if x.status not in
                 ("USER_CONFIRMED","VERIFIED","SKIPPED","AWAITING_DECISION")),None,
            )
            if branch is not None:
                # A stale branch never offers its instruction as the next
                # action. Earlier corrected steps can still be repaired.
                if next_step==branch.step_id and branch.state!="INCLUDE":
                    next_step=None
                steps=tuple(x.model_copy(update={"evidence_current":False})
                    if x.step_id==branch.step_id and branch.state=="REASSESSMENT_REQUIRED" else x
                    for x in steps)
            eligible=evidence_current(cur,actor.user_id,instance_id,"run",run_id)
            base_current=(eligible if branch is None else
                evidence_current(cur,actor.user_id,instance_id,"run_base",run_id))
            cur.execute(
                """SELECT payload FROM events WHERE event_id=%s AND user_id=%s AND instance_id=%s""",
                (run["created_event_id"],actor.user_id,instance_id))
            origin=cur.fetchone()
            raw_path=origin["payload"].get("path") if origin else None
            path=ProcedurePathView.model_validate(raw_path) if raw_path is not None else None
            if path is not None and path.selected_step_ids!=tuple(step.step_id for step in steps):
                raise VersionConflict("procedure path does not match immutable run steps")
            return ProcedureRunView(
                run_id=run_id,template_id=run["template_id"],
                template_version=run["template_version"],
                variant_id=run["variant_id"],variant_revision=run["variant_revision"],
                task_id=run["task_id"],status=run["status"],version=run["version"],
                steps=steps,thread_links=links,next_step_id=next_step if base_current else None,
                evidence_current=eligible,path=path,runtime_branch=branch,
            )


def list_procedure_runs(connection: Connection, actor: TrustedActor,
                        instance_id: UUID, *, limit: int=50
                        ) -> tuple[ProcedureRunView, ...]:
    """Bounded selected-persona run recovery, including dormant conversations.

    Keep scope explicit; use one transaction for a consistent set of handles.
    """
    require_idle(connection)
    _require_actor(actor)
    if not 1<=limit<=50:
        raise ValueError("procedure run list limit must be 1..50")
    with connection.transaction():
        with connection.cursor(row_factory=dict_row) as cur:
            _read_selected(cur,actor,instance_id)
            cur.execute(
                """SELECT run_id FROM procedure_runs
                   WHERE user_id=%s AND instance_id=%s
                   ORDER BY updated_at DESC,run_id LIMIT %s""",
                (actor.user_id,instance_id,limit),
            )
            ids=[row["run_id"] for row in cur.fetchall()]
    # Each read has its own short transaction so nothing is held during
    # inference; callers select the relevant run from the bounded handles.
    return tuple(read_procedure_run(connection,actor,instance_id,run_id)
                 for run_id in ids)
