"""F12.3 pure contracts: exact scope and optional review pin."""
from uuid import uuid4

import pytest
from pydantic import ValidationError

from persona_agent.goal_contracts import RecordMethodObstacleCommand,goal_action_approval_phrase
from persona_agent.procedure_contracts import (
    ReviewProcedureContributionCommand,procedure_approval_phrase,
)


def common():
    return dict(instance_id=uuid4(),expected_generation=1,idempotency_key="f123",
        conversation_id=uuid4(),evidence_turn_id=uuid4(),evidence_quote="I reviewed the obstacle")


def test_scope_approval_binds_whole_revised_method_and_exact_revision():
    cmd=RecordMethodObstacleCommand(**common(),goal_id=uuid4(),expected_goal_version=4,
        evidence_id=uuid4(),variant_id=uuid4(),expected_variant_revision=2)
    assert cmd.evidence_kind=="OBSTACLE"
    assert goal_action_approval_phrase(cmd)!=goal_action_approval_phrase(
        cmd.model_copy(update={"variant_id":uuid4()}))
    assert goal_action_approval_phrase(cmd)!=goal_action_approval_phrase(
        cmd.model_copy(update={"expected_variant_revision":3}))
    assert goal_action_approval_phrase(cmd)==goal_action_approval_phrase(
        cmd.model_copy(update={"approval_turn_id":uuid4(),"idempotency_key":"retry"}))


@pytest.mark.parametrize("changes",[{"evidence_kind":"PROGRESS"},{"expected_variant_revision":1},
                                    {"task_id":uuid4()}])
def test_scope_is_not_generic_progress_or_an_unreviewable_initial_method(changes):
    fields=dict(**common(),goal_id=uuid4(),expected_goal_version=4,evidence_id=uuid4(),
        variant_id=uuid4(),expected_variant_revision=2)
    with pytest.raises(ValidationError):
        RecordMethodObstacleCommand(**(fields|changes))


def test_review_pin_is_optional_for_legacy_serialization_but_binds_approval():
    cmd=ReviewProcedureContributionCommand(**common(),goal_id=uuid4(),expected_goal_version=4,
        variant_id=uuid4(),expected_revision=2,selection_id=uuid4(),
        goal_quote="Balanced meals",method_quote="Prepare lunch",
        reason="I explicitly reassessed the current method.")
    assert "obstacle_context_sha256" not in cmd.model_dump(mode="json")
    exact=cmd.model_copy(update={"obstacle_context_sha256":"a"*64})
    assert exact.model_dump(mode="json")["obstacle_context_sha256"]=="a"*64
    assert procedure_approval_phrase(exact)!=procedure_approval_phrase(cmd)
    assert procedure_approval_phrase(exact)!=procedure_approval_phrase(
        exact.model_copy(update={"obstacle_context_sha256":"b"*64}))
    with pytest.raises(ValidationError):
        ReviewProcedureContributionCommand(**(cmd.model_dump()|{"obstacle_context_sha256":"bad"}))
