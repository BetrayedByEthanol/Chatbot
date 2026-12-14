"""Goal-owned closed-window assessments; never Task or Goal closure by count.

User report semantics are explicitly reviewed, not inferred. The first
independent measure is a deliberately opt-in one-time registered result,
matching the Goal's own approved objective and criterion. All other
independent measures fail closed. No LLM, external call or new scheduler.
"""
from hashlib import sha256
from uuid import UUID,uuid4

from psycopg import Connection
from psycopg.rows import dict_row

from .contracts import TrustedActor
from .conversation import _require_actor
from .goal_contracts import (
    GoalAgentCompletionPin,GoalCommandResult,GoalOutcomeView,
    ReadGoalOutcome,ReviewGoalOutcomeCommand,ReviewRecurringGoalOutcomeCommand,
)
from .goal_state import _MAX_SUBGOAL_DEPTH,_command,_goal,_goal_for_scope,_publish,_read_selected,_version
from .operation_contracts import require_idle
from .runtime import PermissionDenied,VersionConflict
from .task_outcome_contracts import TextStatisticsCriterion
from .task_state import _confirmation_state_for_scope,_graph_read_lock
from .workflow_evidence import lock_scope,require_command_source,source_current

ONE_TIME_TEXT_STATISTICS_OUTCOME="Obtain one exact text.statistics.v1 result for the specified input."
MAX_REPORT_PINS=16


def one_time_text_statistics_goal_fields(criterion:TextStatisticsCriterion)->dict[str,str]:
    """Use these exact fields BEFORE Goal creation/approval, never reclassify prose."""
    rendered=criterion.render()
    if len(rendered)>600:
        raise ValueError("criterion exceeds the Goal success criterion bound")
    return dict(desired_outcome=ONE_TIME_TEXT_STATISTICS_OUTCOME,success_criterion=rendered)


def _digest(value:str)->str:
    return sha256(value.encode("utf-8")).hexdigest()


def _read_lineage(cur,actor,instance_id,goal_id):
    return _read_lineage_for_scope(cur,actor.user_id,instance_id,goal_id)


def _read_lineage_for_scope(cur,user_id,instance_id,goal_id):
    """Read bounded ancestry identities before acquiring any Goal row lock."""
    cur.execute(
        """WITH RECURSIVE chain AS (
               SELECT goal_id,parent_goal_id,depth,0 AS distance
               FROM goal_records WHERE goal_id=%s AND user_id=%s AND instance_id=%s
               UNION ALL
               SELECT g.goal_id,g.parent_goal_id,g.depth,c.distance+1
               FROM chain c JOIN goal_records g ON g.goal_id=c.parent_goal_id
               WHERE g.user_id=%s AND g.instance_id=%s AND c.distance<%s
           ) SELECT * FROM chain ORDER BY distance""",
        (goal_id,user_id,instance_id,user_id,instance_id,_MAX_SUBGOAL_DEPTH),
    )
    chain=cur.fetchall()
    if not chain:
        raise PermissionDenied("Goal assessment outside authenticated scope")
    if (chain[-1]["parent_goal_id"] is not None
        or chain[0]["depth"]!=len(chain)-1
        or len({row["goal_id"] for row in chain})!=len(chain)):
        raise VersionConflict("invalid Goal assessment ancestry")
    return chain



def _lock_lineage_with_goals(cur,actor,instance_id,chain,*,write,additional_ids=()):
    return _lock_lineage_for_scope(cur,actor.user_id,instance_id,chain,write=write,additional_ids=additional_ids)


def _lock_lineage_for_scope(cur,user_id,instance_id,chain,*,write,additional_ids=()):
    """Lock the ancestry and any prerequisite roots in one UUID order."""
    goal_id=chain[0]["goal_id"]
    ids={row["goal_id"] for row in chain}|set(additional_ids)
    locked={gid:_goal_for_scope(cur,user_id,instance_id,gid,
                      lock="UPDATE" if write and gid==goal_id else "SHARE")
            for gid in sorted(ids)}
    lineage=tuple(locked[row["goal_id"]] for row in chain)
    for i,(before,after) in enumerate(zip(chain,lineage)):
        if (before["parent_goal_id"]!=after["parent_goal_id"]
            or before["depth"]!=after["depth"] or after["depth"]!=len(lineage)-i-1):
            raise VersionConflict("Goal assessment ancestry changed")
    return lineage,locked



