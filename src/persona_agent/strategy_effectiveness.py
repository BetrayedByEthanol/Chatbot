"""P3-F3.1 Goal-owned strategy reviews, not causal estimates or execution.

Use exact, current Goal outcome assessments (including their Task evidence)
and separately approved user feedback. Selection intervals, not a mutable
"current strategy" label, identify which approach was being observed.
"""
from uuid import UUID,uuid4

from psycopg import Connection
from psycopg.rows import dict_row

from .contracts import TrustedActor
from .conversation import _require_actor
from .goal_contracts import (
    GoalCommandResult,GoalOutcomeWindow,GoalStrategyEffectivenessView,
    ReviewStrategyEffectivenessCommand,StrategyEffectivenessView,
    StrategySelectionView,
)
from .goal_outcome import _assessment_current,_goal_source_current,_latest,_locked_lineage
from .goal_state import _command,_publish,_read_selected,_version
from .operation_contracts import require_idle
from .runtime import PermissionDenied,VersionConflict
from .task_state import _graph_read_lock
from .workflow_evidence import lock_scope,require_command_source,source_current,retained_review_current

MAX_HISTORY=64
MAX_ALTERNATIVES=16


def next_strategy_review(outcome,feedback,barrier):
    """Conservative guidance; user discomfort outranks a positive outcome."""
    if feedback=="DISCOMFORT" or barrier in (
        "PREFERENCE_MISMATCH","METHOD_LIMITATION","ADVERSE_EXPERIENCE"
    ):
        return "REVIEW_ALTERNATIVES"
    if barrier in ("IMPLEMENTATION_BARRIER","CONTEXT_CONSTRAINT"):
        return "DIAGNOSE_BARRIERS"
    if feedback=="UNHELPFUL":
        return "REVIEW_ALTERNATIVES"
    if outcome=="UNKNOWN":
        return "COLLECT_EVIDENCE"
    if outcome=="NOT_MET" or feedback=="MIXED":
        return "DIAGNOSE_BARRIERS"
    if feedback=="HELPFUL":
        return "CONTINUE_OBSERVATION"
    return "COLLECT_EVIDENCE"


def _scope(goal):
    return goal["goal_id"],goal["user_id"],goal["instance_id"]


def _selection(cur,goal,selection_id):
    cur.execute(
        """SELECT s.*,
                  (SELECT later.recorded_at FROM goal_strategy_selections later
                   WHERE later.goal_id=s.goal_id AND later.user_id=s.user_id
                     AND later.instance_id=s.instance_id AND later.goal_version>s.goal_version
                   ORDER BY later.goal_version LIMIT 1) AS superseded_at
           FROM goal_strategy_selections s
           WHERE s.goal_id=%s AND s.user_id=%s AND s.instance_id=%s AND s.selection_id=%s""",
        (*_scope(goal),selection_id),
    )
    return cur.fetchone()


def _strategy_current(cur,goal,strategy_id):
    cur.execute(
        """SELECT s.source_conversation_id,s.source_turn_id,e.event_type,e.trust_level,e.payload,
                  strategy_research_usable(s.user_id,s.instance_id,s.strategy_id) AS usable
           FROM goal_strategies s JOIN events e ON e.event_id=s.created_event_id
             AND e.user_id=s.user_id AND e.instance_id=s.instance_id
           WHERE s.goal_id=%s AND s.user_id=%s AND s.instance_id=%s
             AND s.strategy_id=%s AND s.status='CANDIDATE'""",
        (*_scope(goal),strategy_id),
    )
    row=cur.fetchone()
    return bool(row and row["usable"] and row["event_type"]=="goal.strategy.proposed.v1"
        and row["trust_level"]=="AUTHENTICATED_USER"
        and isinstance(row["payload"],dict)
        and row["payload"].get("strategy_id")==str(strategy_id)
        and row["payload"].get("goal_id")==str(goal["goal_id"])
        and row["payload"].get("source_turn_id")==str(row["source_turn_id"])
        and source_current(cur,goal["user_id"],goal["instance_id"],
                           row["source_conversation_id"],row["source_turn_id"]))


