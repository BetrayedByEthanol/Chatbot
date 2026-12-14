"""Goal-owned learning review over accepted Goal and Procedure evidence.

Bounded current-selection projection; no model, task creation, goal mutation,
causal effectiveness score or adaptation authority. The digest identifies
exact observed evidence heads rather than a mutable recommendation label.
"""
from collections import defaultdict
from datetime import timezone
import hashlib
import json
from uuid import uuid4

from psycopg.rows import dict_row

from .conversation import _require_actor
from .goal_contracts import GoalCommandResult,GoalOutcomeWindow,ReviewGoalLearningCommand
from .goal_learning_contracts import (
    GoalLearningSnapshot,GoalLearningView,LearningGoalPin,LearningRunObservation,LearningOutcomeObservation,
    MethodExperienceReview,LearningWindowCoverage,
)
from .goal_outcome import _assessment_current,_locked_lineage,_goal_source_current,_window_current
from .goal_state import _command,_publish,_read_selected,_version
from .operation_contracts import require_idle
from .procedure_contracts import ProcedureDefinition
from .procedure_learning_state import adaptation_review_action
from .runtime import PermissionDenied,VersionConflict
from .strategy_effectiveness import (
    _scope,_selection,_selection_current,_view,_window_within_selection,pending_strategy_feedback,
)
from .task_state import _graph_read_lock
from .workflow_evidence import lock_scope,require_command_source,source_current,retained_review_current

MAX_REVIEWS=12
MAX_OUTCOMES=12
MAX_RUNS=12


def _canonical(snapshot):
    # Keep previously accepted full-history snapshots byte-compatible.
    data=snapshot.model_dump(mode="json")
    if snapshot.coverage is None:
        data.pop("coverage",None)
    if not snapshot.pending_feedback_review:
        data.pop("pending_feedback_review",None)
    return json.dumps(data,sort_keys=True,
                      separators=(",",":"),ensure_ascii=False)


def _digest(encoded):
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _head(cur,actor,instance_id,goal_id):
    cur.execute(
        """SELECT selection_id,strategy_id,recorded_at FROM goal_strategy_selections
           WHERE goal_id=%s AND user_id=%s AND instance_id=%s
           ORDER BY goal_version DESC LIMIT 1""",(goal_id,actor.user_id,instance_id))
    return cur.fetchone()


def _run_sample(cur,actor,instance_id,goal_id,selection,window=None):
    if selection is None:
        return ()
    # Exact Goal/strategy association, no pooling across unrelated tasks,
    # descendants or earlier selections of the same approach.
    cur.execute(
        """SELECT r.run_id FROM personalized_procedures p
           JOIN procedure_runs r ON r.variant_id=p.variant_id
             AND r.user_id=p.user_id AND r.instance_id=p.instance_id
           LEFT JOIN goal_tasks t ON t.task_id=r.task_id
             AND t.user_id=r.user_id AND t.instance_id=r.instance_id
           WHERE p.goal_id=%s AND p.strategy_id=%s
             AND p.user_id=%s AND p.instance_id=%s AND r.created_at>=%s
             AND (r.task_id IS NULL OR t.goal_id=p.goal_id)
             AND (%s::timestamptz IS NULL OR r.created_at>%s)
             AND (%s::timestamptz IS NULL OR r.created_at<=%s)
           ORDER BY r.created_at DESC,r.run_id LIMIT %s""",
        (goal_id,selection["strategy_id"],actor.user_id,instance_id,
         selection["recorded_at"],window.start_at if window else None,
         window.start_at if window else None,window.end_at if window else None,
         window.end_at if window else None,MAX_RUNS+1))
    return tuple(row["run_id"] for row in cur.fetchall())