def _locked_lineage(cur,actor,instance_id,goal_id,*,write):
    """Existing local outcome fence; independent of dependency readiness."""
    chain=_read_lineage(cur,actor,instance_id,goal_id)
    lineage,_=_lock_lineage_with_goals(cur,actor,instance_id,chain,write=write)
    return lineage


def _window_current(cur,goal,window)->bool:
    cur.execute("SELECT clock_timestamp() AS now")
    now=cur.fetchone()["now"]
    return (goal["created_at"]<=window.start_at<window.end_at<=now
        and (goal["evaluation_start_at"] is None or window.start_at>=goal["evaluation_start_at"])
        and (goal["evaluation_end_at"] is None or window.end_at<=goal["evaluation_end_at"])
        and (goal["target_at"] is None or window.end_at<=goal["target_at"]))


def _goal_source_current(cur,goal)->bool:
    """Direct USER-approved goal provenance only; delegated review is later work."""
    if goal["creation_authority"]!="USER_APPROVED":
        return False
    if goal.get("admin_approval_id") is not None:
        from .goal_admin import admin_origin_current
        return admin_origin_current(cur,goal)
    cur.execute(
        """SELECT event_type,trust_level,payload FROM events
           WHERE event_id=%s AND user_id=%s AND instance_id=%s""",
        (goal["created_event_id"],goal["user_id"],goal["instance_id"]),
    )
    event=cur.fetchone()
    if (event is None or event["event_type"]!="goal.created.v1"
        or event["trust_level"]!="AUTHENTICATED_USER"):
        return False
    payload=event["payload"]
    if (payload.get("goal_id")!=str(goal["goal_id"]) or payload.get("user_approved") is not True
        or payload.get("source_turn_id")!=str(goal["source_turn_id"])):
        return False
    try:
        approval=UUID(payload["approval_turn_id"])
    except (KeyError,ValueError,TypeError,AttributeError):
        return False
    from .goal_conversation import approved_conversation_origin_current
    return (source_current(cur,goal["user_id"],goal["instance_id"],
                          goal["source_conversation_id"],goal["source_turn_id"],approval)
            and approved_conversation_origin_current(cur,goal["user_id"],goal["instance_id"],
                          goal["goal_id"],goal["source_turn_id"],approval))


def _report_ids(cur,goal,window):
    """Pin all current direct reports in the observation window, not a count.

    Evidence uses authenticated source-turn time, not an inferred date of
    the real-world event. Missing evidence does not establish NOT_MET.
    """
    cur.execute(
        """SELECT e.evidence_id FROM goal_evidence e
           JOIN conversation_turns t ON t.turn_id=e.source_turn_id
             AND t.conversation_id=e.source_conversation_id
             AND t.user_id=e.user_id AND t.instance_id=e.instance_id
           JOIN events ev ON ev.event_id=e.event_id AND ev.user_id=e.user_id
             AND ev.instance_id=e.instance_id
           WHERE e.goal_id=%s AND e.user_id=%s AND e.instance_id=%s
             AND t.created_at>=%s AND t.created_at<%s
             AND ev.event_type='goal.evidence.recorded.v1' AND ev.trust_level='AUTHENTICATED_USER'
             AND ev.payload->>'evidence_id'=e.evidence_id::text
             AND ev.payload->>'goal_id'=e.goal_id::text
             AND ev.payload->>'source_turn_id'=e.source_turn_id::text
             AND goal_evidence_current(e.user_id,e.instance_id,e.goal_id,ARRAY[e.evidence_id])
             AND workflow_source_current(e.user_id,e.instance_id,e.source_conversation_id,e.source_turn_id,NULL)
           ORDER BY e.evidence_id LIMIT %s""",
        (goal["goal_id"],goal["user_id"],goal["instance_id"],
         window.start_at,window.end_at,MAX_REPORT_PINS+1),
    )
    rows=cur.fetchall()
    if len(rows)>MAX_REPORT_PINS:
        return None
    return tuple(row["evidence_id"] for row in rows)


