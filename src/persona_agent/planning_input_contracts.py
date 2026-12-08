"""F11.2 planning facts: estimates and explicit commitments, never authority.

A USER time budget is shared within the selected persona, for one explicit
finite window. Task duration is per occurrence, Strategy effort is a total
USER estimate for one selected strategy episode and window. Do not sum
Strategy estimates with their implementing Tasks.
"""
from datetime import datetime, timedelta, timezone
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_serializer, model_validator


class PlanningWindow(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    start_at: datetime
    end_at: datetime

    @model_validator(mode="after")
    def valid_window(self):
        if self.start_at.utcoffset() is None or self.end_at.utcoffset() is None:
            raise ValueError("planning window requires explicit timezone")
        span = self.end_at.astimezone(timezone.utc) - self.start_at.astimezone(timezone.utc)
        if not timedelta(minutes=1) <= span <= timedelta(days=90):
            raise ValueError("planning window must span one minute to 90 days")
        return self

    @property
    def minutes(self):
        return int((self.end_at.astimezone(timezone.utc)
                    - self.start_at.astimezone(timezone.utc)).total_seconds() // 60)


class EffortRange(BaseModel):
    """An acknowledged estimate, not observed duration or a commitment."""
    model_config = ConfigDict(extra="forbid", frozen=True)
    min_minutes: int = Field(strict=True, ge=1, le=129600)
    max_minutes: int = Field(strict=True, ge=1, le=129600)

    @model_validator(mode="after")
    def ordered(self):
        if self.max_minutes < self.min_minutes:
            raise ValueError("effort range must increase")
        return self


class WindowedEffort(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    window: PlanningWindow
    effort: EffortRange

    @model_validator(mode="after")
    def fits_window(self):
        if self.effort.max_minutes > self.window.minutes:
            raise ValueError("USER strategy effort exceeds its observation window")
        return self


class UserTimeBudget(BaseModel):
    """Available USER effort for persona goals, net of outside commitments.

    Zero is an explicitly reported absence of time; None at the input
    level means unknown. A budget neither books time nor permits action.
    """
    model_config = ConfigDict(extra="forbid", frozen=True)
    window: PlanningWindow
    available_minutes: int = Field(strict=True, ge=0, le=129600)
    limitations: str | None = Field(default=None, min_length=1, max_length=400)

    @model_validator(mode="after")
    def fits_window(self):
        if self.available_minutes > self.window.minutes:
            raise ValueError("availability exceeds elapsed window")
        if self.limitations is not None and not self.limitations.strip():
            raise ValueError("blank user limitation")
        return self


class GoalPursuitInput(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    kind: Literal["PURSUIT"] = "PURSUIT"
    goal_id: UUID
    expected_goal_version: int = Field(ge=1)
    commitment: Literal["UNKNOWN", "EXPLORING", "COMMITTED", "DEFERRED"]
    conditions: str | None = Field(default=None, min_length=1, max_length=400)
    expires_at: datetime | None = None

    @model_validator(mode="after")
    def valid_commitment(self):
        if self.commitment == "UNKNOWN" and (self.conditions is not None or self.expires_at is not None):
            raise ValueError("unknown commitment cannot carry conditions or expiry")
        if self.conditions is not None and not self.conditions.strip():
            raise ValueError("blank pursuit conditions")
        if self.expires_at is not None and self.expires_at.utcoffset() is None:
            raise ValueError("pursuit expiry requires explicit timezone")
        return self


class TaskEffortInput(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    kind: Literal["TASK_EFFORT"] = "TASK_EFFORT"
    task_id: UUID
    expected_task_version: int = Field(ge=1)
    estimate: EffortRange | None
    # Explicit membership for workload comparison, not a scheduled slot.
    # Absent preserves the legacy per-occurrence estimate/approval shape.
    window: PlanningWindow | None = None

    @model_validator(mode="after")
    def window_requires_estimate(self):
        if self.window is not None and (self.estimate is None
            or self.estimate.max_minutes > self.window.minutes):
            raise ValueError("windowed Task estimate requires effort fitting its stated window")
        return self

    @model_serializer(mode="wrap")
    def serialize_effort(self, handler):
        data = handler(self)
        if self.window is None:
            data.pop("window", None)
        return data


class StrategyEffortInput(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    kind: Literal["STRATEGY_EFFORT"] = "STRATEGY_EFFORT"
    goal_id: UUID
    expected_goal_version: int = Field(ge=1)
    selection_id: UUID
    estimate: WindowedEffort | None


class AvailabilityInput(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    kind: Literal["AVAILABILITY"] = "AVAILABILITY"
    budget: UserTimeBudget | None


PlanningInput = Annotated[
    GoalPursuitInput | TaskEffortInput | StrategyEffortInput | AvailabilityInput,
    Field(discriminator="kind"),
]
PlanningInputKind = Literal["PURSUIT", "TASK_EFFORT", "STRATEGY_EFFORT", "AVAILABILITY"]


class PlanningInputView(BaseModel):
    """Latest owner fact only; no fallback to an older approved value."""
    model_config = ConfigDict(extra="forbid", frozen=True)
    kind: PlanningInputKind
    subject_id: UUID
    revision: int = Field(ge=0)
    event_id: UUID | None = None
    state: Literal["UNRECORDED", "CURRENT", "FUTURE_WINDOW", "EXPIRED",
                   "UNKNOWN", "REASSESSMENT_REQUIRED"]
    value: PlanningInput | None = None
    dispatch_authorized: Literal[False] = False

    @model_validator(mode="after")
    def valid_projection(self):
        if (self.revision == 0) != (self.event_id is None):
            raise ValueError("planning revision requires an event pin")
        if (self.state == "UNRECORDED") != (self.revision == 0):
            raise ValueError("unrecorded input must have revision zero")
        if (self.value is not None) != (self.state in ("CURRENT", "FUTURE_WINDOW")):
            raise ValueError("only current or future facts expose a value")
        if self.value is not None:
            value = self.value
            if value.kind != self.kind:
                raise ValueError("planning fact kind mismatch")
            if value.kind == "PURSUIT":
                if value.goal_id != self.subject_id or value.commitment == "UNKNOWN":
                    raise ValueError("pursuit fact identity or value mismatch")
            elif value.kind == "TASK_EFFORT":
                if value.task_id != self.subject_id or value.estimate is None:
                    raise ValueError("Task effort identity or value mismatch")
            elif value.kind == "STRATEGY_EFFORT":
                if value.selection_id != self.subject_id or value.estimate is None:
                    raise ValueError("strategy effort identity or value mismatch")
            elif value.budget is None:
                raise ValueError("availability requires a known budget")
            if self.state == "FUTURE_WINDOW" and value.kind not in ("AVAILABILITY", "STRATEGY_EFFORT"):
                raise ValueError("only a windowed input can have a future window")
        return self