def _prepare(cur,actor,instance_id,goal_id,*,write,window=None):
    """Lock graph, bounded run heads, then sorted Goal lineage.

    A run writer may acquire Goal locks after its run lock. Never reverse
    that order. A Goal UPDATE fence prevents new linked run admission and
    variant revision while the learning review is committed. A changed
    pre-lock sample aborts rather than acquiring additional late run locks.
    """
    _graph_read_lock(cur,actor,instance_id)
    before=_head(cur,actor,instance_id,goal_id)
    ids=_run_sample(cur,actor,instance_id,goal_id,before,window)
    if ids:
        cur.execute(
            """SELECT run_id FROM procedure_runs
               WHERE run_id=ANY(%s) AND user_id=%s AND instance_id=%s
               ORDER BY run_id FOR SHARE""",(list(ids),actor.user_id,instance_id))
        if {row["run_id"] for row in cur.fetchall()}!=set(ids):
            raise VersionConflict("learning run sample changed")
    lineage=_locked_lineage(cur,actor,instance_id,goal_id,write=write)
    head=_head(cur,actor,instance_id,goal_id)
    if head!=before or _run_sample(cur,actor,instance_id,goal_id,head,window)!=ids:
        raise VersionConflict("learning selection or run sample changed; reread")
    selection=_selection(cur,lineage[0],head["selection_id"]) if head else None
    if window is not None:
        cur.execute("SELECT clock_timestamp() AS now")
        if (selection is None or window.start_at<selection["recorded_at"]
                or window.end_at>cur.fetchone()["now"]):
            raise VersionConflict("learning window outside current selection interval")
    return lineage,selection,ids


def _run_observations(cur,actor,lineage,selection,ids):
    if not ids:
        return ()
    cur.execute(
        """SELECT r.run_id,r.version AS run_version,r.variant_id,r.variant_revision,
                  p.current_revision AS current_variant_revision,r.template_id,r.template_version,
                  r.created_at,t.definition,e.evaluation_id,e.run_version AS evaluated_version,
                  e.recorded_at AS evaluated_at,e.source_turn_id,e.outcome,e.failure_cause,
                  source.created_at AS source_created_at,
                  EXISTS(SELECT 1 FROM procedure_evaluation_step_evidence support
                         WHERE support.evaluation_id=e.evaluation_id
                           AND support.user_id=r.user_id AND support.instance_id=r.instance_id
                           AND support.run_id=r.run_id) AS step_evidence_present,
                  CASE WHEN e.evaluation_id IS NULL THEN false ELSE
                     workflow_evaluation_current(r.user_id,r.instance_id,e.evaluation_id)
                     AND workflow_run_current(r.user_id,r.instance_id,r.run_id)
                  END AS evidence_current
           FROM procedure_runs r
           JOIN personalized_procedures p ON p.variant_id=r.variant_id
             AND p.user_id=r.user_id AND p.instance_id=r.instance_id
           JOIN procedure_template_versions t ON t.template_id=r.template_id
             AND t.version=r.template_version
           LEFT JOIN LATERAL (
               SELECT * FROM procedure_run_evaluations e
               WHERE e.run_id=r.run_id AND e.user_id=r.user_id AND e.instance_id=r.instance_id
               ORDER BY e.evaluation_revision DESC LIMIT 1
           ) e ON true
           LEFT JOIN conversation_turns source ON source.turn_id=e.source_turn_id
             AND source.conversation_id=e.source_conversation_id
             AND source.user_id=e.user_id AND source.instance_id=e.instance_id
           WHERE r.run_id=ANY(%s) AND r.user_id=%s AND r.instance_id=%s
           ORDER BY r.created_at DESC,r.run_id""",
        (list(ids),actor.user_id,lineage[0]["instance_id"]))
    rows=cur.fetchall()
    if tuple(row["run_id"] for row in rows)!=ids:
        raise VersionConflict("learning run identity changed")
    observations=[]
    for row in rows:
        definition=ProcedureDefinition.model_validate(row["definition"])
        if row["variant_revision"]!=row["current_variant_revision"]:
            state="HISTORICAL_REVISION"
        elif row["evaluation_id"] is None:
            state="UNEVALUATED"
        elif (row["evaluated_version"]!=row["run_version"]
              or not row["evidence_current"]
              or row["source_created_at"] is None
              or row["source_created_at"]<row["created_at"]
              or row["evaluated_at"]<=row["created_at"]):
            state="STALE"
        else:
            window=GoalOutcomeWindow(start_at=row["created_at"],end_at=row["evaluated_at"])
            state=("CURRENT" if _window_within_selection(cur,lineage,selection,window)
                   and all(_window_current(cur,g,window) for g in lineage)
                   else "HISTORICAL_INTERVAL")
        observations.append(LearningRunObservation(
            run_id=row["run_id"],run_version=row["run_version"],variant_id=row["variant_id"],
            variant_revision=row["variant_revision"],current_variant_revision=row["current_variant_revision"],
            template_id=row["template_id"],template_version=row["template_version"],
            policy=definition.policy,parameter_names=tuple(p.name for p in definition.parameters),
            evaluation_id=row["evaluation_id"],state=state,
            source_turn_id=row["source_turn_id"] if state=="CURRENT" else None,
            step_evidence_present=state=="CURRENT" and row["step_evidence_present"],
            outcome=row["outcome"] if state=="CURRENT" else None,
            failure_cause=row["failure_cause"] if state=="CURRENT" else None))
    return tuple(observations)