def _agent_evidence_current(cur,actor,goal,window,pin)->bool:
    return _agent_evidence_current_for_scope(cur,actor.user_id,goal,window,pin)


def _agent_evidence_current_for_scope(cur,user_id,goal,window,pin):
    if goal["desired_outcome"]!=ONE_TIME_TEXT_STATISTICS_OUTCOME:
        return False
    cur.execute(
        """SELECT t.completion_criterion,c.criterion_sha256,result.recorded_at AS result_at
           FROM task_agent_completions c
           JOIN goal_tasks t ON t.task_id=c.task_id AND t.goal_id=c.goal_id
             AND t.user_id=c.user_id AND t.instance_id=c.instance_id
           JOIN procedure_agent_operation_results result ON result.operation_id=c.operation_id
             AND result.claim_generation=c.claim_generation
           WHERE c.completion_id=%s AND c.task_id=%s AND c.goal_id=%s
             AND c.user_id=%s AND c.instance_id=%s
             AND t.status='AGENT_VERIFIED' AND t.executor='AGENT'""",
        (pin.completion_id,pin.task_id,goal["goal_id"],goal["user_id"],goal["instance_id"]),
    )
    row=cur.fetchone()
    if (row is None or row["completion_criterion"]!=goal["success_criterion"]
        or row["criterion_sha256"]!=_digest(goal["success_criterion"])
        or not window.start_at<=row["result_at"]<window.end_at):
        return False
    _,effective,_,ids=_confirmation_state_for_scope(cur,user_id,goal["instance_id"],[pin.task_id])
    return bool(effective.get(pin.task_id) and ids.get(pin.task_id)==pin.completion_id)



def _latest(cur,goal,window):
    cur.execute(
        """SELECT * FROM goal_outcome_assessments
           WHERE goal_id=%s AND user_id=%s AND instance_id=%s
             AND window_start_at=%s AND window_end_at=%s
           ORDER BY goal_version DESC LIMIT 1""",
        (goal["goal_id"],goal["user_id"],goal["instance_id"],window.start_at,window.end_at),
    )
    return cur.fetchone()


def _pinned_reports(cur,row):
    cur.execute(
        """SELECT evidence_id FROM goal_outcome_report_pins
           WHERE assessment_id=%s AND goal_id=%s AND user_id=%s AND instance_id=%s
           ORDER BY evidence_id""",
        (row["assessment_id"],row["goal_id"],row["user_id"],row["instance_id"]),
    )
    return tuple(r["evidence_id"] for r in cur.fetchall())


def _pin(row):
    return (GoalAgentCompletionPin(task_id=row["task_id"],completion_id=row["completion_id"])
            if row["completion_id"] is not None else None)


def _evidence_current(cur,actor,lineage,window,report_ids,agent_pin):
    return _evidence_current_for_scope(cur,actor.user_id,lineage,window,report_ids,agent_pin)


def _evidence_current_for_scope(cur,user_id,lineage,window,report_ids,agent_pin):
    # Direct user-approved goal and all ancestors must remain source-current,
    # and the interval must be contained in every approved window.
    if any(not _window_current(cur,goal,window) or not _goal_source_current(cur,goal)
           for goal in lineage):
        return False
    goal=lineage[0]
    actual=_report_ids(cur,goal,window)
    if actual is None or set(actual)!=set(report_ids):
        return False
    if agent_pin is not None:
        return not actual and _agent_evidence_current_for_scope(cur,user_id,goal,window,agent_pin)
    return True



def _assessment_current(cur,actor,lineage,row):
    return _assessment_current_for_scope(cur,actor.user_id,lineage,row)


