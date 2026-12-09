"""Goal-owned, explicitly approved one-time closure/reopening.

A historical ACHIEVED status is an execution stop, not an irrevocable truth
claim. Effective achievement is a separate, source-qualified projection.
No cancellation, Task/Procedure mutation, or operation authorization here.
"""
from uuid import UUID,uuid4

from psycopg import Connection
from psycopg.rows import dict_row

from .contracts import TrustedActor
from .conversation import _require_actor
from .goal_contracts import (
    CloseAchievedGoalCommand,DeclareOneTimeGoalCommand,GoalCommandResult,
    GoalLifecycleView,ReopenAchievedGoalCommand,
)
from .goal_cycle_contracts import calendar_count_measure
from .goal_outcome import _assessment_current_for_scope,_goal_source_current,_locked_lineage
from .goal_state import _command,_publish,_read_selected,_version
from .operation_contracts import require_idle
from .runtime import VersionConflict
from .task_state import _confirmation_state,_graph_read_lock
from .workflow_evidence import lock_scope,require_command_source,source_current


def _scope(goal):
    return goal["goal_id"],goal["user_id"],goal["instance_id"]


def _declaration_current(cur,goal,event_id):
    if event_id is None or goal["one_time_declaration_event_id"]!=event_id:
        return False
    cur.execute(
        """SELECT event_type,trust_level,payload FROM events
           WHERE event_id=%s AND user_id=%s AND instance_id=%s""",
        (event_id,goal["user_id"],goal["instance_id"]),
    )
    event=cur.fetchone()
    if (event is None or event["event_type"]!="goal.lifecycle.one_time_declared.v1"
        or event["trust_level"]!="AUTHENTICATED_USER"):
        return False
    p=event["payload"]
    if p.get("goal_id")!=str(goal["goal_id"]) or p.get("completion_policy")!="ONE_TIME":
        return False
    try:
        conversation,source,approval=(UUID(p[k]) for k in (
            "source_conversation_id","source_turn_id","approval_turn_id"))
    except (ValueError,TypeError,KeyError,AttributeError):
        return False
    return source!=approval and source_current(
        cur,goal["user_id"],goal["instance_id"],conversation,source,approval)


def _require_nonrecurring(cur,goal):
    # Reject known recurring criteria even outside the recurring planner's
    # supported action/target budget. Existing slots are separate evidence.
    if calendar_count_measure(goal["desired_outcome"],goal["success_criterion"])[0] is not None:
        raise VersionConflict("recurring Goal cannot be declared or closed as one-time")
    cur.execute(
        """SELECT 1 FROM goal_recurring_task_slots
           WHERE goal_id=%s AND user_id=%s AND instance_id=%s LIMIT 1""",_scope(goal))
    if cur.fetchone() is not None:
        raise VersionConflict("Goal has recurring occurrence history")


def _require_current_origin(cur,lineage):
    if any(not _goal_source_current(cur,g) for g in lineage):
        raise VersionConflict("Goal origin requires reassessment")


def _locked(cur,who,cmd):
    # Shared graph fence excludes task evidence/priority changes and
    # Procedure corrections, without taking any Operation row lock.
    # Goal row locks serialize direct admission and evidence revisions.
    _graph_read_lock(cur,who,cmd.instance_id)
    lineage=_locked_lineage(cur,who,cmd.instance_id,cmd.goal_id,write=True)
    _version(lineage[0],cmd.expected_goal_version)
    return lineage