def _selection_current(cur,goal,selection):
    cur.execute(
        """SELECT event_type,trust_level,payload FROM events
           WHERE event_id=%s AND user_id=%s AND instance_id=%s""",
        (selection["event_id"],goal["user_id"],goal["instance_id"]),
    )
    event=cur.fetchone()
    if (event is None or event["event_type"]!="goal.strategy.selected.v1"
        or event["trust_level"]!="AUTHENTICATED_USER"):
        return False
    data=event["payload"]
    if (not isinstance(data,dict) or data.get("goal_id")!=str(goal["goal_id"])
        or data.get("strategy_id")!=str(selection["strategy_id"])
        or data.get("goal_version")!=selection["goal_version"]
        or data.get("source_turn_id")!=str(selection["source_turn_id"])):
        return False
    try:
        approval=UUID(data["approval_turn_id"])
    except (KeyError,ValueError,TypeError,AttributeError):
        return False
    return (approval!=selection["source_turn_id"]
        and source_current(cur,goal["user_id"],goal["instance_id"],
                           selection["source_conversation_id"],selection["source_turn_id"],approval)
        and _strategy_current(cur,goal,selection["strategy_id"]))


def _window_within_selection(cur,lineage,selection,window):
    # A new selection bounds the old episode even if the new consent was
    # later withdrawn. Never infer that an old strategy resumed.
    if (window.start_at<selection["recorded_at"]
        or (selection["superseded_at"] is not None
            and window.end_at>selection["superseded_at"])):
        return False
    # A closed observation window must lie within an active Goal lineage.
    # This still permits retrospective reviews of an ended episode.
    for goal in lineage:
        cur.execute(
            """SELECT COALESCE((
                     SELECT new_status FROM goal_status_revisions
                     WHERE goal_id=%s AND user_id=%s AND instance_id=%s AND recorded_at<=%s
                     ORDER BY goal_version DESC LIMIT 1
                   ),'ACTIVE') AS status,
                   EXISTS(SELECT 1 FROM goal_status_revisions
                          WHERE goal_id=%s AND user_id=%s AND instance_id=%s
                            AND recorded_at>%s AND recorded_at<%s
                            AND new_status<>'ACTIVE') AS interrupted""",
            (*_scope(goal),window.start_at,*_scope(goal),window.start_at,window.end_at),
        )
        row=cur.fetchone()
        if row["status"]!="ACTIVE" or row["interrupted"]:
            return False
    return True


def _current_assessment(cur,actor,lineage,selection,window,assessment_id):
    goal=lineage[0]
    row=_latest(cur,goal,window)
    if (row is None or row["assessment_id"]!=assessment_id
        or not _window_within_selection(cur,lineage,selection,window)
        or not _selection_current(cur,goal,selection)
        or not _assessment_current(cur,actor,lineage,row)):
        return None
    return row


def _latest_review(cur,goal,selection_id,window):
    cur.execute(
        """SELECT r.review_id FROM goal_strategy_effectiveness_reviews r
           WHERE r.goal_id=%s AND r.user_id=%s AND r.instance_id=%s
             AND r.selection_id=%s AND r.window_start_at=%s AND r.window_end_at=%s
             AND NOT EXISTS(SELECT 1 FROM goal_strategy_effectiveness_reviews n
                            WHERE n.previous_review_id=r.review_id)""",
        (*_scope(goal),selection_id,window.start_at,window.end_at),
    )
    return cur.fetchone()


def _overlapping_review(cur,goal,selection_id,window):
    # Corrections replace an exact prior window instead of double-counting.
    cur.execute(
        """SELECT 1 FROM goal_strategy_effectiveness_reviews
           WHERE goal_id=%s AND user_id=%s AND instance_id=%s AND selection_id=%s
             AND window_start_at<%s AND window_end_at>%s
             AND NOT(window_start_at=%s AND window_end_at=%s) LIMIT 1""",
        (*_scope(goal),selection_id,window.end_at,window.start_at,window.start_at,window.end_at),
    )
    return cur.fetchone() is not None


