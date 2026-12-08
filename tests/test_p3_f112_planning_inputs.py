"""F11.2 durable planning facts through real owner transactions.

Synthetic semantic model, actual approval, journal, Memory fences and CAS.
"""
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

psycopg = pytest.importorskip("psycopg")

from persona_agent.goal_contracts import SetPlanningInputCommand
from persona_agent.goal_plan_advice import assess_goal_plan
from persona_agent.goal_planning_inputs import record_planning_input, read_planning_input
from persona_agent.goal_state import list_goals
from persona_agent.planning_input_contracts import (
    AvailabilityInput, EffortRange, GoalPursuitInput, PlanningWindow,
    StrategyEffortInput, TaskEffortInput, UserTimeBudget, WindowedEffort,
)
from persona_agent.runtime import IdempotencyConflict, PermissionDenied, VersionConflict
from persona_agent.task_state import list_tasks
from test_goal_dependency_readiness import setup, version
from test_goal_planning import accept_contribution, contribution_command, create_planning_goal, plan
from test_p3_f84_contextual_goal_advice import ContextGateway, NeverInfer, add_task, request
from test_phase3_goals import actor, authorize, call, turn
from test_strategy_effectiveness import _candidate, _selection
from workflow_evidence_helpers import invalidate, link_memory


def window():
    now = datetime.now(timezone.utc)
    return PlanningWindow(start_at=now - timedelta(minutes=5),
                          end_at=now + timedelta(days=7))


def command(dsn, user, instance, conv, value, revision=0):
    quote = "Record this exact reviewed planning fact."
    source = turn(dsn, user, instance, conv, quote)
    return SetPlanningInputCommand(instance_id=instance, expected_generation=1,
        idempotency_key=uuid4().hex, conversation_id=conv, evidence_turn_id=source.turn_id,
        evidence_quote=quote, planning_input=value, expected_revision=revision)


def approve(dsn, user, instance, cmd):
    return authorize(dsn, user, instance, cmd)


def record(dsn, user, instance, conv, value, revision=0):
    cmd = approve(dsn, user, instance, command(dsn, user, instance, conv, value, revision))
    return call(dsn, record_planning_input, actor(user), cmd), cmd


def read(dsn, user, instance, kind, subject):
    return call(dsn, read_planning_input, actor(user), instance, kind, subject)


def budget(minutes, w=None):
    return AvailabilityInput(budget=UserTimeBudget(window=w or window(),
        available_minutes=minutes, limitations="Outside commitments already excluded"))


def test_availability_approval_cas_replay_zero_and_scope(dsn):
    user, instance, conv, (root,) = setup(dsn, 1)
    assert read(dsn, user, instance, "AVAILABILITY", instance).state == "UNRECORDED"
    cmd = command(dsn, user, instance, conv, budget(0))
    with pytest.raises(PermissionDenied):
        call(dsn, record_planning_input, actor(user), cmd)
    approved = approve(dsn, user, instance, cmd)
    first = call(dsn, record_planning_input, actor(user), approved)
    assert first.revision == 1 and not first.dispatch_authorized
    replay = call(dsn, record_planning_input, actor(user), approved)
    assert replay.replayed and replay.event_id == first.event_id
    with pytest.raises(IdempotencyConflict):
        call(dsn, record_planning_input, actor(user),
             approved.model_copy(update={"expected_revision": 1}))
    current = read(dsn, user, instance, "AVAILABILITY", instance)
    assert current.state == "CURRENT" and current.value.budget.available_minutes == 0
    stale = approve(dsn, user, instance, command(dsn, user, instance, conv, budget(120)))
    with pytest.raises(VersionConflict, match="revision changed"):
        call(dsn, record_planning_input, actor(user), stale)
    cleared, _ = record(dsn, user, instance, conv, AvailabilityInput(budget=None), 1)
    unknown = read(dsn, user, instance, "AVAILABILITY", instance)
    assert unknown.state == "UNKNOWN" and unknown.value is None and unknown.revision == 2
    assert unknown.event_id == cleared.event_id
    other, other_instance, _, _ = setup(dsn, 1)
    with pytest.raises(PermissionDenied):
        read(dsn, other, instance, "AVAILABILITY", instance)
    assert read(dsn, other, other_instance, "AVAILABILITY", other_instance).state == "UNRECORDED"
    with psycopg.connect(dsn, autocommit=True) as conn:
        assert conn.execute(
            "SELECT count(*) FROM events WHERE user_id=%s AND event_type='goal.planning.input.recorded.v1'",
            (user,)).fetchone() == (2,)
        assert conn.execute("SELECT count(*) FROM operations WHERE user_id=%s",
                            (user,)).fetchone() == (0,)


