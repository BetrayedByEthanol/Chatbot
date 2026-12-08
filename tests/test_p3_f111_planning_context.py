"""F11.1: existing temporal/priority/strategy facts in recursive plan advice.

Real owner commands and source fences; model findings are synthetic.
No new commitment, duration, capacity or scheduling policy is inferred.
"""
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

psycopg = pytest.importorskip("psycopg")

from persona_agent.goal_contracts import CreateGoalCommand
from persona_agent.goal_plan_advice import assess_goal_plan
from persona_agent.goal_state import create_goal, list_goals
from persona_agent.runtime import VersionConflict
from persona_agent.task_state import list_tasks
from test_goal_arbitration import arbitration_command, record
from test_goal_dependency_readiness import setup
from test_goal_planning import (
    accept_contribution, contribution_command, create_planning_goal, plan,
)
from test_p3_f84_contextual_goal_advice import (
    ContextGateway, NeverInfer, add_task, request,
)
from test_phase3_goals import actor, authorize, call, seed, turn
from test_phase3_tasks import priority
from test_strategy_effectiveness import _candidate, _selection
from workflow_evidence_helpers import invalidate, link_memory


def test_temporal_strategy_and_task_priority_facts_follow_recursive_context(dsn):
    user, instance, _ = seed(dsn)
    conv = uuid4()
    now = datetime.now(timezone.utc)
    source = turn(dsn, user, instance, conv, "Prepare balanced meals this week.")
    command = CreateGoalCommand(
        instance_id=instance, expected_generation=1, idempotency_key=uuid4().hex,
        conversation_id=conv, evidence_turn_id=source.turn_id,
        evidence_quote="Prepare balanced meals this week.", goal_id=uuid4(),
        title="Balanced meals", desired_outcome="Prepare balanced meals",
        success_criterion="User confirms agreed meals were prepared",
        horizon="SHORT", target_at=now + timedelta(days=7),
        evaluation_start_at=now - timedelta(days=1),
        evaluation_end_at=now + timedelta(days=8),
    )
    call(dsn, create_goal, actor(user), authorize(dsn, user, instance, command))
    root = command.goal_id
    strategy_id, _ = _candidate(dsn, user, instance, conv, root, "Weekend preparation")
    selection_id, _ = _selection(dsn, user, instance, conv, root, strategy_id)
    child = create_planning_goal(dsn, user, instance, conv, "prepare ingredients", parent=root)
    accept_contribution(dsn, user, instance, contribution_command(
        dsn, user, instance, conv, root, child))
    first = add_task(dsn, user, instance, conv, child, "Wash vegetables", "Vegetables washed")
    second = add_task(dsn, user, instance, conv, child, "Chop vegetables", "Vegetables chopped")
    changed = priority(dsn, user, instance, conv, first.task_id, 1, "SET_DEADLINE",
                       deadline=now + timedelta(days=2))
    priority(dsn, user, instance, conv, first.task_id, changed.version,
             "PREFER_OVER", other=second.task_id)
    priority(dsn, user, instance, conv, second.task_id, 1, "RUN_AFTER", other=first.task_id)

    row = next(g for g in call(dsn, list_goals, actor(user), instance) if g.goal_id == root)
    assert row.target_at == command.target_at
    assert row.evaluation_start_at == command.evaluation_start_at
    assert row.evaluation_end_at == command.evaluation_end_at
    view = plan(dsn, user, instance, root)
    assert view.snapshot.reviewable
    with psycopg.connect(dsn, autocommit=True) as conn:
        gateway = ContextGateway(conn)
        result = assess_goal_plan(conn, actor(user), request(instance, view), gateway)
        assert result.recommendation == "SUFFICIENT_FOR_NOW" and gateway.calls == 1
        data = gateway.data
        contexts = {g["goal_id"]: g for g in data["goal_contexts"]}
        assert set(contexts) == {str(root), str(child)}
        root_context = contexts[str(root)]
        assert root_context["horizon"] == "SHORT"
        assert datetime.fromisoformat(root_context["target_at"]) == command.target_at
        assert datetime.fromisoformat(root_context["evaluation_start_at"]) == command.evaluation_start_at
        assert datetime.fromisoformat(root_context["evaluation_end_at"]) == command.evaluation_end_at
        assert root_context["selection_id"] == str(selection_id)
        assert root_context["strategy_id"] == str(strategy_id)
        assert root_context["strategy_state"] == "CURRENT"
        assert root_context["strategy_approach"] == "Prepare ingredients in advance and review weekly"
        assert contexts[str(child)]["parent_goal_id"] == str(root)
        assert contexts[str(child)]["target_at"] is None
        assert contexts[str(child)]["strategy_state"] == "NOT_SELECTED"
        items = {i["entity_id"]: i for i in data["items"]}
        first_context = items[str(first.task_id)]["task_constraints"]
        second_context = items[str(second.task_id)]["task_constraints"]
        assert datetime.fromisoformat(first_context["deadline"]) == now + timedelta(days=2)
        assert first_context["preferred_over"] == [str(second.task_id)]
        assert not first_context["exclusive_only"]
        assert second_context["run_after"] == [str(first.task_id)]
        assert items[str(second.task_id)]["blockers"] == ["PREREQUISITE_NOT_CONFIRMED"]
        assert not result.dispatch_authorized and result.approval_required
        # A child-only assessment still receives its actual ancestor dates.
        leaf = ContextGateway(conn)
        assess_goal_plan(conn, actor(user), request(instance, plan(dsn, user, instance, child)), leaf)
        assert {g["goal_id"] for g in leaf.data["goal_contexts"]} == {str(root), str(child)}
        assert conn.execute("SELECT count(*) FROM goal_plan_reviews WHERE goal_id=%s",
                            (root,)).fetchone() == (0,)