def _assessment_current_for_scope(cur,user_id,lineage,row):
    """Shared exact-assessment predicate; caller owns Goal/graph/Memory fences."""
    from .goal_contracts import GoalOutcomeWindow
    goal=lineage[0]
    cur.execute("SELECT workflow_retention_dependency(%s,%s,%s,NULL,'goal_assessment') AS blocked",
                (user_id,goal["instance_id"],row["assessment_id"]))
    if cur.fetchone()["blocked"]:
        return False
    window=GoalOutcomeWindow(start_at=row["window_start_at"],end_at=row["window_end_at"])
    reports=_pinned_reports(cur,row)
    pin=_pin(row)
    if row["basis"]=="RECURRING_USER_COUNT":
        from .goal_recurring_assessment import snapshot_current_for_scope
        return snapshot_current_for_scope(cur,user_id,lineage,row,window,reports)
    return (row["objective_sha256"]==_digest(goal["desired_outcome"])
        and row["criterion_sha256"]==_digest(goal["success_criterion"])
        and source_current(cur,user_id,goal["instance_id"],
              row["source_conversation_id"],row["source_turn_id"],row["approval_turn_id"])
        and _evidence_current_for_scope(cur,user_id,lineage,window,reports,pin))



def review_goal_outcome(connection:Connection,actor:TrustedActor,
                        command:ReviewGoalOutcomeCommand)->GoalCommandResult:
    if type(command) not in (ReviewGoalOutcomeCommand,ReviewRecurringGoalOutcomeCommand):
        raise TypeError("expected validated Goal review contract")
    def apply(cur,who,cmd,receipt):
        # Shared Task graph fence serializes all relevant Task/Procedure
        # corrections. Goal owner holds the target row exclusively to
        # serialize new evidence and same-window review revisions.
        _graph_read_lock(cur,who,cmd.instance_id)
        lineage=_locked_lineage(cur,who,cmd.instance_id,cmd.goal_id,write=True)
        goal=lineage[0]
        _version(goal,cmd.expected_goal_version)
        previous=_latest(cur,goal,cmd.window)
        previous_id=previous["assessment_id"] if previous else None
        if previous_id!=cmd.expected_previous_assessment_id:
            raise VersionConflict("review must explicitly supersede the latest assessment for this window")
        recurring=isinstance(cmd,ReviewRecurringGoalOutcomeCommand)
        metric=None
        if recurring:
            from .goal_recurring_assessment import require_snapshot
            metric=require_snapshot(cur,who,lineage,cmd)
        elif not _evidence_current(cur,who,lineage,cmd.window,cmd.report_ids,cmd.agent_completion):
            raise VersionConflict("Goal outcome evidence or approved window requires reassessment")
        assessment=uuid4()
        version=goal["version"]+1
        evt=_publish(cur,who,cmd.instance_id,"goal.outcome.reviewed.v1",{
            "goal_id":str(cmd.goal_id),"assessment_id":str(assessment),
            "goal_version":version,"basis":cmd.basis,"disposition":cmd.disposition,
            "window_start_at":cmd.window.start_at.isoformat(),
            "window_end_at":cmd.window.end_at.isoformat(),
            "report_ids":[str(i) for i in cmd.report_ids],
            "completion_id":str(cmd.agent_completion.completion_id) if cmd.agent_completion else None,
            "previous_assessment_id":str(previous_id) if previous_id else None,
            "source_turn_id":str(cmd.evidence_turn_id),"approval_turn_id":str(cmd.approval_turn_id),
            "goal_completion_changed":False,"dispatch_authorized":False,
            **({"recurring_metric_sha256":metric.digest()} if metric is not None else {}),
        },receipt)
        cur.execute(
            """INSERT INTO goal_outcome_assessments(
                 assessment_id,goal_id,user_id,instance_id,goal_version,
                 window_start_at,window_end_at,disposition,basis,objective_sha256,criterion_sha256,
                 task_id,completion_id,previous_assessment_id,source_conversation_id,
                 source_turn_id,approval_turn_id,event_id,recurring_metric,recurring_metric_sha256)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s)""",
            (assessment,cmd.goal_id,who.user_id,cmd.instance_id,version,
             cmd.window.start_at,cmd.window.end_at,cmd.disposition,cmd.basis,
             _digest(goal["desired_outcome"]),_digest(goal["success_criterion"]),
             cmd.agent_completion.task_id if cmd.agent_completion else None,
             cmd.agent_completion.completion_id if cmd.agent_completion else None,
             previous_id,cmd.conversation_id,cmd.evidence_turn_id,cmd.approval_turn_id,evt,
             metric.model_dump_json() if metric is not None else None,
             metric.digest() if metric is not None else None),
        )
        for evidence_id in sorted(cmd.report_ids):
            cur.execute(
                """INSERT INTO goal_outcome_report_pins(
                     assessment_id,goal_id,user_id,instance_id,evidence_id)
                   VALUES (%s,%s,%s,%s,%s)""",
                (assessment,cmd.goal_id,who.user_id,cmd.instance_id,evidence_id),
            )
        cur.execute(
            """UPDATE goal_records SET version=%s,updated_at=clock_timestamp()
               WHERE goal_id=%s AND user_id=%s AND instance_id=%s""",
            (version,cmd.goal_id,who.user_id,cmd.instance_id),
        )
        # Memory owner commits under its existing revision fence. Revalidate
        # all inputs late; receipt, event/outbox, assessment and version roll
        # back together if the review or its evidence has been withdrawn.
        lock_scope(cur,who.user_id,cmd.instance_id)
        require_command_source(cur,who,cmd)
        if recurring:
            if require_snapshot(cur,who,lineage,cmd)!=metric:
                raise VersionConflict("recurring metric evidence changed before commit")
        elif not _evidence_current(cur,who,lineage,cmd.window,cmd.report_ids,cmd.agent_completion):
            raise VersionConflict("Goal outcome evidence changed before commit")
        return GoalCommandResult(goal_id=cmd.goal_id,goal_version=version,
            event_id=evt,entity_id=assessment,action="OUTCOME_REVIEWED")
    return _command(connection,actor,command,"goal.outcome.review.v1",apply)


