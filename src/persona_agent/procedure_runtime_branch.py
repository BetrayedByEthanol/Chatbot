"""Explicit runtime observation decisions for one terminal USER step.

The definition and materialized steps remain immutable. Only an untouched
optional step may change membership; renewal of the same choice can restore
stale observation evidence without rewriting any earlier instruction/report.
"""
import json
from uuid import uuid4

from psycopg import Connection

from .contracts import TrustedActor
from .procedure_run_contracts import DecideRuntimeBranchCommand,ProcedureRunResult,RuntimeBranchView
from .runtime import PermissionDenied,VersionConflict
from .workflow_evidence import lock_scope,require_current,require_command_source
from .procedure_state import _command,_definition,_publish
from .task_state import _graph_read_lock
from .goal_dependency_readiness import require_dependency_admission


def branch_state(cur,run):
    if run["runtime_optional_step_id"] is None:
        return "NONE"
    cur.execute("SELECT workflow_runtime_branch_state(%s,%s,%s) AS state",
                (run["user_id"],run["instance_id"],run["run_id"]))
    return cur.fetchone()["state"]


def require_branch_step(cur,run,step_id):
    if step_id==run["runtime_optional_step_id"] and branch_state(cur,run)!="INCLUDE":
        raise VersionConflict("optional step needs a current INCLUDE decision")


def _latest(cur,run):
    cur.execute(
        """SELECT * FROM procedure_runtime_branch_decisions
           WHERE run_id=%s AND user_id=%s AND instance_id=%s ORDER BY revision DESC LIMIT 1""",
        (run["run_id"],run["user_id"],run["instance_id"]))
    return cur.fetchone()


def _prefix(cur,run):
    cur.execute(
        """SELECT s.step_id,s.status,s.last_step_event_id,e.recorded_at,
                  workflow_step_event_current(s.user_id,s.instance_id,s.last_step_event_id) AS current
           FROM procedure_run_steps s LEFT JOIN procedure_run_step_events e
             ON e.step_event_id=s.last_step_event_id AND e.run_id=s.run_id AND e.step_id=s.step_id
           WHERE s.run_id=%s AND s.user_id=%s AND s.instance_id=%s AND s.step_id<>%s
           ORDER BY s.position""",(run["run_id"],run["user_id"],run["instance_id"],
                                  run["runtime_optional_step_id"]))
    rows=cur.fetchall()
    if not rows or any(row["status"]!="USER_CONFIRMED" or not row["current"]
                       or row["recorded_at"] is None for row in rows):
        return None,None
    return {row["step_id"]:str(row["last_step_event_id"]) for row in rows},max(row["recorded_at"] for row in rows)


def _untouched(cur,run,step):
    if step["status"] not in ("AWAITING_DECISION","NOT_STARTED","SKIPPED") or step["last_step_event_id"] is not None:
        return False
    # Even generated instruction bindings count as exposed for a membership
    # change. Delivery can race a revised path; never erase that possibility.
    cur.execute(
        """SELECT EXISTS(SELECT 1 FROM procedure_run_step_events
                          WHERE run_id=%s AND step_id=%s)
                  OR EXISTS(SELECT 1 FROM procedure_guidance_responses
                          WHERE run_id=%s AND step_id=%s AND kind IN ('GUIDE','REVIEW')) AS touched""",
        (run["run_id"],step["step_id"],run["run_id"],step["step_id"]))
    return not cur.fetchone()["touched"]


def read_branch(cur,run):
    if run["runtime_optional_step_id"] is None:
        return None
    from .procedure_run_state import _step
    definition=_definition(cur,run["template_id"],run["template_version"],run["persona_id"])
    optional=definition.runtime_optional_step
    if optional is None or optional.step_id!=run["runtime_optional_step_id"]:
        raise VersionConflict("runtime optional step definition mismatch")
    prior=_latest(cur,run)
    step=_step(cur,run["run_id"],optional.step_id,lock=False)
    prefix,_=_prefix(cur,run)
    return RuntimeBranchView(step_id=optional.step_id,question=optional.question,
        revision=prior["revision"] if prior else 0,
        recorded_decision=prior["decision"] if prior else None,
        state=branch_state(cur,run),event_id=prior["event_id"] if prior else None,
        prefix_ready=prefix is not None,
        choice_change_allowed=run["status"] in ("ACTIVE","NEEDS_REVIEW")
                              and prefix is not None and _untouched(cur,run,step))