def summarize_methods(observations):
    """Do not combine revisions or infer independent statistical samples.

    Two distinct run/report identities are a repeated *reported* obstacle,
    not proof of cause. Conflicting success or other uncertainty prevents
    escalating method mismatch to a private-parameter/variant review.
    """
    groups=defaultdict(list)
    for row in observations:
        if row.state not in ("HISTORICAL_REVISION","HISTORICAL_INTERVAL"):
            key=(row.variant_id,row.variant_revision,row.template_id,row.template_version)
            groups[key].append(row)
    result=[]
    for key,rows in sorted(groups.items()):
        current=[row for row in rows if row.state=="CURRENT"]
        failures=[row for row in current if row.outcome=="USER_REPORTED_FAILURE"]
        successes=sum(row.outcome=="USER_REPORTED_SUCCESS" for row in current)
        incomplete=sum(row.outcome=="INCOMPLETE" for row in current)
        unknown=sum(row.outcome=="UNKNOWN" for row in current)+sum(
            row.state=="UNEVALUATED" for row in rows)
        reports=defaultdict(set)
        for row in failures:
            if row.source_turn_id is not None:
                reports[row.failure_cause].add(row.source_turn_id)
        repeated=tuple(sorted(cause for cause,sources in reports.items() if len(sources)>=2))
        causes={row.failure_cause for row in failures}
        first=rows[0]
        if any(row.state=="STALE" for row in rows):
            action="REASSESS_STALE_EVIDENCE"
        elif failures and successes:
            action="MIXED_EXPERIENCE_REVIEW"
        elif failures and len(causes)!=1:
            action="CLARIFY_CAUSE"
        elif failures:
            cause=next(iter(causes))
            action=adaptation_review_action("USER_REPORTED_FAILURE",cause,
                        first.policy,first.variant_id,first.parameter_names)
            if action in ("CONSIDER_PARAMETER_CHANGE","CONSIDER_PRIVATE_VARIANT"):
                supported_reports={row.source_turn_id for row in failures
                    if row.step_evidence_present and row.source_turn_id is not None}
                if cause not in repeated or len(supported_reports)<2 or incomplete or unknown:
                    action="DIAGNOSE_METHOD_MISMATCH"
        elif incomplete:
            action="COMPLETE_REQUIRED_ACTION"
        elif unknown or not current:
            action="ASSESS_OUTCOME"
        else:
            action="NO_CHANGE"
        result.append(MethodExperienceReview(
            variant_id=key[0],variant_revision=key[1],template_id=key[2],
            template_version=key[3],policy=first.policy,
            evaluation_ids=tuple(row.evaluation_id for row in current),
            reported_success_count=successes,reported_failure_count=len(failures),
            incomplete_count=incomplete,unknown_count=unknown,
            repeated_failure_causes=repeated,next_review=action))
    return tuple(result)


def recommend_learning(reviews,methods,*,outcomes=(),truncated=False,stale=False):
    """Combine review priorities, not domain outcome scores or causal claims."""
    current=[r for r in reviews if r.state=="CURRENT"]
    adverse=any(r.feedback=="DISCOMFORT" or r.barrier=="ADVERSE_EXPERIENCE" for r in current)
    if adverse:
        return "REVIEW_ALTERNATIVES",True
    if stale:
        return "REASSESS_EVIDENCE",False
    if truncated:
        return "REVIEW_MORE_EVIDENCE",False
    if any(r.next_review=="REVIEW_ALTERNATIVES" for r in current):
        return "REVIEW_ALTERNATIVES",False
    pending=[o for o in outcomes if o.state=="CURRENT" and o.strategy_review_id is None]
    if (any(r.next_review=="DIAGNOSE_BARRIERS" for r in current)
            or any(o.disposition=="NOT_MET" for o in pending)):
        return "DIAGNOSE_BARRIERS",False
    if any(m.reported_failure_count or m.incomplete_count for m in methods):
        return "REVIEW_PROCEDURES",False
    if (pending or not current or any(r.next_review!="CONTINUE_OBSERVATION" for r in current)
            or any(m.unknown_count or m.next_review=="ASSESS_OUTCOME" for m in methods)):
        return "COLLECT_EVIDENCE",False
    return "CONTINUE_OBSERVATION",False