def _review_strategy_effectiveness_apply(cur,who,cmd,receipt):
    _graph_read_lock(cur,who,cmd.instance_id)
    lineage=_locked_lineage(cur,who,cmd.instance_id,cmd.goal_id,write=True)
    goal=lineage[0]
    _version(goal,cmd.expected_goal_version)
    from .strategy_feedback_dialogue import require_captured_feedback_match
    require_captured_feedback_match(cur,who,cmd)
    selection=_selection(cur,goal,cmd.selection_id)
    if selection is None or selection["strategy_id"]!=cmd.strategy_id:
        raise PermissionDenied("strategy selection outside Goal scope")
    if not _window_within_selection(cur,lineage,selection,cmd.window):
        raise VersionConflict("window crosses strategy selection or inactive Goal interval")
    cur.execute(
        """SELECT created_at,selection_generation FROM conversation_turns
           WHERE turn_id=%s AND conversation_id=%s AND user_id=%s AND instance_id=%s""",
        (cmd.evidence_turn_id,cmd.conversation_id,who.user_id,cmd.instance_id),
    )
    feedback=cur.fetchone()
    if (feedback is None or feedback["created_at"]<cmd.window.end_at
        or feedback["selection_generation"]!=cmd.expected_generation):
        raise VersionConflict("strategy feedback must follow the window in the current selection generation")
    cur.execute(
        """SELECT 1 FROM conversation_turns WHERE turn_id=%s AND conversation_id=%s
           AND user_id=%s AND instance_id=%s AND selection_generation=%s""",
        (cmd.approval_turn_id,cmd.conversation_id,who.user_id,cmd.instance_id,
         cmd.expected_generation),
    )
    if cur.fetchone() is None:
        raise PermissionDenied("strategy review approval generation changed")
    previous=_latest_review(cur,goal,cmd.selection_id,cmd.window)
    if (previous["review_id"] if previous else None)!=cmd.expected_previous_review_id:
        raise VersionConflict("strategy review must supersede the latest window review")
    if _overlapping_review(cur,goal,cmd.selection_id,cmd.window):
        raise VersionConflict("overlapping strategy observation window")
    if _current_assessment(cur,who,lineage,selection,cmd.window,cmd.outcome_assessment_id) is None:
        raise VersionConflict("strategy selection or Goal outcome requires reassessment")
    # Locking the Goal serializes reviews and new selection/outcome
    # revisions. Memory owner is fenced late, before the final reads.
    # No source text is duplicated into event payload or review.
    review_id=uuid4()
    event=_publish(cur,who,cmd.instance_id,"goal.strategy.effectiveness.reviewed.v1",{
        "goal_id":str(cmd.goal_id),"strategy_id":str(cmd.strategy_id),
        "selection_id":str(cmd.selection_id),"review_id":str(review_id),
        "goal_version":goal["version"],
        "outcome_assessment_id":str(cmd.outcome_assessment_id),
        "window_start_at":cmd.window.start_at.isoformat(),
        "window_end_at":cmd.window.end_at.isoformat(),
        "feedback":cmd.feedback,"barrier":cmd.barrier,
        "previous_review_id":str(cmd.expected_previous_review_id) if cmd.expected_previous_review_id else None,
        "source_turn_id":str(cmd.evidence_turn_id),"approval_turn_id":str(cmd.approval_turn_id),
        "independently_verified_effectiveness":False,"strategy_changed":False,
        "dispatch_authorized":False,
    },receipt)
    cur.execute(
        """INSERT INTO goal_strategy_effectiveness_reviews(
             review_id,goal_id,user_id,instance_id,selection_id,strategy_id,reviewed_goal_version,
             window_start_at,window_end_at,outcome_assessment_id,feedback,barrier,previous_review_id,
             source_conversation_id,source_turn_id,approval_turn_id,event_id)
           VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
        (review_id,*_scope(goal),cmd.selection_id,cmd.strategy_id,goal["version"],
         cmd.window.start_at,cmd.window.end_at,cmd.outcome_assessment_id,
         cmd.feedback,cmd.barrier,cmd.expected_previous_review_id,
         cmd.conversation_id,cmd.evidence_turn_id,cmd.approval_turn_id,event),
    )
    # Insert/FK/event locks precede the Memory fence. If withdrawal
    # commits before this fence, all owner rows, receipt and event roll back.
    lock_scope(cur,who.user_id,cmd.instance_id)
    require_command_source(cur,who,cmd)
    if _current_assessment(cur,who,lineage,selection,cmd.window,cmd.outcome_assessment_id) is None:
        raise VersionConflict("strategy selection or Goal outcome requires reassessment")
    # Observation-only: separate review CAS, no Goal version bump and
    # no invalidation of unrelated execution solely due to evaluation.
    return GoalCommandResult(goal_id=cmd.goal_id,goal_version=goal["version"],
        event_id=event,action="STRATEGY_EFFECTIVENESS_REVIEWED",entity_id=review_id)


def review_strategy_effectiveness(connection:Connection,actor:TrustedActor,
                                  command:ReviewStrategyEffectivenessCommand)->GoalCommandResult:
    """Append one explicit review; a new review never selects a strategy."""
    if type(command) is not ReviewStrategyEffectivenessCommand:
        raise TypeError("expected validated strategy effectiveness review")

    return _command(connection,actor,command,"goal.strategy.effectiveness.review.v1",
                    _review_strategy_effectiveness_apply)


def _view(cur,actor,lineage,row,selection):
    goal=lineage[0]
    window=GoalOutcomeWindow(start_at=row["window_start_at"],end_at=row["window_end_at"])
    base=dict(review_id=row["review_id"],strategy_id=row["strategy_id"],
              selection_id=row["selection_id"],window=window,
              outcome_assessment_id=row["outcome_assessment_id"])
    assessment=(_current_assessment(cur,actor,lineage,selection,window,row["outcome_assessment_id"])
                if selection and selection["strategy_id"]==row["strategy_id"]
                and retained_review_current(cur,actor.user_id,goal["instance_id"],row["review_id"],"strategy_effectiveness")
                and source_current(cur,actor.user_id,goal["instance_id"],
                                   row["source_conversation_id"],row["source_turn_id"],row["approval_turn_id"])
                else None)
    if assessment is None:
        return StrategyEffectivenessView(**base,state="REQUIRES_REASSESSMENT",
                                         next_review="REASSESS_EVIDENCE")
    return StrategyEffectivenessView(**base,state="CURRENT",outcome=assessment["disposition"],
        outcome_basis=assessment["basis"],feedback=row["feedback"],barrier=row["barrier"],
        next_review=next_strategy_review(assessment["disposition"],row["feedback"],row["barrier"]))


def _alternatives(cur,goal,selected):
    # Only existing source-current candidates; no generated claim of
    # superiority, ranking, or authority to adopt/execute.
    cur.execute(
        """SELECT strategy_id FROM goal_strategies
           WHERE goal_id=%s AND user_id=%s AND instance_id=%s
             AND strategy_id<>%s AND status='CANDIDATE'
           ORDER BY created_at DESC,strategy_id LIMIT %s""",
        (*_scope(goal),selected,MAX_ALTERNATIVES+1),
    )
    rows=cur.fetchall()
    return (tuple(row["strategy_id"] for row in rows[:MAX_ALTERNATIVES]
                  if _strategy_current(cur,goal,row["strategy_id"])),
            len(rows)>MAX_ALTERNATIVES)


def pending_strategy_feedback(cur,goal,selection_id):
    """Unresolved testimony blocks favorable reuse without claiming effectiveness.

    A later explicit current reviewed report of the same episode/window can
    resolve it. A NOT_REPORTED review or withdrawn review cannot silently do so.
    Even withdrawal of the unreviewed report requires reassessment rather than
    reviving a favorable recommendation. Never transfer to another selection.
    """
    cur.execute(
        """SELECT EXISTS (
               SELECT 1 FROM goal_strategy_feedback_drafts d
               WHERE d.goal_id=%s AND d.user_id=%s AND d.instance_id=%s AND d.selection_id=%s
                 AND NOT EXISTS (
                     SELECT 1 FROM goal_strategy_effectiveness_reviews r
                     JOIN conversation_turns t ON t.turn_id=r.source_turn_id
                       AND t.conversation_id=r.source_conversation_id
                       AND t.user_id=r.user_id AND t.instance_id=r.instance_id
                     WHERE r.goal_id=d.goal_id AND r.user_id=d.user_id AND r.instance_id=d.instance_id
                       AND r.selection_id=d.selection_id AND r.feedback<>'NOT_REPORTED'
                       AND ((d.window_start_at IS NOT NULL AND r.window_start_at=d.window_start_at
                             AND r.window_end_at=d.window_end_at)
                            OR (d.window_start_at IS NULL AND r.window_start_at<=d.source_at
                                AND d.source_at<r.window_end_at))
                       AND t.created_at>=d.source_at
                       AND NOT EXISTS(SELECT 1 FROM goal_strategy_effectiveness_reviews n
                                      WHERE n.previous_review_id=r.review_id)
                       AND workflow_source_current(r.user_id,r.instance_id,r.source_conversation_id,
                                                   r.source_turn_id,r.approval_turn_id)
                       AND NOT workflow_retention_dependency(r.user_id,r.instance_id,r.review_id,NULL,'strategy_effectiveness')
                 )
           ) AS pending""",(*_scope(goal),selection_id))
    return cur.fetchone()["pending"]


def read_strategy_effectiveness(connection:Connection,actor:TrustedActor,
                                instance_id:UUID,goal_id:UUID,*,limit:int=32)->GoalStrategyEffectivenessView:
    """Bounded latest-per-window history and next review for the selected episode.

    Historical observations are not attributed to later selections of the
    same strategy. A stale latest review does not fall back to older praise.
    """
    require_idle(connection)
    _require_actor(actor)
    if not 1<=limit<=MAX_HISTORY:
        raise ValueError("invalid strategy history bound")
    with connection.transaction(),connection.cursor(row_factory=dict_row) as cur:
        _read_selected(cur,actor,instance_id)
        _graph_read_lock(cur,actor,instance_id)
        lineage=_locked_lineage(cur,actor,instance_id,goal_id,write=False)
        goal=lineage[0]
        lock_scope(cur,actor.user_id,instance_id)
        cur.execute(
            """SELECT selection_id FROM goal_strategy_selections
               WHERE goal_id=%s AND user_id=%s AND instance_id=%s
               ORDER BY goal_version DESC LIMIT %s""",(*_scope(goal),limit+1),
        )
        ids=cur.fetchall()
        cache={}
        def selected_row(sid):
            if sid not in cache:
                cache[sid]=_selection(cur,goal,sid)
            return cache[sid]
        selections=[]
        for item in ids[:limit]:
            selection=selected_row(item["selection_id"])
            selections.append(StrategySelectionView(selection_id=selection["selection_id"],
                strategy_id=selection["strategy_id"],selected_at=selection["recorded_at"],
                superseded_at=selection["superseded_at"],
                state="SELECTED" if selection["superseded_at"] is None else "SUPERSEDED",
                evidence_current=_selection_current(cur,goal,selection)))
        current=selections[0] if selections else None
        cur.execute(
            """SELECT r.* FROM goal_strategy_effectiveness_reviews r
               WHERE r.goal_id=%s AND r.user_id=%s AND r.instance_id=%s
                 AND NOT EXISTS(SELECT 1 FROM goal_strategy_effectiveness_reviews n
                                WHERE n.previous_review_id=r.review_id)
               ORDER BY r.window_end_at DESC,r.recorded_at DESC,r.review_id LIMIT %s""",
            (*_scope(goal),limit+1),
        )
        rows=cur.fetchall()
        reviews=tuple(_view(cur,actor,lineage,row,selected_row(row["selection_id"])) for row in rows[:limit])
        latest=next((v for v in reviews if current and v.selection_id==current.selection_id),None)
        pending=bool(current and pending_strategy_feedback(cur,goal,current.selection_id))
        if any(g["status"]!="ACTIVE" for g in lineage):
            action="NO_ACTIVE_GOAL"
        elif not all(_goal_source_current(cur,g) for g in lineage):
            action="REASSESS_EVIDENCE"
        elif current is None:
            action="REVIEW_CANDIDATES"
        elif not current.evidence_current or pending:
            action="REASSESS_EVIDENCE"
        else:
            action=latest.next_review if latest else "COLLECT_EVIDENCE"
        alternatives,truncated=(_alternatives(cur,goal,current.strategy_id)
            if current and action=="REVIEW_ALTERNATIVES" else ((),False))
        return GoalStrategyEffectivenessView(goal_id=goal_id,goal_version=goal["version"],
            selected_strategy_id=current.strategy_id if current else None,
            selected_selection_id=current.selection_id if current else None,
            selections=tuple(selections),reviews=reviews,
            history_truncated=len(ids)>limit or len(rows)>limit,
            next_review=action,recommendation_review_id=latest.review_id if latest and not pending else None,
            pending_feedback_review=pending,
            alternative_candidate_ids=alternatives,alternatives_truncated=truncated)
