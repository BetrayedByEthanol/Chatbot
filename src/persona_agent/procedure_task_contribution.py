"""Procedure-owned exact contribution review of a revised Task-bound AGENT method.

The immutable review event is the head. No synthetic selected strategy, new
Task, operation grant, or mutation of a pinned run. Only Background admission
uses the additional proof; independently approved Foreground work is unchanged.
"""
from uuid import UUID

from psycopg.rows import dict_row
from pydantic import ValidationError

from .conversation import _require_actor
from .goal_alignment import goal_alignment
from .goal_contribution import _signature,_pins_current
from .goal_outcome import _locked_lineage
from .goal_state import _read_selected
from .operation_contracts import require_idle
from .procedure_contracts import (
    ReviewTaskMethodContributionCommand,TaskMethodContributionView,ProcedureChangeResult,
)
from .procedure_obstacle_context import obstacle_context,obstacle_digest,latest_relevant_report
from .procedure_run_state import _run
from .procedure_state import _command,_publish
from .runtime import VersionConflict
from .task_state import _confirmation_state,_graph_read_lock,_task
from .workflow_evidence import current,lock_scope,require_command_source,source_current

_EVENT="procedure.task_method.contribution.reviewed.v1"


def _head(cur,uid,iid,run_id):
    cur.execute(
        """SELECT event_id,trust_level,payload FROM events
           WHERE user_id=%s AND instance_id=%s AND event_type=%s
             AND payload->>'run_id'=%s
           ORDER BY stream_sequence DESC LIMIT 1""",(uid,iid,_EVENT,str(run_id)))
    return cur.fetchone()


def _binding(cur,uid,iid,run_id,goal_id):
    """Read exact existing bindings; no new locks in the live P2 path."""
    cur.execute("SELECT * FROM procedure_runs WHERE run_id=%s AND user_id=%s AND instance_id=%s",
                (run_id,uid,iid))
    run=cur.fetchone()
    if not run or not run["task_id"] or not run["variant_id"] or run["variant_revision"]<2:
        return None
    cur.execute("SELECT * FROM goal_tasks WHERE task_id=%s AND user_id=%s AND instance_id=%s",
                (run["task_id"],uid,iid))
    task=cur.fetchone()
    cur.execute("SELECT * FROM personalized_procedures WHERE variant_id=%s AND user_id=%s AND instance_id=%s",
                (run["variant_id"],uid,iid))
    variant=cur.fetchone()
    if (not task or not variant or task["goal_id"]!=goal_id or task["executor"]!="AGENT"
            or variant["goal_id"] is not None or variant["strategy_id"] is not None
            or variant["current_revision"]!=run["variant_revision"]
            or variant["template_id"]!=run["template_id"]
            or variant["persona_id"]!=run["persona_id"]):
        return None
    cur.execute("SELECT * FROM goal_records WHERE goal_id=%s AND user_id=%s AND instance_id=%s",
                (goal_id,uid,iid))
    goal=cur.fetchone()
    if not goal:
        return None
    return run,task,variant,goal


def _pins(binding):
    run,task,variant,goal=binding
    return dict(run_created_event_id=str(run["created_event_id"]),task_version=task["version"],
        task_id=str(task["task_id"]),goal_id=str(goal["goal_id"]),goal_signature=_signature(goal),
        variant_id=str(variant["variant_id"]),variant_revision=variant["current_revision"],
        template_id=str(run["template_id"]),template_version=run["template_version"],
        method_sha256=run["steps_sha256"])


def _matches_command(binding,command,*,at_review):
    run,task,variant,goal=binding
    return (command.run_id==run["run_id"] and command.task_id==task["task_id"]
        and command.goal_id==goal["goal_id"] and command.variant_id==variant["variant_id"]
        and command.expected_variant_revision==variant["current_revision"]
        and command.expected_task_version==task["version"]
        and command.method_sha256==run["steps_sha256"]
        and (command.expected_run_version==run["version"] if at_review
             else command.expected_run_version<=run["version"])
        and (command.expected_goal_version==goal["version"] if at_review
             else command.expected_goal_version<=goal["version"]))


