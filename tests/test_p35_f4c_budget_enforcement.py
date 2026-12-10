"""Registered transport admission under configured budget policy."""
from concurrent.futures import ThreadPoolExecutor
from threading import Event
import json

import pytest
psycopg = pytest.importorskip("psycopg")

from persona_agent.budget_contracts import BudgetSpec, ProfileBudget
from persona_agent.conversation import ingest_text, respond_to_text
from persona_agent.conversation_contracts import ModelUnavailable
from persona_agent.execution_budgets import replace_budgets
from persona_agent.model_probe import probe_model
from persona_agent.runtime_model_routing import RegistryRuntime
from test_phase1_conversation import actor, call, seed, command as turn_command
from test_phase1_model_gateway import FakeHTTPResponse
from test_p35_f3a_model_registry import operator
from test_p35_f3b_runtime_routing import install_models, dispatch_rows
from test_p35_f4b_budget_reservations import budget_operator, command, rule


def configure(dsn, uid, iid, *rules, profiles=(), revision=0):
    cmd = command(iid, *rules, revision=revision)
    cmd = cmd.model_copy(update={"spec": BudgetSpec(rules=rules, profiles=profiles)})
    return call(dsn, replace_budgets, budget_operator(uid), cmd)


def reply():
    return FakeHTTPResponse(json.dumps({"message":{"content":"OK"},
        "prompt_eval_count":10,"eval_count":5,"done_reason":"stop"}).encode())


def turn(dsn, uid, iid):
    return call(dsn, ingest_text, actor(uid), turn_command(iid,text="Explain oak trees."))


def respond(dsn, uid, t):
    return call(dsn, respond_to_text, actor(uid), t.turn_id, RegistryRuntime())


def probe(dsn, uid, iid, profile):
    return call(dsn, probe_model, operator(uid), iid, profile_id=profile.profile_id)


def test_p0_quota_headroom_and_no_transport_on_denial(dsn, monkeypatch):
    uid,iid = seed(dsn)
    _, profiles = install_models(dsn,uid,iid,{"CONVERSATION":("local-chat",)})
    profile = profiles["local-chat"]
    configure(dsn,uid,iid,rule(metric="REQUESTS",hard_limit=2,soft_limit=1,p0_reserved=1))
    sent=[]
    def transport(*args,**kwargs):
        sent.append(1)
        return reply()
    monkeypatch.setattr("persona_agent.registered_model_gateway.restricted_open",transport)
    assert probe(dsn,uid,iid,profile).outcome=="SUCCESS"
    assert probe(dsn,uid,iid,profile).outcome=="UNAVAILABLE"
    respond(dsn,uid,turn(dsn,uid,iid))
    with pytest.raises(ModelUnavailable,match="budget"):
        respond(dsn,uid,turn(dsn,uid,iid))
    assert len(sent)==2
    rows=dispatch_rows(dsn,uid,iid)
    assert [r["priority_class"] for r in rows]==["P1","P1","P0","P0"]
    assert [r["status"] for r in rows]==["SUCCEEDED","REJECTED","SUCCEEDED","REJECTED"]
    assert rows[1]["reason"]==rows[3]["reason"]=="BUDGET"
    assert rows[2]["budget_findings"][0]["projected"]==2
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT count(*) FROM model_budget_reservations WHERE user_id=%s",(uid,)).fetchone()==(2,)


def test_contending_probe_cannot_consume_reserved_profile_slot(dsn,monkeypatch):
    uid,iid=seed(dsn)
    _,profiles=install_models(dsn,uid,iid,{"CONVERSATION":("local-chat",)},concurrent=2)
    profile=profiles["local-chat"]
    configure(dsn,uid,iid,profiles=(ProfileBudget(profile_id=profile.profile_id,p0_reserved_slots=1),))
    entered=Event()
    release=Event()
    def transport(req,timeout):
        payload=json.loads(req.data)
        if "Synthetic connection check" in payload["messages"][-1]["content"]:
            entered.set()
            assert release.wait(20)
        return reply()
    monkeypatch.setattr("persona_agent.registered_model_gateway.restricted_open",transport)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future=pool.submit(probe,dsn,uid,iid,profile)
        try:
            assert entered.wait(10)
            assert probe(dsn,uid,iid,profile).outcome=="UNAVAILABLE"
            respond(dsn,uid,turn(dsn,uid,iid))
        finally:
            release.set()
        assert future.result(timeout=30).outcome=="SUCCESS"
    rows=dispatch_rows(dsn,uid,iid)
    assert [r["status"] for r in rows]==["SUCCEEDED","REJECTED","SUCCEEDED"]
    assert rows[1]["reason"]=="CAPACITY"


def test_token_cap_requires_attested_bound_and_reconciles(dsn,monkeypatch):
    uid,iid=seed(dsn)
    _,profiles=install_models(dsn,uid,iid,{"CONVERSATION":("local-chat",)})
    profile=profiles["local-chat"]
    configure(dsn,uid,iid,rule(hard_limit=9000))
    sent=[]
    def transport(*args,**kwargs):
        sent.append(1)
        return reply()
    monkeypatch.setattr("persona_agent.registered_model_gateway.restricted_open",transport)
    t=turn(dsn,uid,iid)
    with pytest.raises(ModelUnavailable,match="budget"):
        respond(dsn,uid,t)
    assert not sent
    configure(dsn,uid,iid,rule(hard_limit=9000),
              profiles=(ProfileBudget(profile_id=profile.profile_id,input_token_bound=100),),revision=1)
    respond(dsn,uid,t)
    respond(dsn,uid,turn(dsn,uid,iid))
    assert len(sent)==2
    rows=dispatch_rows(dsn,uid,iid)
    assert rows[0]["status"]=="REJECTED"
    assert all(r["input_bound_kind"]=="CONFIGURED" and r["input_tokens_reported"]==10 for r in rows[1:])
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT input_tokens_reserved,output_tokens_reserved FROM model_budget_reservations WHERE user_id=%s",(uid,)).fetchall()==[(100,8192),(100,8192)]
