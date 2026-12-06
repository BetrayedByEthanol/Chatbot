"""Goal-owned, exact-episode user feedback and separate review dialogue.

Only a named approved root and its current selected strategy may receive a
draft. Use the latest recorded closed outcome window, never silently fall
back from a stale one. User testimony is separate from outcome assessment.
"""
from datetime import timezone
from .goal_contracts import GoalOutcomeWindow,ReviewStrategyEffectivenessCommand
from .goal_conversation_contracts import APPROVE_FEEDBACK,DECLINE_FEEDBACK,parse_goal_dialogue
from .goal_outcome_dialogue import _named
from .goal_outcome import _locked_lineage,_goal_source_current
from .goal_state import _command_in_transaction,_publish
from .strategy_effectiveness import (
    _scope,_selection,_selection_current,_current_assessment,_latest_review,
    _review_strategy_effectiveness_apply,_overlapping_review,
)
from .task_state import _graph_read_lock
from .runtime import PermissionDenied,VersionConflict
from .workflow_evidence import lock_scope,source_current

_UNBOUND="I can't identify one current goal and approach. Please name the goal and its selected approach."
_STALE="The feedback or outcome window requires reassessment. No strategy review was accepted."
_NO_WINDOW="I need a current reviewed outcome window for this approach before attaching feedback to it. Your experience is not a verified outcome."


def _window(row):
    if row["window_start_at"] is None:
        return None
    return GoalOutcomeWindow(start_at=row["window_start_at"].astimezone(timezone.utc),
                             end_at=row["window_end_at"].astimezone(timezone.utc))


def _command_for(row,approval):
    return ReviewStrategyEffectivenessCommand(
        instance_id=row["instance_id"],expected_generation=row["selection_generation"],
        idempotency_key=f"strategy-feedback-dialogue:{approval}",
        conversation_id=row["source_conversation_id"],evidence_turn_id=row["source_turn_id"],
        evidence_quote=row["source_text"],approval_turn_id=approval,goal_id=row["goal_id"],
        expected_goal_version=row["goal_version"],selection_id=row["selection_id"],
        strategy_id=row["strategy_id"],window=_window(row),outcome_assessment_id=row["outcome_assessment_id"],
        feedback=row["feedback"],barrier=row["barrier"],expected_previous_review_id=row["previous_review_id"])


def _render(row):
    label={"HELPFUL":"helpful","MIXED":"helpful but difficult","UNHELPFUL":"not helpful",
           "DISCOMFORT":"uncomfortable"}[row["feedback"]]
    window=_window(row)
    if window is None:
        return (f"Recorded your reported experience with '{row['strategy_title']}' for '{row['goal_title']}'. "
                "I still need a current reviewed outcome window before attaching feedback to it. "
                "We can review your experience again when that window is available. No outcome or strategy was changed.")
    return (f"You reported that '{row['strategy_title']}' for '{row['goal_title']}' was {label}. "
            f"Attach this feedback to the reviewed outcome window "
            f"{window.start_at.isoformat()} to {window.end_at.isoformat()} (end exclusive)? "
            "This will become the current feedback review for that exact window; earlier feedback remains in history. "
            f"Say '{APPROVE_FEEDBACK}' to accept the review. "
            "No strategy or procedure has been changed.")


def _head(cur,goal):
    cur.execute(
        """SELECT s.selection_id FROM goal_strategy_selections s
           WHERE s.goal_id=%s AND s.user_id=%s AND s.instance_id=%s
           ORDER BY s.goal_version DESC LIMIT 1""",_scope(goal))
    head=cur.fetchone()
    return _selection(cur,goal,head["selection_id"]) if head else None


def _latest_window(cur,goal,selection):
    # Inspect the latest recorded head of the selected episode first.
    # A head corrected after the user report, or a stale latest head, must
    # not cause fallback to an earlier otherwise-current window.
    cur.execute(
        """SELECT a.* FROM goal_outcome_assessments a
           WHERE a.goal_id=%s AND a.user_id=%s AND a.instance_id=%s
             AND a.window_start_at>=%s
             AND NOT EXISTS(SELECT 1 FROM goal_outcome_assessments n
                            WHERE n.previous_assessment_id=a.assessment_id)
           ORDER BY a.window_end_at DESC,a.goal_version DESC LIMIT 1""",
        (*_scope(goal),selection["recorded_at"]))
    return cur.fetchone()