def _review_current(cur,binding,head):
    """Common contribution evidence; caller separately establishes lifecycle."""
    if not head or head["trust_level"]!="AUTHENTICATED_USER":
        return False
    run,task,variant,goal=binding
    uid,iid=goal["user_id"],goal["instance_id"]
    payload=head["payload"]
    try:
        command=ReviewTaskMethodContributionCommand.model_validate(payload["command"])
        report=UUID(payload["reviewed_report_id"]) if payload["reviewed_report_id"] else None
    except (ValidationError,ValueError,TypeError,KeyError,AttributeError):
        return False
    # A negative head stays negative even after its source is withdrawn.
    if (command.decision!="ACCEPT" or command.instance_id!=iid
            or payload.get("run_id")!=str(run["run_id"]) or payload.get("pins")!=_pins(binding)
            or payload.get("dispatch_authorized") is not False
            or not _matches_command(binding,command,at_review=False)
            or goal["status"]!="ACTIVE"):
        return False
    cur.execute(
        """SELECT 1 FROM goal_strategy_selections WHERE goal_id=%s AND user_id=%s
           AND instance_id=%s LIMIT 1""",(goal["goal_id"],uid,iid))
    if cur.fetchone():
        return False
    cur.execute(
        """SELECT 1 FROM goal_status_revisions WHERE goal_id=%s AND user_id=%s
           AND instance_id=%s AND goal_version>%s AND new_status IN ('ACHIEVED','ABANDONED')
           LIMIT 1""",(goal["goal_id"],uid,iid,command.expected_goal_version))
    if cur.fetchone():
        return False
    context=obstacle_context(cur,goal,variant)
    if (context is None or command.obstacle_context_sha256!=obstacle_digest(context)
            or report!=latest_relevant_report(cur,goal,context,command.expected_goal_version)
            or (report is not None and not _pins_current(cur,goal,(report,),require_latest=False))):
        return False
    return (command.approval_turn_id is not None
        and command.approval_turn_id!=command.evidence_turn_id
        and source_current(cur,uid,iid,command.conversation_id,command.evidence_turn_id,
                           command.approval_turn_id)
        and current(cur,uid,iid,"run",run["run_id"])
        and current(cur,uid,iid,"variant",variant["variant_id"],variant["current_revision"])
        and current(cur,uid,iid,"task_plan",task["task_id"]))


def _current(cur,binding,head):
    """Live execution contribution gate. Completion never satisfies it."""
    run,task,_,_=binding
    return (run["status"]=="ACTIVE" and task["status"]=="PLANNED"
            and not task["suspended"] and _review_current(cur,binding,head))


def _historical_completion(cur,actor,binding,head):
    """Exact completion transition, not a new execution or review grant.

    Reuse the Task owner's effective-completion DAG and latest identity.
    Only the version increment caused by acceptance is permitted. No
    fallback to another run, prior completion, or superseded review.
    """
    run,task,variant,goal=binding
    if (task["status"]!="AGENT_VERIFIED" or run["status"] not in ("ACTIVE","USER_CONFIRMED")
            or not head or head["trust_level"]!="AUTHENTICATED_USER"):
        return None
    uid,iid=goal["user_id"],goal["instance_id"]
    _,effective,_,latest=_confirmation_state(cur,actor,iid,[task["task_id"]])
    completion_id=latest.get(task["task_id"])
    if not effective.get(task["task_id"]) or completion_id is None:
        return None
    cur.execute(
        """SELECT c.task_version,c.run_version
           FROM task_agent_completions c
           JOIN procedure_run_steps s ON s.user_id=c.user_id AND s.instance_id=c.instance_id
             AND s.run_id=c.run_id AND s.step_id=c.step_id
             AND s.last_step_event_id=c.step_event_id AND s.version=c.step_version
           WHERE c.user_id=%s AND c.instance_id=%s AND c.completion_id=%s
             AND c.task_id=%s AND c.goal_id=%s AND c.run_id=%s AND c.task_version=%s
             AND c.run_version<=%s AND s.status='VERIFIED' AND s.executor='AGENT'""",
        (uid,iid,completion_id,task["task_id"],goal["goal_id"],run["run_id"],
         task["version"],run["version"]))
    proof=cur.fetchone()
    if proof is None or proof["task_version"]<2:
        return None
    # Compare immutable review pins to the exact pre-acceptance version
    # rather than changing status or weakening the live gate. The review
    # may predate run progress, but cannot postdate the accepted proof.
    prior_task=dict(task,version=proof["task_version"]-1)
    reviewed_run=dict(run,version=proof["run_version"])
    if not _review_current(cur,(reviewed_run,prior_task,variant,goal),head):
        return None
    return completion_id


