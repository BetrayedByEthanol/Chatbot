"""Workflow remediation is exact, typed, evidence-only and non-destructive."""
from types import SimpleNamespace
from uuid import uuid4

import pytest
from pydantic import ValidationError

from persona_agent.memory_cross_owner_contracts import DependencyDecision,WORKFLOW_EXCLUSION_SURFACES
from persona_agent.memory_owner_remediation_contracts import OwnerRemediationRequest


WORKFLOW_CASES=[
    ("GOAL","goal_evidence","GOAL_EVIDENCE_EXCLUDED"),
    ("GOAL","goal_assessment","GOAL_ASSESSMENT_EXCLUDED"),
    ("TASK","task_outcome","TASK_OUTCOME_EXCLUDED"),
    ("TASK","task_confirmation","TASK_CONFIRMATION_EXCLUDED"),
    ("PROCEDURE","run_step_event","STEP_EVENT_EXCLUDED"),
    ("PROCEDURE","procedure_evaluation","PROCEDURE_EVALUATION_EXCLUDED"),
    ("PROCEDURE","procedure_proposal","PROCEDURE_PROPOSAL_EXCLUDED"),
    ("GOAL","research_authorization","RESEARCH_AUTHORIZATION_EXCLUDED"),
    ("GOAL","synthesis_authorization","SYNTHESIS_AUTHORIZATION_EXCLUDED"),
    ("TASK","task_agent_completion","AGENT_COMPLETION_EXCLUDED"),
    ("TASK","task_research_completion","RESEARCH_COMPLETION_EXCLUDED"),
    ("PROCEDURE","agent_authorization","AGENT_AUTHORIZATION_EXCLUDED"),
    ("PROCEDURE","adaptation_decision","ADAPTATION_DECISION_EXCLUDED"),
    ("GOAL","strategy_effectiveness","STRATEGY_EFFECTIVENESS_EXCLUDED"),
    ("GOAL","goal_learning","GOAL_LEARNING_EXCLUDED"),
    ("GOAL","goal_contribution","GOAL_CONTRIBUTION_EXCLUDED"),
    ("GOAL","goal_plan","GOAL_PLAN_EXCLUDED"),
    ("GOAL","research_suitability","RESEARCH_SUITABILITY_EXCLUDED"),
    ("PROCEDURE","procedure_contribution","PROCEDURE_CONTRIBUTION_EXCLUDED"),
    ("PROCEDURE","runtime_branch","RUNTIME_BRANCH_EXCLUDED"),
    ("PROCEDURE","template_publication","TEMPLATE_PUBLICATION_EXCLUDED"),
]


@pytest.mark.parametrize("owner,surface,outcome",WORKFLOW_CASES)
def test_exact_workflow_exclusion_command_and_review(owner,surface,outcome):
    data=dict(request_id=uuid4(),review_id=uuid4(),owner=owner,object_id=uuid4(),expected_version=0)
    request=OwnerRemediationRequest(**data)
    assert OwnerRemediationRequest.model_validate_json(request.model_dump_json())==request
    assert surface in WORKFLOW_EXCLUSION_SURFACES[owner]
    decision=DependencyDecision(identity={"surface":surface,"object_id":request.object_id},
        disposition="EXCLUDE_FROM_RECALL_REQUIRED",evidence_ref=uuid4())
    assert DependencyDecision.model_validate_json(decision.model_dump_json())==decision
    for extra in ({"expected_version":1},{"expected_version":False},{"owner":"EXTERNAL"},
                  {"surface":surface},{"outcome":outcome},{"status":"CANCELLED"},
                  {"execution_authorized":True},{"action":"DELETE"}):
        with pytest.raises(ValidationError):
            OwnerRemediationRequest(**{**data,**extra})

@pytest.mark.parametrize("owner,surface,outcome",WORKFLOW_CASES)
def test_workflow_exclusion_runtime_mapping_and_review_selection(owner,surface,outcome):
    # The contract-only CI environment intentionally omits the DB driver.
    # Skip only runtime checks there; schema validation above still runs.
    pytest.importorskip("psycopg")
    from persona_agent.conversation_retention import (
        EXCLUSION_TARGETS,EXCLUSION_OUTCOMES,exclusion_surface,
    )
    from persona_agent.runtime import PermissionDenied

    request=OwnerRemediationRequest(request_id=uuid4(),review_id=uuid4(),
        owner=owner,object_id=uuid4(),expected_version=0)
    assert surface in EXCLUSION_TARGETS
    assert EXCLUSION_OUTCOMES[surface]==outcome
    decision=DependencyDecision(identity={"surface":surface,"object_id":request.object_id},
        disposition="EXCLUDE_FROM_RECALL_REQUIRED",evidence_ref=uuid4())
    review=SimpleNamespace(owner=owner,decisions=(decision,))
    assert exclusion_surface(request,review)==surface
    other=next(s for s in WORKFLOW_EXCLUSION_SURFACES[owner] if s!=surface)
    ambiguous=DependencyDecision(identity={"surface":other,"object_id":request.object_id},
        disposition="EXCLUDE_FROM_RECALL_REQUIRED",evidence_ref=uuid4())
    for bad in (SimpleNamespace(owner="CONVERSATION",decisions=(decision,)),
                SimpleNamespace(owner=owner,decisions=(decision,ambiguous)),
                SimpleNamespace(owner=owner,decisions=(decision.model_copy(update={"disposition":"PRESERVE_WITH_REVIEW"}),))):
        with pytest.raises(PermissionDenied):
            exclusion_surface(request,bad)


@pytest.mark.parametrize("surface,extra",[
    ("goal",{}),("strategy",{}),("strategy_selection",{}),("goal_status_revision",{}),
    ("task",{}),("task_priority",{}),("task_dependency",{"related_id":uuid4()}),
    ("variant",{}),("variant_revision",{"revision":1}),("template_version",{"revision":1}),
    ("run",{}),
])
def test_whole_workflow_objects_are_not_exclusion_targets(surface,extra):
    with pytest.raises(ValidationError,match="only exact workflow evidence"):
        DependencyDecision(identity={"surface":surface,"object_id":uuid4(),**extra},
            disposition="EXCLUDE_FROM_RECALL_REQUIRED",evidence_ref=uuid4())
