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