def test_pursuit_and_effort_context_preserve_distinct_goal_task_and_strategy_state(dsn):
    user, instance, conv, (root, other) = setup(dsn, 2)
    child = create_planning_goal(dsn, user, instance, conv, "inspect screws", parent=root)
    accept_contribution(dsn, user, instance, contribution_command(
        dsn, user, instance, conv, root, child))
    strategy_id, _ = _candidate(dsn, user, instance, conv, root, "Weekend preparation")
    selection_id, _ = _selection(dsn, user, instance, conv, root, strategy_id)
    # Strategy selection is material to the previously reviewed child edge.
    # Prove the existing owner stop before explicitly renewing contribution;
    # the new planning facts must not bypass that boundary.
    stale = plan(dsn, user, instance, root)
    branch, = stale.snapshot.branches
    assert branch.contribution_state == "REASSESSMENT_REQUIRED"
    assert stale.snapshot.next_review == "CONTRIBUTION_REVIEW"
    with psycopg.connect(dsn, autocommit=True) as conn:
        stopped = assess_goal_plan(conn, actor(user), request(instance, stale), NeverInfer())
        assert stopped.reason_code == "OWNER_STOP" and stopped.finding is None
    accept_contribution(dsn, user, instance, contribution_command(
        dsn, user, instance, conv, root, child, previous=branch.contribution_review_id))
    task = add_task(dsn, user, instance, conv, child, "Inspect four screws", "Four screws inspected")
    before_goals = call(dsn, list_goals, actor(user), instance)
    before_tasks = call(dsn, list_tasks, actor(user), instance, child)
    record(dsn, user, instance, conv, GoalPursuitInput(goal_id=root,
        expected_goal_version=version(dsn, user, instance, root), commitment="COMMITTED"))
    record(dsn, user, instance, conv, GoalPursuitInput(goal_id=child,
        expected_goal_version=version(dsn, user, instance, child), commitment="DEFERRED",
        conditions="Until after work"))
    record(dsn, user, instance, conv, GoalPursuitInput(goal_id=other,
        expected_goal_version=version(dsn, user, instance, other), commitment="EXPLORING"))
    record(dsn, user, instance, conv, TaskEffortInput(task_id=task.task_id,
        expected_task_version=before_tasks[0].version,
        estimate=EffortRange(min_minutes=25, max_minutes=35)))
    w = window()
    record(dsn, user, instance, conv, StrategyEffortInput(goal_id=root,
        expected_goal_version=version(dsn, user, instance, root), selection_id=selection_id,
        estimate=WindowedEffort(window=w, effort=EffortRange(min_minutes=90, max_minutes=120))))
    record(dsn, user, instance, conv, budget(120, w))
    assert call(dsn, list_goals, actor(user), instance) == before_goals
    assert call(dsn, list_tasks, actor(user), instance, child) == before_tasks
    with psycopg.connect(dsn, autocommit=True) as conn:
        gateway = ContextGateway(conn)
        view = plan(dsn, user, instance, root)
        assert view.snapshot.reviewable, view.snapshot.next_review
        assert view.snapshot.branches[0].contribution_state == "CURRENT"
        result = assess_goal_plan(conn, actor(user), request(instance, view), gateway)
        assert result.reason_code == "MODEL_ADVICE", result.reason_code
        assert gateway.calls == 1
        facts = {(p["kind"], p["subject_id"]): p for p in gateway.data["planning_inputs"]}
        assert set(facts) == {("PURSUIT", str(root)), ("PURSUIT", str(child)),
                              ("TASK_EFFORT", str(task.task_id)),
                              ("STRATEGY_EFFORT", str(selection_id)),
                              ("AVAILABILITY", str(instance))}
        assert facts["PURSUIT", str(root)]["value"]["commitment"] == "COMMITTED"
        assert facts["PURSUIT", str(child)]["value"]["commitment"] == "DEFERRED"
        assert facts["TASK_EFFORT", str(task.task_id)]["value"]["estimate"] == {
            "min_minutes": 25, "max_minutes": 35}
        assert facts["STRATEGY_EFFORT", str(selection_id)]["value"]["estimate"]["effort"] == {
            "min_minutes": 90, "max_minutes": 120}
        assert facts["AVAILABILITY", str(instance)]["value"]["budget"]["available_minutes"] == 120
        assert all(not f["dispatch_authorized"] for f in facts.values())
        assert not result.dispatch_authorized and result.approval_required
        assert plan(dsn, user, instance, root).latest_review_id is None
        assert conn.execute("SELECT count(*) FROM operations WHERE user_id=%s",
                            (user,)).fetchone() == (0,)