def _outcomes(cur,actor,lineage,selection,reviews,scope_window=None):
    # Latest assessment of each exact window, including windows for which
    # no effectiveness review exists. Never treat a bare goal outcome as
    # praise/blame for the selected strategy.
    goal=lineage[0]
    cur.execute(
        """WITH latest AS (
               SELECT DISTINCT ON (window_start_at,window_end_at) a.*
               FROM goal_outcome_assessments a
               WHERE goal_id=%s AND user_id=%s AND instance_id=%s
                 AND window_start_at>=%s
                 AND (%s::timestamptz IS NULL OR window_end_at>%s)
                 AND (%s::timestamptz IS NULL OR window_end_at<=%s)
               ORDER BY window_start_at,window_end_at,goal_version DESC
           )
           SELECT * FROM latest ORDER BY window_end_at DESC,goal_version DESC,assessment_id
           LIMIT %s""",(*_scope(goal),selection["recorded_at"],
            scope_window.start_at if scope_window else None,scope_window.start_at if scope_window else None,
            scope_window.end_at if scope_window else None,scope_window.end_at if scope_window else None,
            MAX_OUTCOMES+1))
    rows=cur.fetchall()
    reviewed={r.outcome_assessment_id:r.review_id for r in reviews if r.state=="CURRENT"}
    observations=[]
    for row in rows[:MAX_OUTCOMES]:
        window=GoalOutcomeWindow(
            start_at=row["window_start_at"].astimezone(timezone.utc),
            end_at=row["window_end_at"].astimezone(timezone.utc))
        if not _window_within_selection(cur,lineage,selection,window):
            state="HISTORICAL_INTERVAL"
        elif not _assessment_current(cur,actor,lineage,row):
            state="REQUIRES_REASSESSMENT"
        else:
            state="CURRENT"
        observations.append(LearningOutcomeObservation(
            assessment_id=row["assessment_id"],window=window,state=state,
            disposition=row["disposition"] if state=="CURRENT" else "UNKNOWN",
            basis=row["basis"] if state=="CURRENT" else None,
            strategy_review_id=reviewed.get(row["assessment_id"]) if state=="CURRENT" else None))
    return tuple(observations),len(rows)>MAX_OUTCOMES


def _window_coverage(cur,goal,selection,window):
    # A local acceptance cannot certify omitted history. Keep a bounded
    # pointer to a recorded adverse head outside the chosen interval.
    # This is not a currentness claim about that head.
    cur.execute(
        """SELECT r.review_id,r.window_start_at,r.window_end_at
           FROM goal_strategy_effectiveness_reviews r
           WHERE r.goal_id=%s AND r.user_id=%s AND r.instance_id=%s AND r.selection_id=%s
             AND (r.window_end_at<=%s OR r.window_end_at>%s)
             AND (r.feedback='DISCOMFORT' OR r.barrier='ADVERSE_EXPERIENCE')
             AND NOT EXISTS(SELECT 1 FROM goal_strategy_effectiveness_reviews n
                            WHERE n.previous_review_id=r.review_id)
           ORDER BY r.window_end_at,r.review_id LIMIT 1""",
        (*_scope(goal),selection["selection_id"],window.start_at,window.end_at))
    adverse=cur.fetchone()
    # Coarse withdrawal fence, including older evidence. Full-history
    # snapshots retain their existing exact-evidence semantics.
    cur.execute(
        """SELECT revision FROM historical_recall_revisions
           WHERE user_id=%s AND instance_id=%s""",
        (goal["user_id"],goal["instance_id"]))
    revision=cur.fetchone()
    if revision is None:
        raise VersionConflict("learning evidence scope unavailable")
    return LearningWindowCoverage(
        window=GoalOutcomeWindow(start_at=window.start_at.astimezone(timezone.utc),
                                 end_at=window.end_at.astimezone(timezone.utc)),
        earlier_interval_unassessed=window.start_at>selection["recorded_at"],
        outside_adverse_review_id=adverse["review_id"] if adverse else None,
        outside_adverse_window=GoalOutcomeWindow(
            start_at=adverse["window_start_at"].astimezone(timezone.utc),
            end_at=adverse["window_end_at"].astimezone(timezone.utc)) if adverse else None,
        memory_revision=revision["revision"])