def declare_one_time_goal(connection:Connection,actor:TrustedActor,
                          command:DeclareOneTimeGoalCommand)->GoalCommandResult:
    if type(command) is not DeclareOneTimeGoalCommand:
        raise TypeError("expected one-time declaration contract")
    def apply(cur,who,cmd,receipt):
        lineage=_locked(cur,who,cmd)
        goal=lineage[0]
        if goal["status"] not in ("ACTIVE","PAUSED"):
            raise VersionConflict("Goal cannot be classified in its terminal state")
        _require_nonrecurring(cur,goal)
        if _declaration_current(cur,goal,goal["one_time_declaration_event_id"]):
            raise VersionConflict("Goal already has a current one-time declaration")
        version=goal["version"]+1
        evt=_publish(cur,who,cmd.instance_id,"goal.lifecycle.one_time_declared.v1",{
            "goal_id":str(cmd.goal_id),"goal_version":version,"completion_policy":"ONE_TIME",
            "previous_declaration_event_id":str(goal["one_time_declaration_event_id"])
                if goal["one_time_declaration_event_id"] else None,
            "source_conversation_id":str(cmd.conversation_id),
            "source_turn_id":str(cmd.evidence_turn_id),"approval_turn_id":str(cmd.approval_turn_id),
            "dispatch_authorized":False,
        },receipt)
        cur.execute(
            """UPDATE goal_records SET one_time_declaration_event_id=%s,version=%s,
                 updated_at=clock_timestamp()
               WHERE goal_id=%s AND user_id=%s AND instance_id=%s""",
            (evt,version,*_scope(goal)))
        lock_scope(cur,who.user_id,cmd.instance_id)
        require_command_source(cur,who,cmd)
        _require_current_origin(cur,lineage)
        return GoalCommandResult(goal_id=cmd.goal_id,goal_version=version,event_id=evt,
                                 entity_id=cmd.goal_id,action="ONE_TIME_DECLARED")
    return _command(connection,actor,command,"goal.lifecycle.declare_one_time.v1",apply)


def _latest_assessment(cur,goal):
    cur.execute(
        """SELECT * FROM goal_outcome_assessments
           WHERE goal_id=%s AND user_id=%s AND instance_id=%s
           ORDER BY goal_version DESC LIMIT 1""",_scope(goal))
    return cur.fetchone()


def _latest_closure(cur,goal):
    cur.execute(
        """SELECT c.* FROM goal_achievement_closures c
           WHERE c.goal_id=%s AND c.user_id=%s AND c.instance_id=%s
             AND NOT EXISTS (SELECT 1 FROM goal_achievement_reopenings r
                             WHERE r.closure_id=c.closure_id)
           ORDER BY c.goal_version DESC LIMIT 1""",_scope(goal))
    return cur.fetchone()


def _newer_reports(cur,goal,version):
    cur.execute(
        """SELECT 1 FROM goal_evidence WHERE goal_id=%s AND user_id=%s AND instance_id=%s
             AND goal_version>%s LIMIT 1""",(*_scope(goal),version))
    return cur.fetchone() is not None


def _met_assessment(cur,actor,lineage,assessment_id):
    return _met_assessment_for_scope(cur,actor.user_id,lineage,assessment_id)


def _met_assessment_for_scope(cur,user_id,lineage,assessment_id):
    goal=lineage[0]
    row=_latest_assessment(cur,goal)
    if (row is None or row["assessment_id"]!=assessment_id or row["disposition"]!="MET"
        or row["basis"] not in ("USER_REPORTS","VERIFIED_AGENT_TASK")
        or _newer_reports(cur,goal,row["goal_version"])):
        return None
    return row if _assessment_current_for_scope(cur,user_id,lineage,row) else None



