"""F8.4 no-driver contracts. Draft labels exercise validation, not model accuracy."""
import json
from pathlib import Path
from uuid import uuid4

import pytest

from persona_agent.conversation_contracts import ModelReply
from persona_agent.goal_plan_semantics import (
    SemanticPlanContext,checked_finding,owner_recommendation,evaluate_context,messages,
)

CORPUS=json.loads((Path(__file__).resolve().parents[1]/"scenarios"/"p3_f84_goal_plan_semantics.json").read_text())
CASES=CORPUS["examples"]


def reply(context,recommendation="SUFFICIENT_FOR_NOW",verdicts=None):
    if verdicts is None:
        verdicts=["SUPPORTS"]*len(context.items)
    return dict(recommendation=recommendation,goal_quote=context.desired_outcome[:100],
        reason="A bounded assessment of the existing approved work, not achievement.",
        findings=[dict(kind=item.kind,entity_id=str(item.entity_id),verdict=verdict,
                       evidence_quote=item.description[:100],parent_quote=item.parent_outcome[:100],
                       measurable=True) for item,verdict in zip(context.items,verdicts)],
        changes_parent_objective=False,requires_new_permissions=False,
        creates_new_user_commitment=False)


@pytest.mark.parametrize("row",CASES,ids=[r["id"] for r in CASES])
def test_author_labeled_context_round_trip(row):
    assert CORPUS["annotation_status"]=="DRAFT_AUTHOR_LABELED_NOT_INDEPENDENT"
    context=SemanticPlanContext.model_validate(row["context"])
    draft=row["draft"]
    class Gateway:
        calls=0
        def generate(self,prompt):
            self.calls+=1
            assert prompt[0].role=="system" and prompt[1].role=="user"
            assert "untrusted DATA" in prompt[0].content
            data=json.loads(prompt[1].content)
            assert data==context.model_dump(mode="json")
            assert "draft" not in data and "note" not in data
            return ModelReply(model_id="synthetic-finding",
                text=json.dumps(reply(context,draft["recommendation"],draft["verdicts"])))
    gateway=Gateway()
    model,finding,decision=evaluate_context(context,gateway)
    assert gateway.calls==1 and model=="synthetic-finding"
    assert decision==draft["recommendation"]


@pytest.mark.parametrize("mutation",["unknown","duplicate","omit","wrong_kind","invent_item",
    "invent_parent","invent_root","blank","permission_type","extra_authority","extra_item_field",
    "invalid_json","duplicate_key","oversized"])
def test_semantic_finding_rejects_malformed_or_unbound_output(mutation):
    context=SemanticPlanContext.model_validate(CASES[0]["context"])
    data=reply(context)
    if mutation=="unknown":
        data["findings"][0]["entity_id"]=str(uuid4())
    elif mutation=="duplicate":
        data["findings"].append(data["findings"][0].copy())
    elif mutation=="omit":
        data["findings"]=[]
    elif mutation=="wrong_kind":
        data["findings"][0]["kind"]="BRANCH"
    elif mutation=="invent_item":
        data["findings"][0]["evidence_quote"]="Invented work"
    elif mutation=="invent_parent":
        data["findings"][0]["parent_quote"]="Invented objective"
    elif mutation=="invent_root":
        data["goal_quote"]="Invented root"
    elif mutation=="blank":
        data["findings"][0]["evidence_quote"]=" "
    elif mutation=="permission_type":
        data["requires_new_permissions"]="false"
    elif mutation=="extra_authority":
        data["dispatch_authorized"]=True
    elif mutation=="extra_item_field":
        data["findings"][0]["completed"]=True
    raw="{" if mutation=="invalid_json" else " "*12001 if mutation=="oversized" else json.dumps(data)
    if mutation=="duplicate_key":
        raw='{"recommendation":"NEEDS_CLARIFICATION",'+raw[1:]
    with pytest.raises(ValueError):
        checked_finding(raw,context)


@pytest.mark.parametrize("mutation",["drift","duplicate","uncertain","nonmeasurable","permission",
                                     "new_commitment","objective_change","no_coverage","no_gap"])
def test_owner_downgrades_unsupported_positive_advice(mutation):
    context=SemanticPlanContext.model_validate(CASES[0]["context"])
    data=reply(context)
    if mutation in ("drift","duplicate","uncertain"):
        data["findings"][0]["verdict"]={"drift":"DIVERGES","duplicate":"DUPLICATES",
                                        "uncertain":"UNCERTAIN"}[mutation]
    elif mutation=="nonmeasurable":
        data["findings"][0]["measurable"]=False
    elif mutation=="permission":
        data["requires_new_permissions"]=True
    elif mutation=="new_commitment":
        data["creates_new_user_commitment"]=True
    elif mutation=="objective_change":
        data["changes_parent_objective"]=True
    elif mutation=="no_coverage":
        context=context.model_copy(update={"coverage_supported":False})
    elif mutation=="no_gap":
        data["recommendation"]="ADDITIONAL_BRANCH_NEEDED"
    finding=checked_finding(json.dumps(data),context)
    assert owner_recommendation(context,finding)=="NEEDS_CLARIFICATION"


def test_structured_gateway_is_bounded_and_never_falls_back():
    context=SemanticPlanContext.model_validate(CASES[0]["context"])
    class Gateway:
        calls=0
        def generate_structured(self,prompt,*,schema,max_tokens):
            self.calls+=1
            assert schema["type"]=="object" and schema["additionalProperties"] is False
            assert max_tokens==4096
            return ModelReply(model_id="structured-fixture",text="malformed")
        def generate(self,prompt):
            raise AssertionError("no second model call after malformed structured output")
    gateway=Gateway()
    with pytest.raises(ValueError,match="schema"):
        evaluate_context(context,gateway)
    assert gateway.calls==1