@pytest.mark.parametrize("change", ["revision", "source_withdrawal"])
def test_changed_planning_fact_during_inference_discards_advice(dsn, change):
    user, instance, conv, (root,) = setup(dsn, 1)
    add_task(dsn, user, instance, conv, root, "Inspect the bracket", "Inspection recorded")
    w = window()
    first, _ = record(dsn, user, instance, conv, budget(120, w))
    second, cmd = record(dsn, user, instance, conv, budget(60, w), 1)
    saved = link_memory(dsn, user, instance, conv, cmd.evidence_turn_id)
    view = plan(dsn, user, instance, root)
    def change_fact():
        if change == "revision":
            record(dsn, user, instance, conv, budget(30, w), 2)
        else:
            invalidate(dsn, user, instance, saved, "EXPIRE")
    with psycopg.connect(dsn, autocommit=True) as conn:
        gateway = ContextGateway(conn, callback=change_fact)
        with pytest.raises(VersionConflict, match="semantic planning context changed"):
            assess_goal_plan(conn, actor(user), request(instance, view), gateway)
        assert gateway.calls == 1
        assert plan(dsn, user, instance, root).latest_review_id is None
    latest = read(dsn, user, instance, "AVAILABILITY", instance)
    if change == "revision":
        assert latest.revision == 3 and latest.value.budget.available_minutes == 30
    else:
        assert latest.revision == 2 and latest.event_id == second.event_id
        assert latest.state == "REASSESSMENT_REQUIRED" and latest.value is None
        assert latest.event_id != first.event_id


def test_withdrawn_approval_rolls_back_record_and_expired_window_rejected(dsn):
    user, instance, conv, (root,) = setup(dsn, 1)
    cmd = approve(dsn, user, instance, command(dsn, user, instance, conv, budget(20)))
    saved = link_memory(dsn, user, instance, conv, cmd.approval_turn_id)
    invalidate(dsn, user, instance, saved, "EXPIRE")
    with pytest.raises(VersionConflict, match="source evidence"):
        call(dsn, record_planning_input, actor(user), cmd)
    assert read(dsn, user, instance, "AVAILABILITY", instance).state == "UNRECORDED"
    with psycopg.connect(dsn, autocommit=True) as conn:
        assert conn.execute("SELECT count(*) FROM command_receipts WHERE user_id=%s AND idempotency_key=%s",
                            (user, cmd.idempotency_key)).fetchone() == (0,)
        assert conn.execute("SELECT count(*) FROM events WHERE user_id=%s AND event_type='goal.planning.input.recorded.v1'",
                            (user,)).fetchone() == (0,)
    now = datetime.now(timezone.utc)
    expired = PlanningWindow(start_at=now - timedelta(days=2), end_at=now - timedelta(days=1))
    with pytest.raises(VersionConflict, match="expired"):
        record(dsn, user, instance, conv, budget(20, expired))