def _require_retired_work(cur,actor,goal):
    # First slice closes leaf goals only: no inferred retirement of a child,
    # no cascade, no hidden pending task or still-running external effect.
    cur.execute(
        """SELECT 1 FROM goal_records WHERE parent_goal_id=%s AND user_id=%s
           AND instance_id=%s LIMIT 1""",_scope(goal))
    if cur.fetchone() is not None:
        raise VersionConflict("Goal closure with child goals requires separate retirement semantics")
    cur.execute(
        """SELECT task_id,status,exclusive_only FROM goal_tasks
           WHERE goal_id=%s AND user_id=%s AND instance_id=%s LIMIT 65""",_scope(goal))
    rows=cur.fetchall()
    if len(rows)>64 or any(r["exclusive_only"] or r["status"] not in (
        "CANCELLED","USER_CONFIRMED","AGENT_VERIFIED") for r in rows):
        raise VersionConflict("Goal has outstanding Task work; resolve it through the Task owner")
    # Require explicit effective completion or cancellation, not merely a
    # historical completion status with revoked prerequisite evidence.
    ids=[r["task_id"] for r in rows if r["status"]!="CANCELLED"]
    _,effective,_,_=_confirmation_state(cur,actor,goal["instance_id"],ids)
    if any(not effective.get(t) for t in ids):
        raise VersionConflict("Goal has Task evidence requiring reassessment")
    cur.execute(
        """SELECT 1 FROM procedure_runs r LEFT JOIN goal_tasks t
             ON t.task_id=r.task_id AND t.user_id=r.user_id AND t.instance_id=r.instance_id
           LEFT JOIN personalized_procedures p
             ON p.variant_id=r.variant_id AND p.user_id=r.user_id AND p.instance_id=r.instance_id
           WHERE (t.goal_id=%s OR p.goal_id=%s) AND r.user_id=%s AND r.instance_id=%s
             AND r.status NOT IN ('CANCELLED','USER_CONFIRMED') LIMIT 1""",
        (goal["goal_id"],*_scope(goal)))
    if cur.fetchone() is not None:
        raise VersionConflict("Goal has outstanding Procedure runs; finish or cancel them explicitly")
    # Read, do not lock or change Operations. A still-open operation or
    # unknown outcome is not silently cancelled/accepted by Goal closure.
    cur.execute(
        """SELECT 1 FROM operations o JOIN goal_tasks t
             ON t.task_id=o.task_id AND t.user_id=o.user_id AND t.instance_id=o.instance_id
           WHERE t.goal_id=%s AND t.user_id=%s AND t.instance_id=%s
             AND o.status NOT IN ('COMPLETED','FAILED','CANCELLED','BLOCKED')
           UNION ALL
           SELECT 1 FROM goal_autonomy_jobs j JOIN operations o ON o.operation_id=j.operation_id
             AND o.user_id=j.user_id AND o.instance_id=j.instance_id
           WHERE j.goal_id=%s AND j.user_id=%s AND j.instance_id=%s
             AND o.status NOT IN ('COMPLETED','FAILED','CANCELLED','BLOCKED')
           LIMIT 1""",(*_scope(goal),*_scope(goal)))
    if cur.fetchone() is not None:
        raise VersionConflict("Goal has unsettled operations; resolve through P0")