def _event_payload(row):
    window=_window(row)
    return {
        "goal_id":str(row["goal_id"]),"goal_version":row["goal_version"],
        "selection_id":str(row["selection_id"]),"strategy_id":str(row["strategy_id"]),
        "outcome_assessment_id":str(row["outcome_assessment_id"]) if window else None,
        "window_start_at":window.start_at.isoformat() if window else None,
        "window_end_at":window.end_at.isoformat() if window else None,
        "previous_review_id":str(row["previous_review_id"]) if row["previous_review_id"] else None,
        "source_turn_id":str(row["source_turn_id"]),"proposal_response_id":str(row["proposal_response_id"]),
        "feedback":row["feedback"],"barrier":row["barrier"],
        "epistemic_status":"USER_REPORTED","classification_status":"UNREVIEWED",
        "dispatch_authorized":False,
    }


def _event_current(row):
    return (row["event_type"]=="goal.strategy.feedback.reported.v1"
        and row["trust_level"]=="AUTHENTICATED_USER" and row["payload"]==_event_payload(row))


def _capture(cur,actor,context,scoped,response_id,action):
    target=_named(cur,actor,context,action.reference)
    if target is None:
        return _UNBOUND,False
    try:
        with cur.connection.transaction():
            _graph_read_lock(cur,actor,context.instance_id)
            lineage=_locked_lineage(cur,actor,context.instance_id,target["goal_id"],write=True)
            goal=lineage[0]
            if (goal["version"]!=target["version"] or goal["status"]!="ACTIVE"
                    or goal["parent_goal_id"] is not None or not _goal_source_current(cur,goal)):
                raise VersionConflict("feedback Goal changed")
            selection=_head(cur,goal)
            if (selection is None or selection["recorded_at"]>scoped["turn_at"]
                    or not _selection_current(cur,goal,selection)):
                return _UNBOUND,False
            assessment=_latest_window(cur,goal,selection)
            window=None
            previous=None
            if (assessment is not None and assessment["recorded_at"]<=scoped["turn_at"]
                    and assessment["window_end_at"]<=scoped["turn_at"]):
                candidate=_window(assessment)
                if (_current_assessment(cur,actor,lineage,selection,candidate,assessment["assessment_id"]) is not None
                        and not _overlapping_review(cur,goal,selection["selection_id"],candidate)):
                    window=candidate
                    previous=_latest_review(cur,goal,selection["selection_id"],window)
            cur.execute(
                """SELECT title FROM goal_strategies WHERE strategy_id=%s
                   AND goal_id=%s AND user_id=%s AND instance_id=%s""",
                (selection["strategy_id"],*_scope(goal)))
            strategy=cur.fetchone()
            if strategy is None:
                raise VersionConflict("feedback strategy changed")
            row=dict(source_turn_id=context.turn_id,source_conversation_id=context.conversation_id,
                user_id=actor.user_id,instance_id=context.instance_id,selection_generation=context.selection_generation,
                proposal_response_id=response_id,source_at=scoped["turn_at"],goal_id=goal["goal_id"],
                goal_version=goal["version"],selection_id=selection["selection_id"],strategy_id=selection["strategy_id"],
                window_start_at=window.start_at if window else None,
                window_end_at=window.end_at if window else None,
                outcome_assessment_id=assessment["assessment_id"] if window else None,
                previous_review_id=previous["review_id"] if previous else None,feedback=action.feedback,
                barrier="ADVERSE_EXPERIENCE" if action.feedback=="DISCOMFORT" else "UNKNOWN",
                source_text=scoped["input_text"],goal_title=goal["title"],strategy_title=strategy["title"])
            event=_publish(cur,actor,context.instance_id,"goal.strategy.feedback.reported.v1",
                           _event_payload(row),scoped["source_input_event_id"])
            cur.execute(
                """INSERT INTO goal_strategy_feedback_drafts(
                   source_turn_id,source_conversation_id,user_id,instance_id,selection_generation,
                   proposal_response_id,source_at,goal_id,goal_version,selection_id,strategy_id,
                   window_start_at,window_end_at,outcome_assessment_id,previous_review_id,
                   feedback,barrier,event_id)
                   VALUES(%(source_turn_id)s,%(source_conversation_id)s,%(user_id)s,%(instance_id)s,
                   %(selection_generation)s,%(proposal_response_id)s,%(source_at)s,%(goal_id)s,
                   %(goal_version)s,%(selection_id)s,%(strategy_id)s,%(window_start_at)s,%(window_end_at)s,
                   %(outcome_assessment_id)s,%(previous_review_id)s,%(feedback)s,%(barrier)s,%(event_id)s)""",
                {**row,"event_id":event})
            lock_scope(cur,actor.user_id,context.instance_id)
            if (not source_current(cur,actor.user_id,context.instance_id,context.conversation_id,context.turn_id)
                    or not _goal_source_current(cur,goal) or not _selection_current(cur,goal,selection)
                    or (window is not None and
                        _current_assessment(cur,actor,lineage,selection,window,assessment["assessment_id"]) is None)):
                raise VersionConflict("feedback source or window changed")
            return _render(row),True
    except VersionConflict:
        return _STALE,False


