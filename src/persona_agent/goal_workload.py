"""F11.4 bounded cross-root estimate comparison, not a capacity reservation.

Only independently approved root strategy episodes with explicit USER
pursuit and exact equal windows are additive candidates. Distinct goals
may still share work: the sum is a scenario, not measured consumption.
"""
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .planning_input_contracts import EffortRange, PlanningInputView, PlanningWindow

MAX_WORKLOAD_ROOTS = 16


class RootEstimate(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    goal_id: UUID
    goal_version: int = Field(ge=1)
    participation: Literal["COMMITTED", "NOT_COMMITTED", "UNKNOWN", "INACTIVE"]
    pursuit_event_id: UUID | None = None
    selection_id: UUID | None = None
    estimate_event_id: UUID | None = None
    estimate: EffortRange | None = None
    reason: Literal["EXACT_WINDOW", "NOT_COMMITTED", "INACTIVE", "PURSUIT_UNKNOWN",
                    "GOAL_SOURCE_UNCURRENT", "NO_CURRENT_STRATEGY",
                    "ESTIMATE_UNKNOWN", "WINDOW_MISMATCH"]

    @model_validator(mode="after")
    def valid_estimate(self):
        if (self.estimate is not None) != (self.reason == "EXACT_WINDOW"):
            raise ValueError("workload estimate requires exact window")
        if self.estimate is not None and (self.participation != "COMMITTED"
            or self.pursuit_event_id is None or self.selection_id is None
            or self.estimate_event_id is None):
            raise ValueError("workload estimate requires exact owner evidence")
        return self


class WorkloadComparison(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    assessed_root_id: UUID
    budget_event_id: UUID
    window: PlanningWindow
    available_minutes: int = Field(ge=0, le=129600)
    roots: tuple[RootEstimate, ...] = Field(max_length=MAX_WORKLOAD_ROOTS)
    inventory_limited: bool = False
    scope: Literal["ROOT_STRATEGY_ESTIMATES_ONLY"] = "ROOT_STRATEGY_ESTIMATES_ONLY"
    overlap: Literal["NOT_ESTABLISHED"] = "NOT_ESTABLISHED"
    dispatch_authorized: Literal[False] = False

    @model_validator(mode="after")
    def valid_inventory(self):
        if len({r.goal_id for r in self.roots}) != len(self.roots):
            raise ValueError("duplicate root estimate")
        if self.inventory_limited and self.roots:
            raise ValueError("limited inventory must not expose partial totals")
        if not self.inventory_limited and self.assessed_root_id not in {r.goal_id for r in self.roots}:
            raise ValueError("assessed root missing from workload inventory")
        if self.available_minutes > self.window.minutes:
            raise ValueError("availability exceeds elapsed window")
        return self

    @property
    def known_min_minutes(self):
        return sum(r.estimate.min_minutes for r in self.roots if r.estimate is not None)

    @property
    def known_max_minutes(self):
        return sum(r.estimate.max_minutes for r in self.roots if r.estimate is not None)

    @property
    def unresolved_count(self):
        return sum(r.participation == "UNKNOWN" or
                   (r.participation == "COMMITTED" and r.estimate is None)
                   for r in self.roots)

    @property
    def comparison(self):
        if self.inventory_limited:
            return "INVENTORY_LIMIT"
        if any(r.estimate and r.estimate.min_minutes > self.available_minutes for r in self.roots):
            return "SINGLE_MIN_EXCEEDS"
        if self.known_min_minutes > self.available_minutes:
            return "ADDITIVE_MIN_EXCEEDS"
        if self.known_max_minutes > self.available_minutes:
            return "ADDITIVE_MAX_EXCEEDS"
        if self.unresolved_count:
            return "INCOMPLETE"
        return "KNOWN_SUM_FITS"

    @property
    def expansion_requires_clarification(self):
        # New branch executor and incremental effort are not established.
        # This is advisory only, never a global ban on independent work.
        return (self.comparison != "KNOWN_SUM_FITS"
                or self.known_max_minutes >= self.available_minutes)

    def affects_existing_user_work(self):
        return any(r.goal_id == self.assessed_root_id and
                   r.participation == "COMMITTED" and r.estimate is not None
                   for r in self.roots)


def root_estimate(*, goal_id, goal_version, active, source_valid,
                  pursuit: PlanningInputView | None, selection_id,
                  effort: PlanningInputView | None, window):
    """Project one root's known strategy estimate, never infer overlap."""
    fields = dict(goal_id=goal_id, goal_version=goal_version,
                  pursuit_event_id=pursuit.event_id if pursuit else None,
                  selection_id=selection_id,
                  estimate_event_id=effort.event_id if effort else None)
    if not active:
        return RootEstimate(**fields, participation="INACTIVE", reason="INACTIVE")
    if not source_valid:
        return RootEstimate(**fields, participation="UNKNOWN", reason="GOAL_SOURCE_UNCURRENT")
    if pursuit is None or pursuit.state != "CURRENT" or pursuit.value is None:
        return RootEstimate(**fields, participation="UNKNOWN", reason="PURSUIT_UNKNOWN")
    if pursuit.value.commitment != "COMMITTED":
        return RootEstimate(**fields, participation="NOT_COMMITTED", reason="NOT_COMMITTED")
    if selection_id is None:
        return RootEstimate(**fields, participation="COMMITTED", reason="NO_CURRENT_STRATEGY")
    if effort is None or effort.state not in ("CURRENT", "FUTURE_WINDOW") or effort.value is None:
        return RootEstimate(**fields, participation="COMMITTED", reason="ESTIMATE_UNKNOWN")
    if effort.value.estimate.window != window:
        return RootEstimate(**fields, participation="COMMITTED", reason="WINDOW_MISMATCH")
    return RootEstimate(**fields, participation="COMMITTED", reason="EXACT_WINDOW",
                        estimate=effort.value.estimate.effort)