def _status_revision(cur,who,cmd,goal,version,event,new_status):
    cur.execute(
        """INSERT INTO goal_status_revisions(revision_id,goal_id,user_id,instance_id,
               goal_version,old_status,new_status,source_conversation_id,source_turn_id,source_quote,event_id)
           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
        (uuid4(),cmd.goal_id,who.user_id,cmd.instance_id,version,goal["status"],
         new_status,cmd.conversation_id,cmd.evidence_turn_id,cmd.evidence_quote,event))
    cur.execute(
        """UPDATE goal_records SET status=%s,version=%s,updated_at=clock_timestamp()
           WHERE goal_id=%s AND user_id=%s AND instance_id=%s""",
        (new_status,version,*_scope(goal)))


def close_achieved_goal(connection:Connection,actor:TrustedActor,
                        command:CloseAchievedGoalCommand)->GoalCommandResult:
    if type(command) is not CloseAchievedGoalCommand:
        raise TypeError("expected Goal closure contract")
    def apply(cur,who,cmd,receipt):
        from .goal_dependency_readiness import lock_dependency_admission,require_dependency_admission
        _graph_read_lock(cur,who,cmd.instance_id)
        lineage,dependency_context=lock_dependency_admission(cur,who,cmd.instance_id,cmd.goal_id)
        goal=lineage[0]
        _version(goal,cmd.expected_goal_version)
        if goal["status"] not in ("ACTIVE","PAUSED") or any(
            g["status"]!="ACTIVE" for g in lineage[1:]):
            raise VersionConflict("Goal or ancestry not eligible for closure")
        _require_nonrecurring(cur,goal)
        if not _declaration_current(cur,goal,goal["one_time_declaration_event_id"]):
            raise VersionConflict("Goal requires a current explicit one-time declaration")
        row=_met_assessment(cur,who,lineage,cmd.assessment_id)
        if row is None:
            raise VersionConflict("Goal closure requires latest current MET assessment")
        cur.execute(
            """SELECT 1 FROM goal_achievement_reopenings
               WHERE goal_id=%s AND user_id=%s AND instance_id=%s
                 AND goal_version>=%s LIMIT 1""",(*_scope(goal),row["goal_version"]))
        if cur.fetchone() is not None:
            raise VersionConflict("Goal requires fresh assessment after reopening")
        _require_retired_work(cur,who,goal)
        closure=uuid4()
        version=goal["version"]+1
        evt=_publish(cur,who,cmd.instance_id,"goal.status.changed.v1",{
            "goal_id":str(cmd.goal_id),"old_status":goal["status"],"new_status":"ACHIEVED",
            "version":version,"closure_id":str(closure),"assessment_id":str(cmd.assessment_id),
            "source_turn_id":str(cmd.evidence_turn_id),"approval_turn_id":str(cmd.approval_turn_id),
            "dispatch_authorized":False,
        },receipt)
        cur.execute(
            """INSERT INTO goal_achievement_closures(closure_id,goal_id,user_id,instance_id,
               goal_version,assessment_id,declaration_event_id,old_status,source_conversation_id,
               source_turn_id,approval_turn_id,event_id)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (closure,*_scope(goal),version,cmd.assessment_id,goal["one_time_declaration_event_id"],
             goal["status"],cmd.conversation_id,cmd.evidence_turn_id,cmd.approval_turn_id,evt))
        _status_revision(cur,who,cmd,goal,version,evt,"ACHIEVED")
        lock_scope(cur,who.user_id,cmd.instance_id)
        require_command_source(cur,who,cmd)
        if (not _declaration_current(cur,goal,goal["one_time_declaration_event_id"])
            or _met_assessment(cur,who,lineage,cmd.assessment_id) is None):
            raise VersionConflict("Goal achievement evidence changed before closure")
        _require_retired_work(cur,who,goal)
        require_dependency_admission(cur,who,dependency_context)
        return GoalCommandResult(goal_id=cmd.goal_id,goal_version=version,event_id=evt,
                                 entity_id=closure,action="GOAL_ACHIEVED")
    return _command(connection,actor,command,"goal.lifecycle.close_achieved.v1",apply)