def _adjacent(cur,actor,*,instance_id,conversation_id,turn_id,generation,
              expected_kind="APPROVE_STRATEGY_FEEDBACK"):
    cur.execute(
        """SELECT d.*,p.input_text AS source_text,t.input_text AS approval_text,
                  g.title AS goal_title,s.title AS strategy_title,r.response_text,
                  ev.event_type,ev.trust_level,ev.payload
           FROM goal_strategy_feedback_drafts d
           JOIN events ev ON ev.event_id=d.event_id AND ev.user_id=d.user_id AND ev.instance_id=d.instance_id
           JOIN conversation_turns p ON p.turn_id=d.source_turn_id
             AND p.conversation_id=d.source_conversation_id AND p.user_id=d.user_id AND p.instance_id=d.instance_id
           JOIN conversation_turns t ON t.turn_id=%s AND t.conversation_id=p.conversation_id
             AND t.user_id=p.user_id AND t.instance_id=p.instance_id AND t.sequence=p.sequence+1
           JOIN conversations c ON c.conversation_id=t.conversation_id AND c.user_id=t.user_id
             AND c.instance_id=t.instance_id AND c.last_input_turn_id=t.turn_id
           JOIN conversation_responses r ON r.response_id=d.proposal_response_id AND r.turn_id=p.turn_id
             AND r.user_id=p.user_id AND r.instance_id=p.instance_id AND r.conversation_id=p.conversation_id
           JOIN goal_records g ON g.goal_id=d.goal_id AND g.user_id=d.user_id AND g.instance_id=d.instance_id
           JOIN goal_strategies s ON s.strategy_id=d.strategy_id AND s.goal_id=d.goal_id
             AND s.user_id=d.user_id AND s.instance_id=d.instance_id
           WHERE d.user_id=%s AND d.instance_id=%s AND d.source_conversation_id=%s
             AND d.selection_generation=%s AND p.selection_generation=d.selection_generation
             AND t.selection_generation=d.selection_generation AND r.selection_generation=d.selection_generation
             AND t.status='PENDING' AND g.status='ACTIVE' AND g.version=d.goal_version
             AND d.outcome_assessment_id IS NOT NULL
             AND r.delivery_status='DELIVERED' AND r.delivered_at<=t.created_at
             AND d.source_at<t.created_at AND t.created_at<=d.source_at+interval '1 day'
             AND clock_timestamp()<=d.source_at+interval '1 day'
             AND response_lineage_current(r.response_id,r.user_id,r.instance_id)
             AND workflow_source_current(d.user_id,d.instance_id,d.source_conversation_id,d.source_turn_id,t.turn_id)
             AND NOT EXISTS(SELECT 1 FROM conversation_assistant_followups f
                WHERE f.user_id=t.user_id AND f.instance_id=t.instance_id AND f.conversation_id=t.conversation_id
                  AND f.delivered_at>r.delivered_at AND f.delivered_at<=t.created_at)""",
        (turn_id,actor.user_id,instance_id,conversation_id,generation))
    row=cur.fetchone()
    if row is None or not _event_current(row) or row["response_text"]!=_render(row):
        return None
    action=parse_goal_dialogue(row["approval_text"])
    return row if action and action.kind==expected_kind else None


