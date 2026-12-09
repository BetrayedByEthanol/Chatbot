"""Goal-owned exact recurring-count assessment over existing Task evidence.

The shared Goal outcome stream remains authoritative. No independent
measurement adapter, automatic review, strategy selection or lifecycle edit.
"""
from datetime import timezone
from zoneinfo import ZoneInfo
from pydantic import ValidationError
from psycopg.rows import dict_row

from .conversation import _require_actor
from .goal_contracts import (
    GoalOutcomeWindow,ReadGoalOutcome,RecurringMetricOccurrencePin,
    RecurringMetricSnapshot,RecurringMetricCandidate,
)
from .goal_cycle import _plan_for_scope
from .goal_cycle_contracts import recurring_count,calendar_count_measure,cycle_bounds,cycle_instants
from .goal_outcome import _digest,_latest,_locked_lineage,_report_ids
from .goal_state import _read_selected
from .operation_contracts import require_idle
from .runtime import VersionConflict
from .task_state import _graph_read_lock
from .workflow_evidence import lock_scope,source_current


def _snapshot(cur,actor,lineage,window):
    return _snapshot_for_scope(cur,actor.user_id,lineage,window)


def _snapshot_for_scope(cur,user_id,lineage,window):
    """Return bounded stable identity, or explicit unavailability.

    Exact source-time cycle, including the first partially observed cycle
    admitted by the planner. Never infer observations before Goal creation.
    The actual DB clock, not a caller timestamp, gates final review.
    """
    goal=lineage[0]
    measure=recurring_count(goal["desired_outcome"],goal["success_criterion"])
    if measure is None:
        return None,"UNSUPPORTED"
    _,calendar=calendar_count_measure(goal["desired_outcome"],goal["success_criterion"])
    start=window.start_at.astimezone(ZoneInfo(calendar)).date()
    left_day,right_day=cycle_bounds(measure[2],start)
    left,right=cycle_instants(left_day,right_day,calendar)
    if (left,right)!=(window.start_at,window.end_at):
        return None,"NONCANONICAL_WINDOW"
    projected=_plan_for_scope(cur,user_id,goal,left_day)
    if projected.decision in ("UNSUPPORTED","OUTSIDE_APPROVED_WINDOW",
            "CALENDAR_REASSESSMENT_REQUIRED","GOAL_ORIGIN_REASSESSMENT"):
        return None,projected.decision
    reports=_report_ids(cur,goal,GoalOutcomeWindow(start_at=left,end_at=right))
    if reports is None:
        return None,"DIRECT_REPORT_BUDGET"
    disposition=("MET" if projected.confirmed_count==measure[3] and not reports
                 else "UNKNOWN")
    snapshot=RecurringMetricSnapshot(
        goal_id=goal["goal_id"],objective_sha256=_digest(goal["desired_outcome"]),
        criterion_sha256=_digest(goal["success_criterion"]),
        verb=measure[0],unit=measure[1],period=measure[2],target=measure[3],
        calendar_timezone=calendar,window_start=left_day,window_end=right_day,
        window=GoalOutcomeWindow(start_at=left,end_at=right),
        partial_initial_cycle=any(g["created_at"]>left for g in lineage),
        origin_event_ids=tuple(g["created_event_id"] for g in lineage),
        occurrences=tuple(RecurringMetricOccurrencePin.model_validate(r.model_dump())
                          for r in projected.occurrences),
        direct_report_ids=reports,reported_count=projected.reported_count,
        confirmed_count=projected.confirmed_count,disposition=disposition)
    return snapshot,"CURRENT_EVIDENCE"



def _now(cur):
    cur.execute("SELECT clock_timestamp() AS now")
    return cur.fetchone()["now"].astimezone(timezone.utc)


def read_recurring_outcome_candidate(connection,actor,command:ReadGoalOutcome):
    """Preview one canonical cycle, even while open; never persist credit."""
    require_idle(connection)
    _require_actor(actor)
    if type(command) is not ReadGoalOutcome:
        raise TypeError("expected validated Goal outcome read")
    with connection.transaction(),connection.cursor(row_factory=dict_row) as cur:
        _read_selected(cur,actor,command.instance_id)
        _graph_read_lock(cur,actor,command.instance_id)
        lineage=_locked_lineage(cur,actor,command.instance_id,command.goal_id,write=False)
        goal=lineage[0]
        lock_scope(cur,actor.user_id,command.instance_id)
        now=_now(cur)
        prior=_latest(cur,goal,command.window)
        snapshot,reason=_snapshot(cur,actor,lineage,command.window)
        if snapshot is None or command.window.start_at>now:
            state="UNAVAILABLE"
            reason=reason if snapshot is None else "FUTURE_WINDOW"
            snapshot=None
        else:
            state="REVIEWABLE" if command.window.end_at<=now else "OPEN"
        return RecurringMetricCandidate(goal_id=command.goal_id,goal_version=goal["version"],
            window=command.window,observed_at=now,
            previous_assessment_id=prior["assessment_id"] if prior else None,state=state,
            reason=reason,snapshot=snapshot,snapshot_sha256=snapshot.digest() if snapshot else None)


def require_snapshot(cur,actor,lineage,command):
    """Exact current metric pin, not a caller-supplied count or verdict."""
    if command.window.end_at>_now(cur):
        raise VersionConflict("recurring assessment requires a closed cycle")
    snapshot,reason=_snapshot(cur,actor,lineage,command.window)
    if (snapshot is None or snapshot.digest()!=command.snapshot_sha256
            or snapshot.disposition!=command.disposition
            or set(snapshot.direct_report_ids)!=set(command.report_ids)):
        raise VersionConflict("recurring metric evidence requires reassessment: "+reason)
    return snapshot


def snapshot_current(cur,actor,lineage,row,window,reports):
    return snapshot_current_for_scope(cur,actor.user_id,lineage,row,window,reports)


def snapshot_current_for_scope(cur,user_id,lineage,row,window,reports):
    """Shared currentness gate used by Outcome and Strategy Evaluation."""
    goal=lineage[0]
    if (row["objective_sha256"]!=_digest(goal["desired_outcome"])
        or row["criterion_sha256"]!=_digest(goal["success_criterion"])
        or row["completion_id"] is not None or row["task_id"] is not None
        or window.end_at>_now(cur)
        or not source_current(cur,user_id,goal["instance_id"],
                row["source_conversation_id"],row["source_turn_id"],row["approval_turn_id"])):
        return False
    try:
        recorded=RecurringMetricSnapshot.model_validate(row["recurring_metric"])
    except (ValidationError,ValueError,TypeError):
        return False
    if (recorded.digest()!=row["recurring_metric_sha256"] or recorded.disposition!=row["disposition"]
        or recorded.direct_report_ids!=reports):
        return False
    actual,_=_snapshot_for_scope(cur,user_id,lineage,window)
    return actual==recorded