def _snapshot(cur,actor,lineage,selection,ids,window=None):
    goal=lineage[0]
    base=dict(goal_id=goal["goal_id"],goal_version=goal["version"],
        lineage=tuple(LearningGoalPin(goal_id=g["goal_id"],version=g["version"]) for g in lineage),
        selection_id=selection["selection_id"] if selection else None,
        strategy_id=selection["strategy_id"] if selection else None)
    if any(g["status"]!="ACTIVE" for g in lineage):
        return GoalLearningSnapshot(**base,recommendation="NO_ACTIVE_GOAL")
    if not all(_goal_source_current(cur,g) for g in lineage):
        return GoalLearningSnapshot(**base,recommendation="REASSESS_EVIDENCE",stale_evidence=True)
    if selection is None:
        return GoalLearningSnapshot(**base,recommendation="REVIEW_CANDIDATES")
    if not _selection_current(cur,goal,selection):
        return GoalLearningSnapshot(**base,recommendation="REASSESS_EVIDENCE",stale_evidence=True)
    coverage=_window_coverage(cur,goal,selection,window) if window is not None else None
    cur.execute(
        """SELECT r.* FROM goal_strategy_effectiveness_reviews r
           WHERE r.goal_id=%s AND r.user_id=%s AND r.instance_id=%s AND r.selection_id=%s
             AND (%s::timestamptz IS NULL OR r.window_end_at>%s)
             AND (%s::timestamptz IS NULL OR r.window_end_at<=%s)
             AND NOT EXISTS(SELECT 1 FROM goal_strategy_effectiveness_reviews n
                            WHERE n.previous_review_id=r.review_id)
           ORDER BY r.window_end_at DESC,r.recorded_at DESC,r.review_id LIMIT %s""",
        (*_scope(goal),selection["selection_id"],
         window.start_at if window else None,window.start_at if window else None,
         window.end_at if window else None,window.end_at if window else None,MAX_REVIEWS+1))
    rows=cur.fetchall()
    reviews=[]
    for row in rows[:MAX_REVIEWS]:
        review=_view(cur,actor,lineage,row,selection)
        # Snapshot hashes must not depend on session timezone formatting.
        normalized=GoalOutcomeWindow(start_at=review.window.start_at.astimezone(timezone.utc),
                                 end_at=review.window.end_at.astimezone(timezone.utc))
        reviews.append(review.model_copy(update={"window":normalized}))
    reviews=tuple(reviews)
    outcomes,outcomes_truncated=_outcomes(cur,actor,lineage,selection,reviews,window)
    observations=_run_observations(cur,actor,lineage,selection,ids[:MAX_RUNS])
    methods=summarize_methods(observations)
    truncated=len(rows)>MAX_REVIEWS or len(ids)>MAX_RUNS or outcomes_truncated
    stale=(any(r.state!="CURRENT" for r in reviews)
           or any(o.state=="STALE" for o in observations)
           or any(o.state=="REQUIRES_REASSESSMENT" for o in outcomes))
    action,adverse=recommend_learning(reviews,methods,outcomes=outcomes,truncated=truncated,stale=stale)
    if coverage is not None:
        # Keep local diagnosis and adverse findings, but never endorse
        # favorable continuation or method tuning from partial history.
        if action=="CONTINUE_OBSERVATION":
            action="COLLECT_EVIDENCE"
        methods=tuple(m.model_copy(update={"next_review":
            "ASSESS_OUTCOME" if m.next_review=="NO_CHANGE" else "DIAGNOSE_METHOD_MISMATCH"})
            if m.next_review in ("NO_CHANGE","CONSIDER_PARAMETER_CHANGE",
                                 "CONSIDER_PRIVATE_VARIANT","CONSIDER_ALTERNATIVE_METHOD")
            else m for m in methods)
    pending=pending_strategy_feedback(cur,goal,selection["selection_id"])
    if pending:
        action="REASSESS_EVIDENCE"
    reviewable=(not pending and not stale and not truncated and
        (any(r.state=="CURRENT" for r in reviews) or any(o.state=="CURRENT" for o in observations)
         or any(o.state=="CURRENT" for o in outcomes)))
    return GoalLearningSnapshot(**base,selection_current=True,outcome_observations=outcomes,strategy_reviews=reviews,
        procedure_observations=observations,methods=methods,truncated=truncated,
        stale_evidence=stale,adverse_feedback_present=adverse,recommendation=action,
        coverage=coverage,reviewable=reviewable,pending_feedback_review=pending)