def validate_feedback_approval(cur,actor,command,source):
    if command.approval_turn_id is None or command.approval_turn_id==command.evidence_turn_id:
        raise PermissionDenied("feedback requires separate approval")
    row=_adjacent(cur,actor,instance_id=command.instance_id,conversation_id=command.conversation_id,
        turn_id=command.approval_turn_id,generation=command.expected_generation)
    if (row is None or _command_for(row,command.approval_turn_id)!=command
            or source["input_text"]!=row["source_text"]):
        raise PermissionDenied("feedback approval does not match delivered review")


def require_captured_feedback_match(cur,actor,command):
    """The typed API cannot reclassify a captured report or move its window."""
    cur.execute(
        """SELECT d.*,t.input_text AS source_text,ev.event_type,ev.trust_level,ev.payload
           FROM goal_strategy_feedback_drafts d
           JOIN events ev ON ev.event_id=d.event_id AND ev.user_id=d.user_id AND ev.instance_id=d.instance_id
           JOIN conversation_turns t ON t.turn_id=d.source_turn_id AND t.conversation_id=d.source_conversation_id
             AND t.user_id=d.user_id AND t.instance_id=d.instance_id
           WHERE d.source_turn_id=%s AND d.user_id=%s AND d.instance_id=%s""",
        (command.evidence_turn_id,actor.user_id,command.instance_id))
    row=cur.fetchone()
    if row is None:
        return
    if row["outcome_assessment_id"] is None:
        raise PermissionDenied("unwindowed feedback needs a fresh report after a reviewed outcome window")
    expected=_command_for(row,command.approval_turn_id)
    if (not _event_current(row)
            or expected.model_dump(exclude={"idempotency_key"})!=command.model_dump(exclude={"idempotency_key"})):
        raise PermissionDenied("captured strategy feedback must retain its exact classification and window")


def _approve(cur,actor,context,scoped):
    def prior():
        return _adjacent(cur,actor,instance_id=context.instance_id,conversation_id=context.conversation_id,
            turn_id=context.turn_id,generation=context.selection_generation)
    row=prior()
    if row is None:
        return "There is no current delivered strategy feedback review to approve.",False
    command=_command_for(row,context.turn_id)
    try:
        with cur.connection.transaction():
            _command_in_transaction(cur,actor,command,"goal.strategy.effectiveness.review.v1",
                _review_strategy_effectiveness_apply,conversational=True)
            # Owner locks and late Memory fence already held. Recheck exact
            # delivered challenge before allowing any response or review to commit.
            if prior() is None:
                raise VersionConflict("feedback approval referent changed")
            return ("Strategy feedback reviewed for the specified outcome window. "
                    "Your reported experience is separate from verified effectiveness. "
                    "No strategy or procedure has been changed."),True
    except (PermissionDenied,VersionConflict):
        return _STALE,False


def apply_feedback_dialogue(cur,actor,context,scoped,response_id,action):
    if action.kind=="STRATEGY_FEEDBACK":
        return _capture(cur,actor,context,scoped,response_id,action)
    if action.kind=="DECLINE_STRATEGY_FEEDBACK":
        # Decline the proposed attribution, not the user's experience.
        # The next turn breaks adjacency; no review or new permission.
        row=_adjacent(cur,actor,instance_id=context.instance_id,conversation_id=context.conversation_id,
            turn_id=context.turn_id,generation=context.selection_generation,
            expected_kind="DECLINE_STRATEGY_FEEDBACK")
        if row is None:
            return "There is no current delivered feedback window to decline.",False
        return ("I won't attach that feedback to the proposed window. Your earlier report remains unreviewed. "
                "Please restate your feedback with the goal name when ready; no strategy review was accepted."),False
    return _approve(cur,actor,context,scoped)