def decide_runtime_branch(connection:Connection,actor:TrustedActor,
                          command:DecideRuntimeBranchCommand)->ProcedureRunResult:
    if type(command) is not DecideRuntimeBranchCommand:
        raise TypeError("expected validated runtime branch decision")
    from .procedure_run_state import _run,_step,_expected,_lock_run_dependencies,_require_run_goal_not_achieved

    def apply(cur,receipt):
        _graph_read_lock(cur,actor,command.instance_id)
        run=_run(cur,actor,command.instance_id,command.run_id)
        _expected(run,command.expected_run_version)
        if run["runtime_optional_step_id"]!=command.step_id:
            raise PermissionDenied("step is not a declared runtime optional step")
        step=_step(cur,run["run_id"],command.step_id)
        if step["version"]!=command.expected_step_version:
            raise VersionConflict("procedure step version changed")
        prior=_latest(cur,run)
        revision=prior["revision"] if prior else 0
        if revision!=command.expected_revision:
            raise VersionConflict("runtime branch revision changed")
        same=prior is not None and prior["decision"]==command.decision
        state=branch_state(cur,run)
        if same and state==command.decision:
            raise VersionConflict("runtime branch decision unchanged")
        if (run["status"] not in ("ACTIVE","NEEDS_REVIEW")
                and not (run["status"]=="USER_CONFIRMED" and same and state=="REASSESSMENT_REQUIRED")):
            raise VersionConflict("runtime branch decision requires an ongoing run")
        if not same and not _untouched(cur,run,step):
            raise VersionConflict("cannot revise a runtime path after instruction or execution evidence")
        if step["executor"]!="USER":
            raise PermissionDenied("runtime branch does not authorize AGENT work")
        contexts=_lock_run_dependencies(cur,actor,command.instance_id,run)
        _require_run_goal_not_achieved(cur,actor,command.instance_id,run)
        require_current(cur,actor.user_id,command.instance_id,"run_base",run["run_id"])
        pins,observed_after=_prefix(cur,run)
        if pins is None:
            raise VersionConflict("runtime branch requires confirmed current prefix evidence")
        cur.execute(
            """SELECT created_at,selection_generation FROM conversation_turns
               WHERE conversation_id=%s AND turn_id=%s AND user_id=%s AND instance_id=%s""",
            (command.conversation_id,command.evidence_turn_id,actor.user_id,command.instance_id))
        source=cur.fetchone()
        if (source is None or source["created_at"]<observed_after
                or source["selection_generation"]!=command.expected_generation):
            raise VersionConflict("runtime observation must follow the confirmed prefix in the current generation")
        cur.execute(
            """SELECT 1 FROM conversation_turns WHERE conversation_id=%s AND turn_id=%s
               AND user_id=%s AND instance_id=%s AND selection_generation=%s""",
            (command.conversation_id,command.approval_turn_id,actor.user_id,command.instance_id,
             command.expected_generation))
        if cur.fetchone() is None:
            raise PermissionDenied("runtime decision approval generation changed")
        next_version=run["version"]+1
        decision_id=uuid4()
        event=_publish(cur,actor,command.instance_id,"procedure.run.branch.decided.v1",{
            "run_id":str(run["run_id"]),"step_id":step["step_id"],
            "decision_id":str(decision_id),"revision":revision+1,"run_version":next_version,
            "decision":command.decision,"prefix_step_events":pins,
            "source_turn_id":str(command.evidence_turn_id),"approval_turn_id":str(command.approval_turn_id),
            "previous_event_id":str(prior["event_id"]) if prior else None,
            "dispatch_authorized":False,"task_completion_changed":False,
        },receipt)
        cur.execute(
            """INSERT INTO procedure_runtime_branch_decisions(
                 decision_id,run_id,step_id,user_id,instance_id,revision,run_version,
                 decision,reason,prefix_step_events,source_conversation_id,source_turn_id,
                 approval_turn_id,event_id)
               VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s,%s,%s,%s)""",
            (decision_id,run["run_id"],step["step_id"],actor.user_id,command.instance_id,
             revision+1,next_version,command.decision,command.reason.strip(),json.dumps(pins),
             command.conversation_id,command.evidence_turn_id,command.approval_turn_id,event))
        next_step_version=step["version"]
        if not same:
            next_step_version+=1
            cur.execute(
                """UPDATE procedure_run_steps SET status=%s,version=%s WHERE run_id=%s AND step_id=%s""",
                ("NOT_STARTED" if command.decision=="INCLUDE" else "SKIPPED",
                 next_step_version,run["run_id"],step["step_id"]))
        cur.execute("UPDATE procedure_runs SET version=%s,updated_at=clock_timestamp() WHERE run_id=%s",
                    (next_version,run["run_id"]))
        lock_scope(cur,actor.user_id,command.instance_id)
        require_command_source(cur,actor,command)
        require_current(cur,actor.user_id,command.instance_id,"run",run["run_id"])
        for dependency in contexts:
            require_dependency_admission(cur,actor,dependency)
        return ProcedureRunResult(run_id=run["run_id"],version=next_version,event_id=event,
            action="RUNTIME_BRANCH_DECIDED",step_id=step["step_id"],step_version=next_step_version)
    return _command(connection,actor,command,"procedure.run.branch.decide.v1",apply,
                    result_type=ProcedureRunResult)
