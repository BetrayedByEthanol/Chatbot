"""F11.4 bounded cross-root estimate comparison, not a capacity reservation.

Only independently approved root strategy episodes with explicit USER
pursuit and exact equal windows are additive candidates. Distinct goals
may still share work: the sum is a scenario, not measured consumption.
"""
from datetime import timezone
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, computed_field, model_validator

from .planning_input_contracts import EffortRange, PlanningInputView, PlanningWindow

MAX_WORKLOAD_ROOTS = 16


class RootEstimate(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    goal_id: UUID
    goal_version: int = Field(ge=1)
    title: str = Field(min_length=1, max_length=120)
    participation: Literal["COMMITTED", "NOT_COMMITTED", "UNKNOWN", "INACTIVE"]
    pursuit_event_id: UUID | None = None
    selection_id: UUID | None = None
    estimate_event_id: UUID | None = None
    estimate: EffortRange | None = None
    reason: Literal["EXACT_WINDOW", "NOT_COMMITTED", "INACTIVE", "PURSUIT_UNKNOWN",
                    "GOAL_SOURCE_UNCURRENT", "NO_CURRENT_STRATEGY",
                    "ESTIMATE_UNKNOWN", "WINDOW_MISMATCH", "PURSUIT_CONDITIONAL"]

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
    budget_state: Literal["CURRENT", "FUTURE_WINDOW"]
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

    @computed_field
    @property
    def known_min_minutes(self) -> int | None:
        if self.inventory_limited:
            return None
        return sum(r.estimate.min_minutes for r in self.roots if r.estimate is not None)

    @computed_field
    @property
    def known_max_minutes(self) -> int | None:
        if self.inventory_limited:
            return None
        return sum(r.estimate.max_minutes for r in self.roots if r.estimate is not None)

    @computed_field
    @property
    def unresolved_count(self) -> int | None:
        if self.inventory_limited:
            return None
        return sum(r.participation == "UNKNOWN" or
                   (r.participation == "COMMITTED" and r.estimate is None)
                   for r in self.roots)

    @computed_field
    @property
    def comparison(self) -> str:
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

    @computed_field
    @property
    def expansion_requires_clarification(self) -> bool:
        # New branch executor and incremental effort are not established.
        # This is advisory only, never a global ban on independent work.
        return (self.comparison != "KNOWN_SUM_FITS"
                or self.known_max_minutes >= self.available_minutes)

    def affects_existing_user_work(self):
        return any(r.goal_id == self.assessed_root_id and
                   r.participation == "COMMITTED" and r.estimate is not None
                   for r in self.roots)


def root_estimate(*, goal_id, goal_version, title, active, source_valid,
                  pursuit: PlanningInputView | None, selection_id,
                  effort: PlanningInputView | None, window):
    """Project one root's known strategy estimate, never infer overlap."""
    if pursuit is not None and (pursuit.kind != "PURSUIT" or pursuit.subject_id != goal_id):
        raise ValueError("pursuit input does not match root")
    if effort is not None and (effort.kind != "STRATEGY_EFFORT" or effort.subject_id != selection_id
        or (effort.value is not None and effort.value.goal_id != goal_id)):
        raise ValueError("effort input does not match root strategy")
    fields = dict(goal_id=goal_id, goal_version=goal_version, title=title,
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
    # A conditional commitment or one expiring before the end of the
    # budget cannot establish full-window pursuit. Never resolve free text.
    if (pursuit.value.conditions is not None or
        (pursuit.value.expires_at is not None and
         pursuit.value.expires_at.astimezone(timezone.utc) < window.end_at.astimezone(timezone.utc))):
        return RootEstimate(**fields, participation="UNKNOWN", reason="PURSUIT_CONDITIONAL")
    if selection_id is None:
        return RootEstimate(**fields, participation="COMMITTED", reason="NO_CURRENT_STRATEGY")
    if effort is None or effort.state not in ("CURRENT", "FUTURE_WINDOW") or effort.value is None:
        return RootEstimate(**fields, participation="COMMITTED", reason="ESTIMATE_UNKNOWN")
    estimate_window = effort.value.estimate.window
    if (estimate_window.start_at.astimezone(timezone.utc), estimate_window.end_at.astimezone(timezone.utc)) != (
        window.start_at.astimezone(timezone.utc), window.end_at.astimezone(timezone.utc)):
        return RootEstimate(**fields, participation="COMMITTED", reason="WINDOW_MISMATCH")
    return RootEstimate(**fields, participation="COMMITTED", reason="EXACT_WINDOW",
                        estimate=effort.value.estimate.effort)


def workload_root_ids(cur, actor, instance_id):
    """Bounded current root inventory; None means no complete inventory."""
    cur.execute(
        """SELECT goal_id FROM goal_records WHERE user_id=%s AND instance_id=%s
           AND parent_goal_id IS NULL AND status IN ('ACTIVE','PAUSED')
           ORDER BY goal_id LIMIT %s""",
        (actor.user_id, instance_id, MAX_WORKLOAD_ROOTS+1))
    ids = tuple(row["goal_id"] for row in cur.fetchall())
    return ids if len(ids) <= MAX_WORKLOAD_ROOTS else None
