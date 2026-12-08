"""F11.3 local planning context, separate from lifecycle and Task eligibility.

All calculations concern bounded, already approved planning evidence.
They do not measure actual remaining effort, certify resources, authorize
execution or mutate the owner's durable coverage review.
"""
from datetime import datetime, timezone
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator


class PlanningMaturity(BaseModel):
    """Structural maturity is not semantic measurability or feasibility."""
    model_config = ConfigDict(extra="forbid", frozen=True)
    structure: Literal["OBJECTIVE_ONLY", "BRANCHES_DEFINED", "LOCAL_WORK_DEFINED"]
    owner_next_review: str
    owner_reviewable: bool
    additional_branch_candidate: bool
    defined_branch_count: int = Field(ge=0, le=12)
    current_branch_count: int = Field(ge=0, le=12)
    dispatch_authorized: Literal[False] = False

    @model_validator(mode="after")
    def branch_counts(self):
        if self.current_branch_count > self.defined_branch_count:
            raise ValueError("current contributions cannot exceed defined branches")
        return self


def maturity(snapshot):
    defined = sum(b.status == "ACTIVE" and b.contribution_state != "RETIRED"
                  for b in snapshot.branches)
    current = sum(b.status == "ACTIVE" and b.alignment_reason == "VALIDATED"
        and b.contribution_state in ("CURRENT", "DELEGATED_CURRENT")
        for b in snapshot.branches)
    return PlanningMaturity(
        structure=("LOCAL_WORK_DEFINED" if snapshot.existing_work else
                   "BRANCHES_DEFINED" if defined else "OBJECTIVE_ONLY"),
        owner_next_review=snapshot.next_review,
        owner_reviewable=snapshot.reviewable,
        additional_branch_candidate=snapshot.additional_branch_candidate,
        defined_branch_count=defined,current_branch_count=current)


PursuitState = Literal["UNRECORDED", "UNKNOWN", "EXPLORING", "COMMITTED",
    "DEFERRED", "CONDITIONAL", "EXPIRED", "REASSESSMENT_REQUIRED"]
BoundFit = Literal["UNKNOWN", "WITHIN_BOUND", "RANGE_EXCEEDS_BOUND",
                   "MIN_EXCEEDS_BOUND", "NOT_APPLICABLE"]