def task_method_planning_state(cur,actor,iid,run_id,goal_id):
    """Planning-only contribution evidence, with separate completion pin."""
    uid=actor.user_id
    binding=_binding(cur,uid,iid,run_id,goal_id)
    head=_head(cur,uid,iid,run_id)
    if not binding:
        return "REASSESSMENT_REQUIRED",head,None
    if not head:
        return "UNREVIEWED",None,None
    if _current(cur,binding,head):
        return "CURRENT",head,None
    completion_id=_historical_completion(cur,actor,binding,head)
    if completion_id is not None:
        return "HISTORICAL_CURRENT",head,completion_id
    return "REASSESSMENT_REQUIRED",head,None


def task_method_state(cur,uid,iid,run_id,goal_id):
    """Live execution projection for ALIGN, P2 and review admission."""
    binding=_binding(cur,uid,iid,run_id,goal_id)
    head=_head(cur,uid,iid,run_id)
    if not binding:
        return "REASSESSMENT_REQUIRED",head
    if not head:
        return "UNREVIEWED",None
    return ("CURRENT" if _current(cur,binding,head) else "REASSESSMENT_REQUIRED"),head


def _lock_binding(cur,actor,iid,run_id,*,write):
    # Existing stage -> graph -> run -> Task -> Goal order; no stage writes.
    # Standalone variant can change independently: read its monotonic head
    # again after the Memory fence, rather than take a reverse variant lock.
    _graph_read_lock(cur,actor,iid)
    run=_run(cur,actor,iid,run_id,lock=write)
    if run["task_id"] is None:
        raise VersionConflict("Task method review requires a Task-bound run")
    task=_task(cur,actor,iid,run["task_id"],lock="SHARE")
    _locked_lineage(cur,actor,iid,task["goal_id"],write=False)
    return task["goal_id"]


def read_task_method_contribution(connection,actor,instance_id,run_id):
    require_idle(connection)
    _require_actor(actor)
    with connection.transaction(),connection.cursor(row_factory=dict_row) as cur:
        _read_selected(cur,actor,instance_id)
        gid=_lock_binding(cur,actor,instance_id,run_id,write=False)
        lock_scope(cur,actor.user_id,instance_id)
        binding=_binding(cur,actor.user_id,instance_id,run_id,gid)
        if binding is None:
            raise VersionConflict("Task method review requires a current revised standalone AGENT method")
        run,task,variant,goal=binding
        state,head=task_method_state(cur,actor.user_id,instance_id,run_id,gid)
        if state=="CURRENT" and goal_alignment(cur,actor.user_id,instance_id,gid)[0]!="ELIGIBLE":
            state="REASSESSMENT_REQUIRED"
        context=obstacle_context(cur,goal,variant)
        decision=head["payload"].get("command",{}).get("decision") if head else None
        return TaskMethodContributionView(run_id=run_id,run_version=run["version"],
            task_id=task["task_id"],task_version=task["version"],goal_id=gid,goal_version=goal["version"],
            variant_id=variant["variant_id"],variant_revision=variant["current_revision"],
            method_sha256=run["steps_sha256"],latest_review_id=head["event_id"] if head else None,
            latest_decision=decision if decision in ("ACCEPT","RETIRE") else None,
            obstacle_context_sha256=obstacle_digest(context),obstacles=context or (),
            obstacle_context_available=context is not None,state=state)


