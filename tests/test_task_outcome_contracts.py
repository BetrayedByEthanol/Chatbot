"""P3-F1.2a pure contracts; intentionally runnable without Psycopg."""
from uuid import uuid4

import pytest
from pydantic import ValidationError

from persona_agent.task_outcome_contracts import (
    AgentTaskOutcomeAssessment, TextStatisticsCriterion,
)


def test_text_statistics_criterion_is_explicit_and_bounded():
    criterion = TextStatisticsCriterion(input_text="one two one", max_words=5)
    assert criterion.render() == (
        "Return exact text.statistics.v1 output with max_words=5 "
        "for the following input:\none two one"
    )
    assert criterion.model_copy(update={"max_words": 6}).render() != criterion.render()
    assert len(TextStatisticsCriterion(input_text="a" * 600, max_words=20).render()) <= 800
    for invalid in ("", " ", " padded ", "a" * 601, "a\x00b"):
        with pytest.raises(ValidationError):
            TextStatisticsCriterion(input_text=invalid, max_words=5)
    for invalid in (0, 21, "5", True):
        with pytest.raises(ValidationError):
            TextStatisticsCriterion(input_text="text", max_words=invalid)


def test_unknown_cannot_be_a_completion_or_a_dispatch_grant():
    ids = dict(task_id=uuid4(), operation_id=uuid4())
    unknown = AgentTaskOutcomeAssessment(
        **ids, disposition="UNKNOWN", reason="OPERATION_NOT_COMPLETED",
    )
    assert unknown.proof is None
    assert not unknown.task_completion_changed and not unknown.dispatch_authorized
    with pytest.raises(ValidationError):
        AgentTaskOutcomeAssessment(**ids, disposition="MATCHED", reason="CRITERION_MATCHED")
    with pytest.raises(ValidationError):
        AgentTaskOutcomeAssessment(
            **ids, disposition="UNKNOWN", reason="OPERATION_NOT_COMPLETED",
            task_completion_changed=True,
        )