def read_goal_outcome(connection:Connection,actor:TrustedActor,
                      command:ReadGoalOutcome)->GoalOutcomeView:
    require_idle(connection)
    _require_actor(actor)
    if type(command) is not ReadGoalOutcome:
        raise TypeError("expected validated Goal outcome read")
    with connection.transaction():
        with connection.cursor(row_factory=dict_row) as cur:
            _read_selected(cur,actor,command.instance_id)
            _graph_read_lock(cur,actor,command.instance_id)
            lineage=_locked_lineage(cur,actor,command.instance_id,command.goal_id,write=False)
            goal=lineage[0]
            base=dict(goal_id=command.goal_id,goal_version=goal["version"],
                      goal_status=goal["status"],window=command.window)
            row=_latest(cur,goal,command.window)
            if row is None:
                return GoalOutcomeView(**base,state="NO_ASSESSMENT")
            lock_scope(cur,actor.user_id,command.instance_id)
            reports=_pinned_reports(cur,row)
            pin=_pin(row)
            valid=_assessment_current(cur,actor,lineage,row)
            historical=dict(assessment_id=row["assessment_id"],
                            recorded_disposition=row["disposition"])
            if not valid:
                # Do not expose stale source text or fall back to older claims.
                return GoalOutcomeView(**base,**historical,state="REQUIRES_REASSESSMENT")
            metric=None
            if row["basis"]=="RECURRING_USER_COUNT":
                from .goal_contracts import RecurringMetricSnapshot
                metric=RecurringMetricSnapshot.model_validate(row["recurring_metric"])
                status="USER_CONFIRMED" if row["disposition"]=="MET" else "UNKNOWN"
            else:
                status={"USER_REPORTS":"USER_CONFIRMED","VERIFIED_AGENT_TASK":"INDEPENDENTLY_VERIFIED",
                        "INSUFFICIENT_EVIDENCE":"UNKNOWN"}[row["basis"]]
            return GoalOutcomeView(**base,**historical,state="CURRENT",
                                   disposition=row["disposition"],epistemic_status=status,
                                   report_ids=reports,agent_completion=pin,recurring_metric=metric,
                                   recurring_metric_sha256=row["recurring_metric_sha256"] if metric else None,
                                   recurring_metric_recorded_at=row["recorded_at"] if metric else None)