def test_current_root_arbitration_is_scoped_and_change_discards_advice(dsn):
    user, instance, conv, (root, other, unrelated, fourth) = setup(dsn, 4)
    add_task(dsn, user, instance, conv, root, "Inspect the bracket", "Inspection recorded")
    record(dsn, user, instance, arbitration_command(
        dsn, user, instance, conv, root, other, decision="PREFER", preferred=root))
    record(dsn, user, instance, arbitration_command(
        dsn, user, instance, conv, unrelated, fourth, decision="PREFER", preferred=unrelated))
    view = plan(dsn, user, instance, root)
    with psycopg.connect(dsn, autocommit=True) as conn:
        gateway = ContextGateway(conn)
        result = assess_goal_plan(conn, actor(user), request(instance, view), gateway)
        entry, = gateway.data["goal_priorities"]
        assert entry["competing_goal_id"] == str(other)
        assert entry["arbitration"]["state"] == "PREFERENCE_CURRENT"
        assert entry["arbitration"]["preferred_goal_id"] == str(root)
        assert not entry["arbitration"]["exclusive"] and not result.dispatch_authorized
        def change():
            record(dsn, user, instance, arbitration_command(
                dsn, user, instance, conv, root, other,
                decision="PREFER", preferred=other, revision=1))
        racing = ContextGateway(conn, callback=change)
        with pytest.raises(VersionConflict, match="semantic planning context changed"):
            assess_goal_plan(conn, actor(user), request(instance, view), racing)
        assert racing.calls == 1
        assert plan(dsn, user, instance, root).latest_review_id is None


def test_selected_strategy_withdrawal_invalidates_advice_without_fallback(dsn):
    user, instance, conv, (root,) = setup(dsn, 1)
    sid, source = _candidate(dsn, user, instance, conv, root, "Current approach")
    _selection(dsn, user, instance, conv, root, sid)
    add_task(dsn, user, instance, conv, root, "Inspect the bracket", "Inspection recorded")
    memory = link_memory(dsn, user, instance, conv, source.turn_id)
    view = plan(dsn, user, instance, root)
    with psycopg.connect(dsn, autocommit=True) as conn:
        gateway = ContextGateway(conn, callback=lambda: invalidate(
            dsn, user, instance, memory, "EXPIRE"))
        with pytest.raises(VersionConflict, match="semantic planning"):
            assess_goal_plan(conn, actor(user), request(instance, view), gateway)
        assert gateway.calls == 1
        assert plan(dsn, user, instance, root).latest_review_id is None
        stale = plan(dsn, user, instance, root)
        result = assess_goal_plan(conn, actor(user), request(instance, stale), NeverInfer())
        assert result.reason_code == "OWNER_STOP" and result.finding is None


@pytest.mark.parametrize("calendar", ["UTC", "Europe/Berlin"])
def test_existing_recurring_window_is_projected_into_task_and_plan(dsn, calendar):
    from test_p3_f103_recurring_metric_assessment import daily
    from test_mvp06c_goal_cycles import plan as cycle_plan, command_for, create

    user, instance, conv, goal = daily(dsn, calendar, 1)
    cycle = cycle_plan(dsn, user, instance, goal)
    task = command_for(dsn, user, instance, conv, cycle.next_task)
    create(dsn, user, task)
    projected, = call(dsn, list_tasks, actor(user), instance, goal)
    assert projected.recurring_window.calendar_timezone == calendar
    assert projected.recurring_window.start_at == cycle.window_start_at
    assert projected.recurring_window.end_at == cycle.window_end_at
    with psycopg.connect(dsn, autocommit=True) as conn:
        gateway = ContextGateway(conn)
        assess_goal_plan(conn, actor(user), request(instance, plan(dsn, user, instance, goal)), gateway)
        item, = gateway.data["items"]
        window = item["task_constraints"]["recurring_window"]
        assert window["calendar_timezone"] == calendar
        assert datetime.fromisoformat(window["start_at"]) == cycle.window_start_at
        assert datetime.fromisoformat(window["end_at"]) == cycle.window_end_at