def reopen_achieved_goal(connection:Connection,actor:TrustedActor,
                         command:ReopenAchievedGoalCommand)->GoalCommandResult:
    if type(command) is not ReopenAchievedGoalCommand:
        raise TypeError("expected Goal reopening contract")
    def apply(cur,who,cmd,receipt):
        lineage=_locked(cur,who,cmd)
        goal=lineage[0]
        closure=_latest_closure(cur,goal)
        if (goal["status"]!="ACHIEVED" or closure is None or closure["closure_id"]!=cmd.closure_id
            or any(g["status"]!="ACTIVE" for g in lineage[1:])):
            raise VersionConflict("reopening requires current closure and active ancestors")
        # No Task, Run, operation, strategy or old evidence is revived by
        # this transition. Explicit prior correction may have made a task
        # PLANNED, but any new operation still needs fresh owner authority.
        reopening=uuid4()
        version=goal["version"]+1
        evt=_publish(cur,who,cmd.instance_id,"goal.status.changed.v1",{
            "goal_id":str(cmd.goal_id),"old_status":"ACHIEVED","new_status":"ACTIVE",
            "version":version,"closure_id":str(cmd.closure_id),"reopening_id":str(reopening),
            "reason":cmd.reason.strip(),"source_turn_id":str(cmd.evidence_turn_id),
            "approval_turn_id":str(cmd.approval_turn_id),"dispatch_authorized":False,
        },receipt)
        cur.execute(
            """INSERT INTO goal_achievement_reopenings(reopening_id,closure_id,goal_id,user_id,
               instance_id,goal_version,reason,source_conversation_id,source_turn_id,approval_turn_id,event_id)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (reopening,cmd.closure_id,*_scope(goal),version,cmd.reason.strip(),
             cmd.conversation_id,cmd.evidence_turn_id,cmd.approval_turn_id,evt))
        _status_revision(cur,who,cmd,goal,version,evt,"ACTIVE")
        lock_scope(cur,who.user_id,cmd.instance_id)
        require_command_source(cur,who,cmd)
        _require_current_origin(cur,lineage)
        return GoalCommandResult(goal_id=cmd.goal_id,goal_version=version,event_id=evt,
                                 entity_id=reopening,action="GOAL_REOPENED")
    return _command(connection,actor,command,"goal.lifecycle.reopen_achieved.v1",apply)


def _lifecycle_projection(cur,actor,lineage):
    return _lifecycle_projection_for_scope(cur,actor.user_id,lineage)


def _lifecycle_projection_for_scope(cur,user_id,lineage):
    """Shared local achievement predicate; caller holds Task graph, Goal and Memory fences.

    Relationship readiness is a separate projection. Never recursively call
    a public lifecycle read or equate historical ACHIEVED with satisfaction.
    """
    goal=lineage[0]
    goal_id=goal["goal_id"]
    instance_id=goal["instance_id"]
    declared=goal["one_time_declaration_event_id"]
    declaration_current=_declaration_current(cur,goal,declared)
    base=dict(goal_id=goal_id,goal_version=goal["version"],status=goal["status"],
              completion_policy="ONE_TIME" if declared else "UNSPECIFIED",
              declaration_current=declaration_current)
    if goal["status"]!="ACHIEVED":
        return GoalLifecycleView(**base)
    closure=_latest_closure(cur,goal)
    if closure is None:
        return GoalLifecycleView(**base,needs_reassessment=True)
    row=(_met_assessment_for_scope(cur,user_id,lineage,closure["assessment_id"])
         if declaration_current and closure["declaration_event_id"]==declared
         and source_current(cur,user_id,instance_id,
             closure["source_conversation_id"],closure["source_turn_id"],closure["approval_turn_id"])
         else None)
    return GoalLifecycleView(**base,closure_id=closure["closure_id"],
        assessment_id=closure["assessment_id"],effective_achievement=row is not None,
        needs_reassessment=row is None,
        epistemic_status=({"USER_REPORTS":"USER_CONFIRMED",
            "VERIFIED_AGENT_TASK":"INDEPENDENTLY_VERIFIED"}[row["basis"]] if row else "UNKNOWN"))


def read_goal_lifecycle(connection:Connection,actor:TrustedActor,instance_id:UUID,
                        goal_id:UUID)->GoalLifecycleView:
    require_idle(connection)
    _require_actor(actor)
    with connection.transaction():
        with connection.cursor(row_factory=dict_row) as cur:
            _read_selected(cur,actor,instance_id)
            _graph_read_lock(cur,actor,instance_id)
            lineage=_locked_lineage(cur,actor,instance_id,goal_id,write=False)
            goal=lineage[0]
            lock_scope(cur,actor.user_id,instance_id)
            return _lifecycle_projection(cur,actor,lineage)