def _latest(cur,goal):
    cur.execute(
        """SELECT r.*,e.event_type,e.trust_level,e.payload
           FROM goal_learning_reviews r JOIN events e ON e.event_id=r.event_id
             AND e.user_id=r.user_id AND e.instance_id=r.instance_id
           WHERE r.goal_id=%s AND r.user_id=%s AND r.instance_id=%s
           ORDER BY review_revision DESC LIMIT 1""",_scope(goal))
    return cur.fetchone()


def _event_payload(row):
    return {"learning_id":str(row["learning_id"]),"goal_id":str(row["goal_id"]),
        "goal_version":row["goal_version"],"selection_id":str(row["selection_id"]),
        "strategy_id":str(row["strategy_id"]),"review_revision":row["review_revision"],
        "previous_learning_id":str(row["previous_learning_id"]) if row["previous_learning_id"] else None,
        "snapshot_sha256":row["snapshot_sha256"],"decision":row["decision"],
        "recommendation":row["recommendation"],"source_turn_id":str(row["source_turn_id"]),
        "approval_turn_id":str(row["approval_turn_id"]),
        "goal_changed":False,"strategy_changed":False,"method_changed":False,
        "dispatch_authorized":False,"independently_verified_effectiveness":False}


def _current_decision(cur,goal,snapshot,encoded,row):
    return bool(row and snapshot.reviewable
        and retained_review_current(cur,goal["user_id"],goal["instance_id"],row["learning_id"],"goal_learning")
        and row["snapshot"]==encoded and row["snapshot_sha256"]==_digest(encoded)
        and row["event_type"]=="goal.learning.reviewed.v1"
        and row["trust_level"]=="AUTHENTICATED_USER"
        and row["payload"]==_event_payload(row)
        and source_current(cur,goal["user_id"],goal["instance_id"],
            row["source_conversation_id"],row["source_turn_id"],row["approval_turn_id"]))


def _read_goal_learning_view(cur,actor,instance_id,goal_id,review_window):
    """Existing bounded projection, also used within the response transaction."""
    lineage,selection,ids=_prepare(cur,actor,instance_id,goal_id,write=False,window=review_window)
    goal=lineage[0]
    lock_scope(cur,actor.user_id,instance_id)
    snapshot=_snapshot(cur,actor,lineage,selection,ids,review_window)
    if _run_sample(cur,actor,instance_id,goal_id,selection,review_window)!=ids:
        raise VersionConflict("learning run sample changed; reread")
    encoded=_canonical(snapshot)
    row=_latest(cur,goal)
    if row is None:
        state="UNREVIEWED"
    elif not _current_decision(cur,goal,snapshot,encoded,row):
        state="REASSESSMENT_REQUIRED"
    else:
        state="ACCEPTED" if row["decision"]=="ACCEPT" else "REJECTED"
    return GoalLearningView(snapshot=snapshot,snapshot_sha256=_digest(encoded),
        latest_learning_id=row["learning_id"] if row else None,review_state=state,
        accepted_recommendation=snapshot.recommendation if state=="ACCEPTED" else None)


def read_goal_learning(connection,actor,instance_id,goal_id,*,review_window=None):
    """Recompute a bounded recommendation for future use; never reuse stale advice."""
    require_idle(connection)
    _require_actor(actor)
    with connection.transaction(),connection.cursor(row_factory=dict_row) as cur:
        _read_selected(cur,actor,instance_id)
        if review_window is not None and type(review_window) is not GoalOutcomeWindow:
            raise TypeError("expected validated learning review window")
        return _read_goal_learning_view(cur,actor,instance_id,goal_id,review_window)


def read_latest_dialogue_learning(cur,actor,instance_id,goal_id):
    """Only reuse the latest accepted review, including its original window.

    Never silently downgrade a scoped review into an unbounded favorable
    projection. The caller owns Conversation's selected-generation fence.
    """
    goal={"goal_id":goal_id,"user_id":actor.user_id,"instance_id":instance_id}
    head=_latest(cur,goal)
    if head is None or head["decision"]!="ACCEPT":
        return None
    try:
        stored=json.loads(head["snapshot"])
        coverage=stored.get("coverage")
        window=GoalOutcomeWindow.model_validate(coverage["window"]) if coverage else None
        view=_read_goal_learning_view(cur,actor,instance_id,goal_id,window)
    except (ValueError,TypeError,KeyError) as exc:
        raise VersionConflict("learning review requires reassessment") from exc
    if view.latest_learning_id!=head["learning_id"] or view.review_state!="ACCEPTED":
        raise VersionConflict("learning review requires reassessment")
    return view


