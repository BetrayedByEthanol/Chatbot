"""Budget + context + provider reporting + inspection through actual owners."""
import json
import pytest
psycopg=pytest.importorskip("psycopg")

from persona_agent.budget_contracts import ProfileBudget
from persona_agent.execution_budgets import inspect_budgets
from persona_agent.inspection_views import inspect_context,trace_turn
from persona_agent.runtime import PermissionDenied
from persona_agent.conversation_contracts import ModelUnavailable
from test_phase1_conversation import call,seed
from test_p35_f2a_developer_cli import credential,cli
from test_p35_f3b_runtime_routing import install_models,dispatch_rows
from test_p35_f4c_budget_enforcement import configure,reply,turn,respond,probe,rule


def test_context_and_budget_diagnostics_with_replay_and_denial(dsn,monkeypatch):
    uid,iid,other=seed(dsn,two=True)
    _,profiles=install_models(dsn,uid,iid,{"CONVERSATION":("local-chat",)})
    profile=profiles["local-chat"]
    configure(dsn,uid,iid,
        rule(metric="REQUESTS",hard_limit=2,soft_limit=1,p0_reserved=1),
        rule(scope="INSTANCE",target_id=iid,metric="REQUESTS",hard_limit=2,soft_limit=1),
        rule(scope="INSTANCE",target_id=other,metric="REQUESTS",hard_limit=20),
        profiles=(ProfileBudget(profile_id=profile.profile_id,input_token_bound=1000),))
    token=credential(dsn,uid,iid)
    empty=call(dsn,inspect_budgets,token.token,iid)
    for entry in empty["rules"]:
        totals=entry["instance_totals"]
        assert type(totals["tokens"]) is int and totals["tokens"]==0
        assert type(totals["non_p0_tokens"]) is int and totals["non_p0_tokens"]==0
        assert totals["input_tokens_reported"] is None
        assert totals["output_tokens_reported"] is None
    code,out,err=cli(dsn,iid,token,"inspect","budgets","--format","json")
    assert code==0 and not err
    assert json.loads(out)["rules"][0]["instance_totals"]["input_tokens_reported"] is None
    payloads=[]
    def transport(req,timeout):
        payloads.append(json.loads(req.data))
        return reply()
    monkeypatch.setattr("persona_agent.registered_model_gateway.restricted_open",transport)
    assert probe(dsn,uid,other,profile).outcome=="SUCCESS"
    t=turn(dsn,uid,iid)
    first=respond(dsn,uid,t)
    assert respond(dsn,uid,t).response_id==first.response_id
    refused=turn(dsn,uid,iid)
    with pytest.raises(ModelUnavailable,match="budget"):
        respond(dsn,uid,refused)
    assert len(payloads)==2
    admitted,denied=dispatch_rows(dsn,uid,iid)
    assert admitted["context_allocation"]["message_chars"]==sum(
        len(m["content"]) for m in payloads[-1]["messages"])
    assert admitted["context_allocation"]["basis"]=="OWNER_COMPONENTS"
    assert sum(admitted["context_allocation"]["categories"].values())==admitted["context_chars"]
    assert denied["reason"]=="BUDGET" and denied["context_allocation"] is not None
    context=call(dsn,inspect_context,token.token,iid,t.turn_id)
    assert context["token_allocation"] is None
    assert context["context_allocation"]["records"][0]["allocation"]==admitted["context_allocation"]
    trace=call(dsn,trace_turn,token.token,iid,t.turn_id)
    assert trace["token_usage"]["input_tokens_reported"]==10
    view=call(dsn,inspect_budgets,token.token,iid)
    shared,local=view["rules"]
    assert shared["instance_totals"]["requests"]==1 and shared["hard_remaining"] is None
    assert local["hard_remaining"]==1
    assert shared["instance_totals"]["input_tokens_reported"]==10
    for entry in view["rules"]:
        assert all(value is None or type(value) is int
                   for value in entry["instance_totals"].values())
    assert shared["instance_totals"]["tokens"]==15
    assert shared["instance_totals"]["active_input_reserved"] is None
    assert view["monetary_cost"] is None
    assert str(other) not in repr(view)
    success=next(d for d in view["dispatches"]["records"] if d["status"]=="SUCCEEDED")
    assert success["input_tokens_reserved"]==1000
    assert success["budget_findings"][0]["projected"] is None
    assert success["budget_findings"][0]["shared_scope"] is True
    assert "Explain oak trees." not in repr(view)
    code,out,err=cli(dsn,iid,token,"inspect","budgets","--format","json")
    assert code==0 and not err and json.loads(out)["budget_revision"]==1
    assert json.loads(out)["rules"][0]["instance_totals"]["tokens"]==15
    code,out,err=cli(dsn,iid,token,"inspect","budgets","--format","text")
    assert code==0 and not err and "tokens: 15" in out
    with pytest.raises(PermissionDenied):
        call(dsn,inspect_budgets,token.token,other)
