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


@pytest.mark.parametrize("decision",["ACCEPT","RETIRE"])
def test_task_method_approval_binds_run_task_and_no_strategy(decision):
    from persona_agent.procedure_contracts import ReviewTaskMethodContributionCommand
    fields=dict(**common(),goal_id=uuid4(),expected_goal_version=4,run_id=uuid4(),
        expected_run_version=1,task_id=uuid4(),expected_task_version=1,
        variant_id=uuid4(),expected_variant_revision=2,method_sha256="b"*64,
        goal_quote="Balanced meals",task_quote="Inspect local input",method_quote="Analyze input",
        reason="I explicitly reviewed the exact Task method.",decision=decision,
        expected_previous_review_id=uuid4() if decision=="RETIRE" else None,
        obstacle_context_sha256="a"*64 if decision=="ACCEPT" else None)
    cmd=ReviewTaskMethodContributionCommand(**fields)
    for key in ("run_id","task_id","goal_id","variant_id"):
        assert procedure_approval_phrase(cmd)!=procedure_approval_phrase(cmd.model_copy(update={key:uuid4()}))
    with pytest.raises(ValidationError):
        ReviewTaskMethodContributionCommand(**(fields|{"selection_id":uuid4()}))
    with pytest.raises(ValidationError):
        ReviewTaskMethodContributionCommand(**(fields|{"expected_variant_revision":1}))
    with pytest.raises(ValidationError):
        ReviewTaskMethodContributionCommand(**(fields|{"obstacle_context_sha256":
            None if decision=="ACCEPT" else "a"*64}))
    if decision=="RETIRE":
        with pytest.raises(ValidationError):
            ReviewTaskMethodContributionCommand(**(fields|{"expected_previous_review_id":None}))


def test_linked_review_retirement_preserves_legacy_positive_approval_shape():
    cmd=ReviewProcedureContributionCommand(**common(),goal_id=uuid4(),expected_goal_version=4,
        variant_id=uuid4(),expected_revision=2,selection_id=uuid4(),expected_previous_review_id=uuid4(),
        goal_quote="Balanced meals",method_quote="Prepare lunch",
        reason="I explicitly reviewed this method.")
    assert "decision" not in cmd.model_dump(mode="json")
    retired=ReviewProcedureContributionCommand(**(cmd.model_dump()|{"decision":"RETIRE"}))
    assert retired.model_dump(mode="json")["decision"]=="RETIRE"
    assert procedure_approval_phrase(retired)!=procedure_approval_phrase(cmd)
    with pytest.raises(ValidationError):
        ReviewProcedureContributionCommand(**(retired.model_dump()|{"expected_previous_review_id":None}))
