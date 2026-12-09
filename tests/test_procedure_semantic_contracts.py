"""No-driver method schema/feasibility regressions, not model accuracy tests."""
import json
from uuid import uuid4

import pytest

from persona_agent.goal_plan_semantics import (SemanticPlanContext,SemanticPlanItem,
    SemanticMethodStep,checked_finding,owner_recommendation)


def context():
    gid=uuid4()
    method=SemanticMethodStep(variant_id=uuid4(),variant_revision=2,template_id=uuid4(),
        template_version=1,goal_version=3,strategy_id=uuid4(),selection_id=uuid4(),
        contribution_state="UNREVIEWED",intended_contribution="Prepare balanced meals",
        strategy_approach="Cook at home",title="Meal preparation",purpose="Prepare meals",
        applicability="Available ingredients",limitations="No shopping",
        preconditions=("Working stove",),success_tests=("Balanced meal ready",),
        method_sha256="a"*64,step_id="cook",position=1)
    item=SemanticPlanItem(kind="PROCEDURE_STEP",entity_id=uuid4(),parent_goal_id=gid,
        description="Cook vegetables",criterion="Cooked vegetables ready",
        parent_outcome="Balanced meals",parent_criterion="Meal targets met",
        executor="USER",status="DEFINED",method=method)
    return SemanticPlanContext(goal_id=gid,desired_outcome="Balanced meals",
        success_criterion="Meal targets met",next_review="METHOD_REVIEW",
        assessment_scope="METHOD",additional_branch_candidate=False,
        coverage_supported=True,items=(item,),reports=())


def answer(ctx):
    item,=ctx.items
    return dict(recommendation="SUFFICIENT_FOR_NOW",goal_quote=ctx.desired_outcome,
        reason="The method contributes if the declared equipment is available.",
        findings=[dict(kind=item.kind,entity_id=str(item.entity_id),verdict="SUPPORTS",
            evidence_quote=item.description,parent_quote=item.parent_outcome,measurable=True,
            feasible=True,feasibility_quote="Working stove",
            feasibility_reason="Check that the required stove is available.")],
        changes_parent_objective=False,requires_new_permissions=False,creates_new_user_commitment=False)


@pytest.mark.parametrize("mutation",["missing","nonboolean","invented_quote","blank_reason","wrong_kind"])
def test_method_findings_require_typed_and_exact_feasibility_evidence(mutation):
    ctx=context()
    data=answer(ctx)
    item=data["findings"][0]
    if mutation=="missing":
        del item["feasible"]
    elif mutation=="nonboolean":
        item["feasible"]="true"
    elif mutation=="invented_quote":
        item["feasibility_quote"]="User confirmed a working oven"
    elif mutation=="blank_reason":
        item["feasibility_reason"]=" "*10
    else:
        item["kind"]="TASK"
    with pytest.raises(ValueError):
        checked_finding(json.dumps(data),ctx)


@pytest.mark.parametrize("mode,expected",[("current","SUFFICIENT_FOR_NOW"),
    ("blocked","NEEDS_CLARIFICATION"),("infeasible","NEEDS_CLARIFICATION"),
    ("drift","NEEDS_CLARIFICATION"),("permission","NEEDS_CLARIFICATION")])
def test_model_cannot_override_method_owner_blockers_or_scope(mode,expected):
    ctx=context()
    data=answer(ctx)
    if mode=="blocked":
        ctx=ctx.model_copy(update={"items":(ctx.items[0].model_copy(update={
            "blockers":("STEP_REQUIRES_REVIEW",)}),)})
    elif mode=="infeasible":
        data["findings"][0]["feasible"]=False
    elif mode=="drift":
        data["findings"][0]["verdict"]="DIVERGES"
    elif mode=="permission":
        data["requires_new_permissions"]=True
    finding=checked_finding(json.dumps(data),ctx)
    assert owner_recommendation(ctx,finding)==expected

@pytest.mark.parametrize("binding",["TASK_SHARED","TASK_PRIVATE"])
def test_task_bound_method_schema_preserves_absent_strategy_and_review_links(binding):
    ctx=context()
    source=ctx.items[0].method.model_dump()
    source.update(binding=binding,task_id=uuid4(),run_id=uuid4(),run_version=1,
                  strategy_id=None,selection_id=None,intended_contribution=None,
                  strategy_approach=None,contribution_state="NOT_REQUIRED")
    if binding=="TASK_SHARED":
        source.update(variant_id=None,variant_revision=None)
    method=SemanticMethodStep.model_validate(source)
    ctx=ctx.model_copy(update={"items":(ctx.items[0].model_copy(update={"method":method}),)})
    finding=checked_finding(json.dumps(answer(ctx)),ctx)
    assert owner_recommendation(ctx,finding)=="SUFFICIENT_FOR_NOW"
    for change in ({"strategy_id":uuid4()},{"task_id":None},
                   {"contribution_review_id":uuid4()},{"run_version":None}):
        with pytest.raises(ValueError):
            SemanticMethodStep.model_validate({**source,**change})

def test_revised_task_private_method_can_have_exact_review_without_selected_strategy():
    ctx=context()
    source=ctx.items[0].method.model_dump()
    source.update(binding="TASK_PRIVATE",task_id=uuid4(),run_id=uuid4(),run_version=1,
                  strategy_id=None,selection_id=None,intended_contribution=None,
                  strategy_approach=None,contribution_state="CURRENT",contribution_review_id=uuid4())
    method=SemanticMethodStep.model_validate(source)
    assert method.selection_id is None and method.contribution_review_id
    for changes in ({"contribution_review_id":None},{"variant_revision":1},{"selection_id":uuid4()}):
        with pytest.raises(ValueError):
            SemanticMethodStep.model_validate(source|changes)


def test_historical_task_method_requires_review_and_completion_identity():
    source=context().items[0].method.model_dump()
    source.update(binding="TASK_PRIVATE",task_id=uuid4(),run_id=uuid4(),run_version=3,
                  variant_revision=2,strategy_id=None,selection_id=None,
                  intended_contribution=None,strategy_approach=None,
                  contribution_state="HISTORICAL_CURRENT",contribution_review_id=uuid4(),
                  contribution_completion_id=uuid4())
    method=SemanticMethodStep.model_validate(source)
    assert method.contribution_state=="HISTORICAL_CURRENT"
    assert method.contribution_completion_id==source["contribution_completion_id"]
    for change in ({"contribution_completion_id":None},{"contribution_review_id":None},
                   {"variant_revision":1},{"contribution_state":"CURRENT"},
                   {"binding":"GOAL_PRIVATE"},{"run_id":None}):
        with pytest.raises(ValueError):
            SemanticMethodStep.model_validate(source|change)
