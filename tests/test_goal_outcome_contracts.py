from datetime import datetime,timedelta,timezone
from uuid import uuid4

import pytest
from pydantic import ValidationError

from persona_agent.goal_contracts import GoalOutcomeWindow,ReviewGoalOutcomeCommand,GoalAgentCompletionPin


def request(**changes):
    now=datetime.now(timezone.utc)
    data=dict(instance_id=uuid4(),expected_generation=1,idempotency_key="review",
              conversation_id=uuid4(),evidence_turn_id=uuid4(),evidence_quote="Review the outcome",
              goal_id=uuid4(),expected_goal_version=1,
              window=GoalOutcomeWindow(start_at=now-timedelta(days=1),end_at=now),
              disposition="MET",basis="USER_REPORTS",report_ids=(uuid4(),))
    data.update(changes)
    return ReviewGoalOutcomeCommand(**data)


def test_goal_review_rejects_empty_negative_and_fabricated_independence():
    with pytest.raises(ValidationError):
        request(disposition="NOT_MET",report_ids=())
    with pytest.raises(ValidationError):
        request(basis="VERIFIED_AGENT_TASK",report_ids=())
    with pytest.raises(ValidationError):
        request(disposition="NOT_MET",basis="INSUFFICIENT_EVIDENCE",report_ids=())
    with pytest.raises(ValidationError):
        request(disposition="UNKNOWN",basis="USER_REPORTS")
    with pytest.raises(ValidationError):
        request(report_ids=(uuid4(),)*2)
    with pytest.raises(ValidationError):
        request(report_ids=tuple(uuid4() for _ in range(17)))
    assert request(disposition="UNKNOWN",basis="INSUFFICIENT_EVIDENCE",report_ids=()).disposition=="UNKNOWN"
    assert request(basis="VERIFIED_AGENT_TASK",report_ids=(),
        agent_completion=GoalAgentCompletionPin(task_id=uuid4(),completion_id=uuid4())).disposition=="MET"


def test_goal_outcome_windows_are_ordered_and_timezone_aware():
    now=datetime.now(timezone.utc)
    with pytest.raises(ValidationError):
        GoalOutcomeWindow(start_at=now,end_at=now)
    with pytest.raises(ValidationError):
        GoalOutcomeWindow(start_at=now.replace(tzinfo=None),end_at=now)

def metric_snapshot(*,confirmed=True,calendar="UTC",day=None):
    from datetime import date
    from persona_agent.goal_contracts import RecurringMetricOccurrencePin,RecurringMetricSnapshot
    from persona_agent.goal_cycle_contracts import cycle_instants
    start=day or date(2026,3,29)
    end=start+timedelta(days=1)
    left,right=cycle_instants(start,end,calendar)
    occurrence=RecurringMetricOccurrencePin(
        ordinal=1,task_id=uuid4(),task_version=3 if confirmed else 2,
        task_status="USER_CONFIRMED" if confirmed else "USER_REPORTED_DONE",
        evidence_state="USER_CONFIRMED" if confirmed else "USER_REPORTED",
        report_id=uuid4(),source_turn_id=uuid4(),confirmation_id=uuid4() if confirmed else None)
    return RecurringMetricSnapshot(goal_id=uuid4(),objective_sha256="a"*64,criterion_sha256="b"*64,
        verb="complete",unit="walk",period="day",target=1,calendar_timezone=calendar,
        window_start=start,window_end=end,window=GoalOutcomeWindow(start_at=left,end_at=right),
        partial_initial_cycle=False,origin_event_ids=(uuid4(),),occurrences=(occurrence,),
        reported_count=1,confirmed_count=int(confirmed),disposition="MET" if confirmed else "UNKNOWN")


@pytest.mark.parametrize("calendar,hours",[("UTC",24),("Europe/Berlin",23)])
def test_recurring_snapshot_has_exact_calendar_and_stable_digest(calendar,hours):
    from persona_agent.goal_contracts import RecurringMetricSnapshot
    snapshot=metric_snapshot(calendar=calendar)
    assert snapshot.window.end_at-snapshot.window.start_at==timedelta(hours=hours)
    assert snapshot.digest()==RecurringMetricSnapshot.model_validate_json(snapshot.model_dump_json()).digest()
    assert len(snapshot.digest())==64 and snapshot.independently_verified_count==0


@pytest.mark.parametrize("change",[
    {"reported_count":2},{"confirmed_count":0},{"disposition":"NOT_MET"},
    {"independently_verified_count":1},{"direct_report_ids":(uuid4(),)},
    {"occurrences":()},{"partial_initial_cycle":None},
])
def test_recurring_snapshot_rejects_invented_counts_and_positive_conflicts(change):
    from persona_agent.goal_contracts import RecurringMetricSnapshot
    original=metric_snapshot()
    with pytest.raises(ValidationError):
        RecurringMetricSnapshot.model_validate({**original.model_dump(),**change})


def test_recurring_review_has_separate_approval_shape_and_no_inferred_failure():
    from persona_agent.goal_contracts import ReviewRecurringGoalOutcomeCommand,goal_action_approval_phrase
    old=request()
    fields=old.model_dump()
    fields.update(basis="RECURRING_USER_COUNT",report_ids=(),snapshot_sha256="a"*64)
    cmd=ReviewRecurringGoalOutcomeCommand.model_validate(fields)
    assert cmd.disposition=="MET" and cmd.snapshot_sha256=="a"*64
    assert goal_action_approval_phrase(cmd)!=goal_action_approval_phrase(old)
    assert goal_action_approval_phrase(cmd)!=goal_action_approval_phrase(
        cmd.model_copy(update={"snapshot_sha256":"b"*64}))
    assert "snapshot_sha256" not in old.model_dump()
    for change in ({"disposition":"NOT_MET"},{"snapshot_sha256":"wrong"},
                   {"agent_completion":GoalAgentCompletionPin(task_id=uuid4(),completion_id=uuid4())}):
        with pytest.raises(ValidationError):
            ReviewRecurringGoalOutcomeCommand.model_validate({**fields,**change})
    with pytest.raises(ValidationError):
        ReviewGoalOutcomeCommand.model_validate(fields)


def test_unconfirmed_occurrence_and_direct_report_do_not_establish_met():
    from persona_agent.goal_contracts import RecurringMetricSnapshot
    snapshot=metric_snapshot(confirmed=False)
    assert snapshot.reported_count==1 and snapshot.confirmed_count==0 and snapshot.disposition=="UNKNOWN"
    with pytest.raises(ValidationError):
        RecurringMetricSnapshot.model_validate({**snapshot.model_dump(),"disposition":"MET"})
    positive=metric_snapshot()
    cautious=RecurringMetricSnapshot.model_validate({**positive.model_dump(),
        "direct_report_ids":(uuid4(),),"disposition":"UNKNOWN"})
    assert cautious.confirmed_count==1 and cautious.disposition=="UNKNOWN"