class PursuitAssessment(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    goal_id: UUID
    state: PursuitState
    event_id: UUID | None = None

    @model_validator(mode="after")
    def provenance(self):
        if (self.state == "UNRECORDED") != (self.event_id is None):
            raise ValueError("recorded pursuit requires an event pin")
        return self


def assess_pursuit(goal_id, fact):
    if fact is not None and (fact.kind != "PURSUIT" or fact.subject_id != goal_id):
        raise ValueError("pursuit fact does not match Goal")
    if fact is None or fact.state == "UNRECORDED":
        return PursuitAssessment(goal_id=goal_id, state="UNRECORDED")
    state = fact.state
    if state == "CURRENT":
        value = fact.value
        state = ("CONDITIONAL" if value.commitment == "COMMITTED"
                 and value.conditions is not None else value.commitment)
    return PursuitAssessment(goal_id=goal_id, state=state, event_id=fact.event_id)


class TaskContextAssessment(BaseModel):
    """One occurrence, assuming its full estimated effort is still needed.

    WITHIN_BOUND means only that a known numeric bound is not exceeded.
    The actual remaining effort, resources and feasible schedule are unknown.
    """
    model_config = ConfigDict(extra="forbid", frozen=True)
    task_id: UUID
    readiness: Literal["ACTIONABLE", "WAITING_PREREQUISITE", "BLOCKED", "EFFECTIVELY_COMPLETE"]
    window_state: Literal["UNBOUNDED", "OPEN", "FUTURE", "CLOSED", "CONTRADICTORY", "NOT_APPLICABLE"]
    estimate_state: Literal["UNRECORDED", "CURRENT", "UNKNOWN", "EXPIRED",
                            "REASSESSMENT_REQUIRED", "NOT_APPLICABLE"]
    estimate_event_id: UUID | None = None
    availability_event_id: UUID | None = None
    availability_state: Literal["UNRECORDED", "CURRENT", "FUTURE_WINDOW", "UNKNOWN",
        "EXPIRED", "REASSESSMENT_REQUIRED", "NOT_APPLICABLE"] = "NOT_APPLICABLE"
    explicit_start_at: datetime | None = None
    limiting_end_at: datetime | None = None
    elapsed_fit: BoundFit = "UNKNOWN"
    budget_fit: BoundFit = "UNKNOWN"
    budget_relation: Literal["NO_CURRENT_BUDGET", "NO_COMPARABLE_INTERVAL",
        "CONTAINED", "NOT_CONTAINED", "NOT_APPLICABLE"]
    pursuit_review_goals: tuple[UUID, ...] = Field(default=(), max_length=6)
    # No proof of real-world feasibility, even if both numeric bounds fit.
    dispatch_authorized: Literal[False] = False


_REVIEW_PURSUIT = frozenset(("UNKNOWN", "EXPLORING", "DEFERRED", "CONDITIONAL",
                             "EXPIRED", "REASSESSMENT_REQUIRED"))
_OVERAGE = frozenset(("RANGE_EXCEEDS_BOUND", "MIN_EXCEEDS_BOUND"))


def _fit(estimate, bound):
    if estimate is None or bound is None:
        return "UNKNOWN"
    if estimate.min_minutes > bound:
        return "MIN_EXCEEDS_BOUND"
    if estimate.max_minutes > bound:
        return "RANGE_EXCEEDS_BOUND"
    return "WITHIN_BOUND"


def _utc(at):
    if at is None:
        return None
    if at.utcoffset() is None:
        raise ValueError("planning time requires timezone")
    return at.astimezone(timezone.utc)


def _lineage(goal_id, goals):
    # All actual ancestors are present in F11.1 context. No inferred
    # inheritance of positive commitment; missing/cyclic lineage fails.
    ids = []
    while goal_id is not None:
        if goal_id in ids or len(ids) >= 6 or goal_id not in goals:
            raise ValueError("incomplete contextual planning lineage")
        ids.append(goal_id)
        goal_id = goals[goal_id].parent_goal_id
    return tuple(ids)


def assess_task(item, goals, pursuits, effort_fact, availability, *, now):
    if item.kind != "TASK":
        raise ValueError("task assessment requires Task item")
    if item.effective_completion:
        return TaskContextAssessment(task_id=item.entity_id, readiness="EFFECTIVELY_COMPLETE",
            window_state="NOT_APPLICABLE", estimate_state="NOT_APPLICABLE",
            elapsed_fit="NOT_APPLICABLE", budget_fit="NOT_APPLICABLE",
            budget_relation="NOT_APPLICABLE")
    now = _utc(now)
    ids = _lineage(item.parent_goal_id, goals)
    review = tuple(gid for gid in ids if pursuits[gid].state in _REVIEW_PURSUIT)
    readiness = ("ACTIONABLE" if item.actionable else
        "WAITING_PREREQUISITE" if item.blockers == ("PREREQUISITE_NOT_CONFIRMED",)
        and item.unmet_dependencies else "BLOCKED")
    starts = [_utc(goals[gid].evaluation_start_at) for gid in ids]
    ends = [_utc(at) for gid in ids for at in
            (goals[gid].evaluation_end_at, goals[gid].target_at)]
    constraints = item.task_constraints
    if constraints is not None:
        ends.append(_utc(constraints.deadline))
        if constraints.recurring_window is not None:
            starts.append(_utc(constraints.recurring_window.start_at))
            ends.append(_utc(constraints.recurring_window.end_at))
    start = max((at for at in starts if at is not None), default=None)
    end = min((at for at in ends if at is not None), default=None)
    earliest = max(now, start) if start is not None else now
    if start is not None and end is not None and start >= end:
        window_state = "CONTRADICTORY"
    elif end is not None and now >= end:
        window_state = "CLOSED"
    elif start is not None and now < start:
        window_state = "FUTURE"
    elif end is None:
        window_state = "UNBOUNDED"
    else:
        window_state = "OPEN"
    estimate_state = effort_fact.state if effort_fact is not None else "UNRECORDED"
    if effort_fact is not None and (effort_fact.kind != "TASK_EFFORT"
        or effort_fact.subject_id != item.entity_id):
        raise ValueError("effort fact does not match Task")
    estimate = effort_fact.value.estimate if estimate_state == "CURRENT" else None
    # Only the categorical comparison enters the stable context digest,
    # not a continuously changing clock or a rounded remaining-time value.
    elapsed = (max(0, (end-earliest).total_seconds()) / 60
               if end is not None else None)
    elapsed_fit = _fit(estimate, elapsed)
    availability_event_id = None
    availability_state = "NOT_APPLICABLE"
    budget_fit = "UNKNOWN"
    if item.executor != "USER":
        budget_relation = budget_fit = "NOT_APPLICABLE"
    elif availability is None or availability.value is None:
        budget_relation = "NO_CURRENT_BUDGET"
        availability_state = availability.state if availability is not None else "UNRECORDED"
        availability_event_id = availability.event_id if availability is not None else None
    else:
        availability_state = availability.state
        availability_event_id = availability.event_id
        budget = availability.value.budget
        if end is None or earliest >= end:
            budget_relation = "NO_COMPARABLE_INTERVAL"
        elif (_utc(budget.window.start_at) <= earliest
              and end <= _utc(budget.window.end_at)):
            # Full prospective interval lies inside the single approved
            # budget. Compare one full estimate to the total, not remaining,
            # capacity. No assumption of exact scheduling or unused minutes.
            budget_relation = "CONTAINED"
            budget_fit = _fit(estimate, budget.available_minutes)
        else:
            budget_relation = "NOT_CONTAINED"
    return TaskContextAssessment(task_id=item.entity_id, readiness=readiness,
        window_state=window_state, estimate_state=estimate_state,
        estimate_event_id=effort_fact.event_id if effort_fact else None,
        availability_event_id=availability_event_id, availability_state=availability_state,
        explicit_start_at=start, limiting_end_at=end, elapsed_fit=elapsed_fit,
        budget_fit=budget_fit, budget_relation=budget_relation,
        pursuit_review_goals=review)


class LocalPlanningAssessment(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    pursuits: tuple[PursuitAssessment, ...] = Field(max_length=37)
    tasks: tuple[TaskContextAssessment, ...] = Field(max_length=24)
    assessed_lineage: tuple[UUID, ...] = Field(min_length=1, max_length=6)
    scope_pursuit_review: tuple[UUID, ...] = Field(max_length=6)
    # Review action, not an outcome status or a declaration of feasibility.
    disposition: Literal["DEFER_PURSUIT", "CLARIFY_PURSUIT", "REVIEW_TIME_FIT",
                         "REVIEW_RECORDED_EVIDENCE", "REVIEW_DEFINED_WORK",
                         "CLARIFY_OR_DECOMPOSE"]
    blocks_positive_advice: bool
    dispatch_authorized: Literal[False] = False

    @model_validator(mode="after")
    def consistent_projection(self):
        goals = {p.goal_id for p in self.pursuits}
        if len(goals) != len(self.pursuits) or len({t.task_id for t in self.tasks}) != len(self.tasks):
            raise ValueError("duplicate contextual assessment identity")
        if (len(set(self.assessed_lineage)) != len(self.assessed_lineage)
            or not set(self.assessed_lineage) <= goals
            or not set(self.scope_pursuit_review) <= set(self.assessed_lineage)
            or any(not set(t.pursuit_review_goals) <= goals for t in self.tasks)):
            raise ValueError("contextual assessment lineage mismatch")
        if self.blocks_positive_advice != (self.disposition in (
            "DEFER_PURSUIT", "CLARIFY_PURSUIT", "REVIEW_RECORDED_EVIDENCE", "REVIEW_TIME_FIT")):
            raise ValueError("contextual assessment disposition mismatch")
        return self


def assess_local(context, *, now):
    """Pure projection of exact owner context; no LLM, DB or new work."""
    goals = {g.goal_id: g for g in context.goal_contexts}
    facts = {(p.kind, p.subject_id): p for p in context.planning_inputs}
    pursuits = {gid: assess_pursuit(gid, facts.get(("PURSUIT", gid))) for gid in goals}
    lineage = _lineage(context.goal_id, goals)
    scope_review = tuple(gid for gid in lineage if pursuits[gid].state in _REVIEW_PURSUIT)
    availability = next((p for p in context.planning_inputs if p.kind == "AVAILABILITY"), None)
    tasks = tuple(assess_task(item, goals, pursuits, facts.get(("TASK_EFFORT", item.entity_id)),
                  availability, now=now) for item in context.items if item.kind == "TASK")
    task_pursuit_review = any(t.pursuit_review_goals for t in tasks)
    # Procedure-only work has its own applicability checks; pursuit still
    # applies to its actual lineage, but we do not invent step durations.
    procedure_pursuit_review = any(
        any(pursuits[gid].state in _REVIEW_PURSUIT for gid in _lineage(i.parent_goal_id, goals))
        for i in context.items if i.kind == "PROCEDURE_STEP" and not i.effective_completion)
    time_review = any(t.window_state in ("CLOSED", "CONTRADICTORY")
        or t.elapsed_fit in _OVERAGE or t.budget_fit in _OVERAGE for t in tasks)
    evidence_review = any(t.estimate_state in ("EXPIRED", "REASSESSMENT_REQUIRED")
                          for t in tasks)
    if any(pursuits[gid].state == "DEFERRED" for gid in lineage):
        disposition = "DEFER_PURSUIT"
    elif scope_review or task_pursuit_review or procedure_pursuit_review:
        disposition = "CLARIFY_PURSUIT"
    elif evidence_review:
        disposition = "REVIEW_RECORDED_EVIDENCE"
    elif time_review:
        disposition = "REVIEW_TIME_FIT"
    elif any(i.kind in ("TASK", "PROCEDURE_STEP") for i in context.items):
        disposition = "REVIEW_DEFINED_WORK"
    else:
        disposition = "CLARIFY_OR_DECOMPOSE"
    return LocalPlanningAssessment(pursuits=tuple(pursuits.values()), tasks=tasks,
        assessed_lineage=lineage, scope_pursuit_review=scope_review,
        disposition=disposition, blocks_positive_advice=disposition in (
            "DEFER_PURSUIT", "CLARIFY_PURSUIT", "REVIEW_RECORDED_EVIDENCE", "REVIEW_TIME_FIT"))