def review_task_method_contribution(connection,actor,command:ReviewTaskMethodContributionCommand):
    if type(command) is not ReviewTaskMethodContributionCommand:
        raise TypeError("expected validated Task method contribution review")
    def apply(cur,receipt):
        uid,iid=actor.user_id,command.instance_id
        gid=_lock_binding(cur,actor,iid,command.run_id,write=True)
        binding=_binding(cur,uid,iid,command.run_id,gid)
        if binding is None or not _matches_command(binding,command,at_review=True):
            raise VersionConflict("Task method binding or version changed")
        run,task,variant,goal=binding
        head=_head(cur,uid,iid,command.run_id)
        if (head["event_id"] if head else None)!=command.expected_previous_review_id:
            raise VersionConflict("Task method review head changed")
        cur.execute(
            """SELECT count(*) AS n FROM conversation_turns WHERE user_id=%s AND instance_id=%s
               AND conversation_id=%s AND turn_id=ANY(%s) AND selection_generation=%s""",
            (uid,iid,command.conversation_id,[command.evidence_turn_id,command.approval_turn_id],
             command.expected_generation))
        if cur.fetchone()["n"]!=2:
            raise VersionConflict("Task method review approval generation changed")
        report=None
        if command.decision=="RETIRE":
            if not head or head["payload"].get("command",{}).get("decision")!="ACCEPT":
                raise VersionConflict("retirement requires an exact accepted Task method review")
        else:
            cur.execute(
                """SELECT 1 FROM procedure_run_steps WHERE run_id=%s AND user_id=%s
                   AND instance_id=%s AND (strpos(lower(instruction),lower(%s))>0
                                        OR strpos(lower(success_test),lower(%s))>0) LIMIT 1""",
                (run["run_id"],uid,iid,command.method_quote,command.method_quote))
            if (not cur.fetchone()
                    or not any(command.goal_quote.casefold() in goal[k].casefold()
                               for k in ("desired_outcome","success_criterion"))
                    or not any(command.task_quote.casefold() in task[k].casefold()
                               for k in ("title","action_description","completion_criterion"))):
                raise VersionConflict("Task method review requires exact Goal, Task and rendered method quotes")
            context=obstacle_context(cur,goal,variant)
            if context is None or obstacle_digest(context)!=command.obstacle_context_sha256:
                raise VersionConflict("Task method obstacle context changed or exceeds budget")
            report=latest_relevant_report(cur,goal,context,goal["version"])
        # The full typed approved command is retained with exact owner pins;
        # no new projection table and no replacement of the actual run.
        event=_publish(cur,actor,iid,_EVENT,dict(run_id=str(command.run_id),
            command=command.model_dump(mode="json"),pins=_pins(binding),
            reviewed_report_id=str(report) if report else None,
            dispatch_authorized=False),receipt)
        lock_scope(cur,uid,iid)
        require_command_source(cur,actor,command)
        fresh=_binding(cur,uid,iid,command.run_id,gid)
        if fresh is None or not _matches_command(fresh,command,at_review=True):
            raise VersionConflict("Task method binding changed before review commit")
        if command.decision=="ACCEPT":
            if (goal_alignment(cur,uid,iid,gid)[0]!="ELIGIBLE"
                    or task_method_state(cur,uid,iid,command.run_id,gid)[0]!="CURRENT"):
                raise VersionConflict("Task method contribution evidence requires reassessment")
        return ProcedureChangeResult(entity_id=event,revision=command.expected_variant_revision,
            event_id=event,action="TASK_METHOD_CONTRIBUTION_REVIEWED")
    return _command(connection,actor,command,"procedure.task_method.contribution.review.v1",apply)