def review_goal_learning(connection,actor,command:ReviewGoalLearningCommand):
    """Append explicit acceptance/rejection of the exact evidence-based review.

    The recommendation is not a strategy selection, parameter value, shared
    template revision, Task grant or causal verdict. Read-time revalidation
    remains mandatory even after an accepted review.
    """
    if type(command) is not ReviewGoalLearningCommand:
        raise TypeError("expected validated Goal learning review")

    def apply(cur,who,cmd,receipt):
        lineage,selection,ids=_prepare(cur,who,cmd.instance_id,cmd.goal_id,write=True,window=cmd.review_window)
        goal=lineage[0]
        _version(goal,cmd.expected_goal_version)
        if selection is None or selection["selection_id"]!=cmd.selection_id:
            raise VersionConflict("learning selection changed")
        prior=_latest(cur,goal)
        if (prior["learning_id"] if prior else None)!=cmd.expected_previous_learning_id:
            raise VersionConflict("learning review must supersede the latest decision")
        cur.execute(
            """SELECT count(*) AS matching FROM conversation_turns
               WHERE conversation_id=%s AND user_id=%s AND instance_id=%s
                 AND turn_id=ANY(%s) AND selection_generation=%s""",
            (cmd.conversation_id,who.user_id,cmd.instance_id,
             [cmd.evidence_turn_id,cmd.approval_turn_id],cmd.expected_generation))
        if cur.fetchone()["matching"]!=2:
            raise PermissionDenied("learning review requires distinct current-generation evidence and approval")
        snapshot=_snapshot(cur,who,lineage,selection,ids,cmd.review_window)
        encoded=_canonical(snapshot)
        if not snapshot.reviewable or _digest(encoded)!=cmd.snapshot_sha256:
            raise VersionConflict("learning evidence changed or requires reassessment")
        if len(encoded)>48000:
            raise VersionConflict("learning snapshot exceeds review budget")
        row=dict(learning_id=uuid4(),goal_id=cmd.goal_id,goal_version=goal["version"],
            strategy_id=selection["strategy_id"],selection_id=cmd.selection_id,
            review_revision=prior["review_revision"]+1 if prior else 1,
            previous_learning_id=cmd.expected_previous_learning_id,
            snapshot_sha256=cmd.snapshot_sha256,decision=cmd.decision,
            recommendation=snapshot.recommendation,source_turn_id=cmd.evidence_turn_id,
            approval_turn_id=cmd.approval_turn_id)
        event=_publish(cur,who,cmd.instance_id,"goal.learning.reviewed.v1",_event_payload(row),receipt)
        cur.execute(
            """INSERT INTO goal_learning_reviews(
                   learning_id,goal_id,user_id,instance_id,goal_version,strategy_id,selection_id,
                   review_revision,previous_learning_id,snapshot,snapshot_sha256,decision,recommendation,
                   source_conversation_id,source_turn_id,approval_turn_id,event_id)
               VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (row["learning_id"],cmd.goal_id,who.user_id,cmd.instance_id,goal["version"],
             row["strategy_id"],cmd.selection_id,row["review_revision"],row["previous_learning_id"],
             encoded,cmd.snapshot_sha256,cmd.decision,row["recommendation"],cmd.conversation_id,
             cmd.evidence_turn_id,cmd.approval_turn_id,event))
        # Never acquire domain locks after the late Memory fence. All
        # evidence and exact sample identity are revalidated before commit.
        lock_scope(cur,who.user_id,cmd.instance_id)
        require_command_source(cur,who,cmd)
        if (_run_sample(cur,who,cmd.instance_id,cmd.goal_id,selection,cmd.review_window)!=ids
                or _canonical(_snapshot(cur,who,lineage,selection,ids,cmd.review_window))!=encoded):
            raise VersionConflict("learning evidence changed before commit")
        return GoalCommandResult(goal_id=cmd.goal_id,goal_version=goal["version"],
            event_id=event,action="GOAL_LEARNING_REVIEWED",entity_id=row["learning_id"])
    return _command(connection,actor,command,"goal.learning.review.v1",apply)
