"""F10.4: cross-cycle acceptance of the supported USER count contract.

Real owner commands and approvals; historical calendar and source timestamps
are synthetic as in F10.3. No independently measured activity is simulated.
"""
from datetime import timedelta
from zoneinfo import ZoneInfo

import pytest

psycopg = pytest.importorskip("psycopg")

from persona_agent import task_state
from persona_agent.conversation_contracts import ModelReply
from persona_agent.goal_contracts import GoalOutcomeWindow
from persona_agent.goal_cycle_contracts import cycle_instants
from persona_agent.goal_lifecycle import declare_one_time_goal, read_goal_lifecycle
from persona_agent.runtime import VersionConflict
from test_mvp06a_goal_conversation import answer
from test_mvp06c_goal_cycles import helpers, plan, command_for, create
from test_p3_f103_recurring_metric_assessment import (
    accept, candidate, past_cycle, read, review_command,
)
from test_phase3_goals import authorize, lifecycle_command
from test_phase3_tasks import report_done, confirm_done, correction_command


def review(dsn, user, instance, conv, request, disposition):
    cand = candidate(dsn, user, request)
    assert cand.state == "REVIEWABLE"
    assert cand.snapshot.disposition == disposition
    assert cand.snapshot.independently_verified_count == 0
    return accept(dsn, user, authorize(
        dsn, user, instance, review_command(dsn, user, instance, conv, cand)))


@pytest.mark.parametrize("calendar", ["UTC", "Europe/Berlin"])
def test_reviewed_cycles_remain_independent_after_historical_correction(
    dsn, monkeypatch, calendar,
):
    actor, call, _, _, _ = helpers()
    user, instance, conv, goal, first, slots = past_cycle(
        dsn, monkeypatch, calendar)
    first_result = review(dsn, user, instance, conv, first, "MET")
    first_saved = read(dsn, user, first)
    assert first_saved.epistemic_status == "USER_CONFIRMED"
    assert first_saved.goal_status == "ACTIVE"

    # A distinct subsequent closed cycle uses its own ordinal and evidence.
    day = first.window.end_at.astimezone(ZoneInfo(calendar)).date()
    left, right = cycle_instants(day, day + timedelta(days=1), calendar)
    second = first.model_copy(update={"window": GoalOutcomeWindow(
        start_at=left, end_at=right)})
    with monkeypatch.context() as patch:
        patch.setattr(task_state, "_task_clock", lambda cur: left + timedelta(hours=6))
        planned = plan(dsn, user, instance, goal, window_start=day)
        assert planned.decision == "PROPOSE_ONE_TASK"
        assert planned.next_task.ordinal == 1
        assert planned.reported_count == planned.confirmed_count == 0
        cmd = command_for(dsn, user, instance, conv, planned.next_task)
        create(dsn, user, cmd)
        with psycopg.connect(dsn, autocommit=True) as conn:
            conn.execute("UPDATE goal_tasks SET created_at=%s WHERE task_id=%s",
                         (left + timedelta(hours=2), cmd.task_id))
        assert plan(dsn, user, instance, goal, window_start=day).reported_count == 0
        report = report_done(dsn, user, instance, conv, cmd.task_id, 1)
        with psycopg.connect(dsn, autocommit=True) as conn:
            conn.execute(
                """UPDATE conversation_turns SET created_at=%s WHERE turn_id=
                   (SELECT source_turn_id FROM task_outcome_reports WHERE report_id=%s)""",
                (left + timedelta(hours=4), report.report_id))
        reported = candidate(dsn, user, second).snapshot
        assert (reported.reported_count, reported.confirmed_count) == (1, 0)
        assert reported.disposition == "UNKNOWN"
        confirm_done(dsn, user, instance, conv, cmd.task_id,
                     report.version, report.report_id)
    second_result = review(dsn, user, instance, conv, second, "MET")
    second_saved = read(dsn, user, second)
    assert second_saved.epistemic_status == "USER_CONFIRMED"
    assert second_saved.recurring_metric.occurrences[0].task_id == cmd.task_id
    assert not second_saved.recurring_metric.partial_initial_cycle
    assert read(dsn, user, first).recurring_metric == first_saved.recurring_metric

    # An approved one-time declaration must not convert two successes
    # into terminal achievement.
    declaration = lifecycle_command(
        dsn, user, instance, conv, goal, second_result.goal_version, "declare")
    with pytest.raises(VersionConflict, match="recurring Goal"):
        call(dsn, declare_one_time_goal, actor(user),
             authorize(dsn, user, instance, declaration))

    # Correct only the older occurrence. Currentness is exact-window,
    # not a global Goal-version or historical-success flag.
    old_cmd, _, old_confirmation = slots[0]
    correction = correction_command(
        dsn, user, instance, conv, old_cmd.task_id, old_confirmation.version,
        confirmation_id=old_confirmation.confirmation_id)
    call(dsn, task_state.correct_task_outcome, actor(user), correction)
    stale = read(dsn, user, first)
    assert stale.state == "REQUIRES_REASSESSMENT"
    assert stale.assessment_id == first_result.entity_id
    assert stale.recorded_disposition == "MET" and stale.disposition == "UNKNOWN"
    assert stale.recurring_metric is None
    unaffected = read(dsn, user, second)
    assert unaffected.state == "CURRENT" and unaffected.disposition == "MET"
    assert unaffected.assessment_id == second_result.entity_id
    assert unaffected.recurring_metric == second_saved.recurring_metric
    replacement = review(dsn, user, instance, conv, first, "UNKNOWN")
    assert read(dsn, user, first).assessment_id == replacement.entity_id
    assert read(dsn, user, second).assessment_id == second_result.entity_id

    # A conversation giving advice and a planned occurrence are not
    # progress in a fresh cycle.
    class Chat:
        def generate(self, messages):
            return ModelReply("casual-test", "A short walk can help build a routine.")

    answer(dsn, user, instance, conv, "Any tips for my walks?", model=Chat())
    fresh = plan(dsn, user, instance, goal)
    assert fresh.decision == "PROPOSE_ONE_TASK"
    assert fresh.next_task.ordinal == 1
    assert fresh.reported_count == fresh.confirmed_count == fresh.independently_verified_count == 0
    create(dsn, user, command_for(dsn, user, instance, conv, fresh.next_task))
    pending = plan(dsn, user, instance, goal)
    assert pending.decision == "WAIT_FOR_EVIDENCE" and pending.reported_count == 0
    lifecycle = call(dsn, read_goal_lifecycle, actor(user), instance, goal)
    assert lifecycle.status == "ACTIVE" and not lifecycle.effective_achievement
    assert not lifecycle.dispatch_authorized
    with psycopg.connect(dsn, autocommit=True) as conn:
        assert conn.execute(
            "SELECT count(*) FROM operations WHERE user_id=%s", (user,)
        ).fetchone() == (0,)
        assert conn.execute(
            "SELECT count(*) FROM goal_achievement_closures WHERE goal_id=%s", (goal,)
        ).fetchone() == (0,)
        assert conn.execute(
            "SELECT previous_assessment_id FROM goal_outcome_assessments WHERE assessment_id=%s",
            (replacement.entity_id,)
        ).fetchone() == (first_result.entity_id,)
        assert conn.execute(
            "SELECT count(*) FROM goal_outcome_assessments WHERE goal_id=%s", (goal,)
        ).fetchone() == (3,)
