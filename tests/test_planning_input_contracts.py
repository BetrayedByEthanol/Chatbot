"""F11.2 no-driver validation of bounded planning facts."""
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from pydantic import ValidationError

from persona_agent.goal_contracts import SetPlanningInputCommand, goal_action_approval_phrase
from persona_agent.planning_input_contracts import (
    AvailabilityInput, EffortRange, GoalPursuitInput, PlanningInputView,
    PlanningWindow, UserTimeBudget, WindowedEffort,
)


@pytest.mark.parametrize("lo,hi", [(0, 10), (15, 10), (1, 129601), (True, 5), (1, "5")])
def test_effort_range_is_bounded_and_not_coerced(lo, hi):
    with pytest.raises(ValidationError):
        EffortRange(min_minutes=lo, max_minutes=hi)


def test_window_is_elapsed_time_and_bounds_capacity():
    start = datetime(2026, 3, 29, 1, tzinfo=timezone(timedelta(hours=1)))
    end = datetime(2026, 3, 29, 4, tzinfo=timezone(timedelta(hours=2)))
    window = PlanningWindow(start_at=start, end_at=end)
    assert window.minutes == 120
    assert UserTimeBudget(window=window, available_minutes=0).available_minutes == 0
    assert AvailabilityInput(budget=None).budget is None
    with pytest.raises(ValidationError):
        UserTimeBudget(window=window, available_minutes=121)
    with pytest.raises(ValidationError):
        WindowedEffort(window=window, effort=EffortRange(min_minutes=120, max_minutes=121))
    with pytest.raises(ValidationError):
        PlanningWindow(start_at=start.replace(tzinfo=None), end_at=end)
    with pytest.raises(ValidationError):
        PlanningWindow(start_at=start, end_at=start + timedelta(days=91))


def test_unknown_pursuit_cannot_invent_conditions():
    with pytest.raises(ValidationError):
        GoalPursuitInput(goal_id=uuid4(), expected_goal_version=1,
                         commitment="UNKNOWN", conditions="Agreed every Monday")
    value = GoalPursuitInput(goal_id=uuid4(), expected_goal_version=1,
                             commitment="DEFERRED", conditions="Until exams are over")
    assert value.commitment == "DEFERRED"


def test_projection_and_approval_preserve_unknown_and_no_authority():
    instance = uuid4()
    unknown = PlanningInputView(kind="AVAILABILITY", subject_id=instance,
                               revision=0, state="UNRECORDED")
    assert unknown.value is None and not unknown.dispatch_authorized
    with pytest.raises(ValidationError):
        PlanningInputView(kind="AVAILABILITY", subject_id=instance,
                          revision=1, event_id=uuid4(), state="REASSESSMENT_REQUIRED",
                          value=AvailabilityInput(budget=None))
    with pytest.raises(ValidationError):
        PlanningInputView(kind="AVAILABILITY", subject_id=instance,
                          revision=1, event_id=uuid4(), state="UNKNOWN",
                          dispatch_authorized=True)
    command = SetPlanningInputCommand(instance_id=instance, expected_generation=1,
        idempotency_key="test", conversation_id=uuid4(), evidence_turn_id=uuid4(),
        evidence_quote="Review this fact.", planning_input=AvailabilityInput(budget=None),
        expected_revision=0)
    assert goal_action_approval_phrase(command) != goal_action_approval_phrase(
        command.model_copy(update={"expected_revision": 1}))
    assert goal_action_approval_phrase(command) == goal_action_approval_phrase(
        command.model_copy(update={"approval_turn_id": uuid4(), "idempotency_key": "retry"}))