def test_selected_strategy_effort_does_not_transfer_to_new_selection(dsn):
    user, instance, conv, (root,) = setup(dsn, 1)
    sid, _ = _candidate(dsn, user, instance, conv, root, "First approach")
    selection, _ = _selection(dsn, user, instance, conv, root, sid)
    estimate = WindowedEffort(window=window(), effort=EffortRange(min_minutes=30, max_minutes=45))
    record(dsn, user, instance, conv, StrategyEffortInput(goal_id=root,
        expected_goal_version=version(dsn, user, instance, root), selection_id=selection,
        estimate=estimate))
    other, _ = _candidate(dsn, user, instance, conv, root, "Second approach")
    new_selection, _ = _selection(dsn, user, instance, conv, root, other)
    assert read(dsn, user, instance, "STRATEGY_EFFORT", new_selection).state == "UNRECORDED"
    with pytest.raises(VersionConflict, match="selection changed"):
        record(dsn, user, instance, conv, StrategyEffortInput(goal_id=root,
            expected_goal_version=version(dsn, user, instance, root), selection_id=selection,
            estimate=estimate), 1)
    add_task(dsn, user, instance, conv, root, "Inspect the bracket", "Inspection recorded")
    with psycopg.connect(dsn, autocommit=True) as conn:
        gateway = ContextGateway(conn)
        assess_goal_plan(conn, actor(user), request(instance, plan(dsn, user, instance, root)), gateway)
        assert gateway.data["planning_inputs"] == []
        assert gateway.data["goal_contexts"][0]["selection_id"] == str(new_selection)


def test_future_window_expiry_and_no_old_budget_fallback(dsn, monkeypatch):
    # Synthetic clock isolates projection boundaries; no sleep or real
    # workload measurement. Records are committed through the owner.
    import persona_agent.goal_planning_inputs as owner
    user, instance, conv, (root,) = setup(dsn, 1)
    now = datetime.now(timezone.utc)
    old, _ = record(dsn, user, instance, conv, budget(100))
    w = PlanningWindow(start_at=now + timedelta(days=1), end_at=now + timedelta(days=2))
    newer, _ = record(dsn, user, instance, conv, budget(40, w), 1)
    assert read(dsn, user, instance, "AVAILABILITY", instance).state == "FUTURE_WINDOW"
    monkeypatch.setattr(owner, "_now", lambda cur: w.start_at)
    active = read(dsn, user, instance, "AVAILABILITY", instance)
    assert active.state == "CURRENT" and active.value.budget.available_minutes == 40
    monkeypatch.setattr(owner, "_now", lambda cur: w.end_at)
    expired = read(dsn, user, instance, "AVAILABILITY", instance)
    assert expired.state == "EXPIRED" and expired.value is None
    assert expired.event_id == newer.event_id and expired.event_id != old.event_id


def test_concurrent_approved_revisions_have_one_winner(dsn):
    from concurrent.futures import ThreadPoolExecutor

    user, instance, conv, (root,) = setup(dsn, 1)
    w = window()
    proposals = [approve(dsn, user, instance, command(dsn, user, instance, conv, budget(n, w)))
                 for n in (30, 60)]

    def commit(cmd):
        try:
            return call(dsn, record_planning_input, actor(user), cmd)
        except VersionConflict:
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(commit, proposals))
    winners = [r for r in results if r is not None]
    assert len(winners) == 1
    assert read(dsn, user, instance, "AVAILABILITY", instance).event_id == winners[0].event_id
    with psycopg.connect(dsn, autocommit=True) as conn:
        assert conn.execute(
            "SELECT count(*) FROM events WHERE user_id=%s AND event_type='goal.planning.input.recorded.v1'",
            (user,)).fetchone() == (1,)
