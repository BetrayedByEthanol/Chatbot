"""ADM-C8/C9: actual budget owner and dispatch ledger through the HTTP adapter."""
from uuid import uuid4

import pytest
psycopg = pytest.importorskip("psycopg")

from persona_agent.admin_http import PREFIX
from persona_agent.conversation_contracts import ModelUnavailable
from persona_agent.model_registry import read_registry, replace_registry
from test_admin_models import configured, login, CONFIG, OPERATOR
from test_p35_f3a_model_registry import operator, replace_command
from test_phase1_conversation import seed, call
from test_p35_f3b_runtime_routing import install_models, dispatch_rows
from test_p35_f4c_budget_enforcement import probe, reply, turn, respond, configure, rule
from test_mvp07a_application import provision
from test_phase1_model_gateway import FakeHTTPResponse
from test_p35_f2a_developer_cli import credential

PATH = PREFIX + "/budgets"


def revision(client):
    response=client.get(PATH)
    assert response.status_code==200,response.text
    value=response.json()
    return {"expected_revision":value["revision"],"expected_registry_revision":value["registry_revision"]}


def preview(client,edit,*,expected=None):
    response=client.post(PATH+"/preview",json={**(revision(client) if expected is None else expected),"edit":edit})
    assert response.status_code==200,response.text
    return response.json()


def commit(client,p):
    response=client.post(PATH+"/apply",json={**p,"confirmed":True})
    assert response.status_code==200,response.text
    return response.json()


def windows(client,offset=0):
    response=client.post(PATH+"/windows",json={**revision(client),"offset":offset})
    assert response.status_code==200,response.text
    return response.json()


def usage(client):
    response=client.get(PATH+"/usage")
    assert response.status_code==200,response.text
    return response.json()


def request_rule(**kwargs):
    return {"scope":"GLOBAL","metric":"REQUESTS","window_seconds":2678400,
            "hard_limit":2,"soft_limit":1,"p0_reserved":1,**kwargs}


def test_budget_approval_authorities_target_validation_and_two_revision_fences(dsn,configured):
    uid,iid,backend,admin,client=configured
    _,profiles=install_models(dsn,uid,iid,{"CONVERSATION":("local-chat",)},concurrent=2)
    profile=profiles["local-chat"]
    assert client.get(PATH).status_code==401
    assert login(client,"operator",OPERATOR).status_code==200
    assert client.get(PATH).status_code==403
    assert client.get(PATH+"/usage").status_code==403
    assert login(client,"inspection",credential(dsn,uid,iid).token).status_code==200
    assert client.get(PATH).status_code==403
    assert client.get(PATH+"/usage").status_code==403
    assert login(client,"application",provision(dsn,uid,iid).token).status_code==200
    assert client.get(PATH+"/usage").status_code==403
    assert login(client,"configuration",CONFIG).status_code==200
    assert revision(client)=={"expected_revision":"0","expected_registry_revision":"1"}
    edit={"action":"UPSERT_RULE","rule":request_rule()}
    p=preview(client,edit)
    stale=preview(client,{"action":"UPSERT_RULE","rule":request_rule(hard_limit=3)})
    assert client.post(PATH+"/apply",json={**p,"confirmed":False}).status_code==403
    assert client.post(PATH+"/apply",json={**p,"confirmed":1}).status_code==422
    tampered={**p,"plan":{**p["plan"],"expected_registry_revision":"0"},"confirmed":True}
    assert client.post(PATH+"/apply",json=tampered).status_code==403
    assert client.post(PATH+"/apply",json={**p,"confirmed":True},headers={"Origin":"http://evil.test"}).status_code==403
    receipt=commit(client,p)
    assert receipt["owner_revision"]==1 and receipt["execution_authorized"] is False
    assert commit(client,p)["replayed"] is True
    assert client.post(PATH+"/receipt",json=p).json()["owner_event_id"]==receipt["owner_event_id"]
    assert client.post(PATH+"/apply",json={**stale,"confirmed":True}).status_code==409
    _,foreign=seed(dsn)
    foreign_edit={"action":"UPSERT_RULE","rule":request_rule(scope="INSTANCE",target_id=str(foreign))}
    assert client.post(PATH+"/preview",json={**revision(client),"edit":foreign_edit}).status_code==403
    invalid={"action":"UPSERT_PROFILE_BUDGET","profile":{"profile_id":str(profile.profile_id),"p0_reserved_slots":3}}
    assert client.post(PATH+"/preview",json={**revision(client),"edit":invalid}).status_code==422
    pending=preview(client,{"action":"UPSERT_PROFILE_BUDGET","profile":{
        "profile_id":str(profile.profile_id),"p0_reserved_slots":1,"input_token_bound":1000}})
    registry=call(dsn,read_registry,operator(uid),iid)
    call(dsn,replace_registry,operator(uid),replace_command(iid,registry.spec,registry.revision))
    assert client.post(PATH+"/apply",json={**pending,"confirmed":True}).status_code==409
    # Historical receipt is not renewed authority, even after registry change.
    assert commit(client,p)["replayed"] is True
    pending=preview(client,{"action":"UPSERT_PROFILE_BUDGET","profile":{
        "profile_id":str(profile.profile_id),"p0_reserved_slots":1,"input_token_bound":1000}})
    assert login(client,"configuration",CONFIG).status_code==200
    assert client.post(PATH+"/apply",json={**pending,"confirmed":True}).status_code==403
    pending=preview(client,{"action":"UPSERT_PROFILE_BUDGET","profile":{
        "profile_id":str(profile.profile_id),"p0_reserved_slots":1,"input_token_bound":1000}})
    assert commit(client,pending)["owner_revision"]==2
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("""SELECT count(*) FROM execution_budget_revisions r
            JOIN outbox o ON r.event_id=o.event_id WHERE r.user_id=%s""",(uid,)).fetchone()==(2,)


def test_http_config_controls_actual_admission_and_reserved_vs_reported(dsn,configured,monkeypatch):
    uid,iid,backend,admin,client=configured
    _,profiles=install_models(dsn,uid,iid,{"CONVERSATION":("local-chat",)},concurrent=2)
    profile=profiles["local-chat"]
    assert login(client,"configuration",CONFIG).status_code==200
    commit(client,preview(client,{"action":"UPSERT_RULE","rule":request_rule()}))
    commit(client,preview(client,{"action":"UPSERT_PROFILE_BUDGET","profile":{
        "profile_id":str(profile.profile_id),"p0_reserved_slots":1,"input_token_bound":1000}}))
    sent=[]
    def transport(req,timeout):
        sent.append(req.full_url)
        if len(sent)==1:
            # The existing admission transaction is already committed and no
            # DB lock is held during the provider call.
            observed=usage(client)
            active,=observed["active_profiles"]
            assert active["active_requests"]=="1" and active["active_non_p0"]=="1"
            assert active["available_slots"]=="1" and active["non_p0_available_slots"]=="0"
            dispatch=observed["dispatches"][0]
            assert dispatch["status"]=="ACTIVE" and dispatch["input_tokens_reserved"]=="1000"
            assert dispatch["input_tokens_reported"] is None
            window,=windows(client)["records"]
            assert window["totals"]["active_input_reserved"]=="1000"
            assert window["hard_remaining"]=="1" and window["non_p0_remaining"]=="0"
        return reply()
    monkeypatch.setattr("persona_agent.registered_model_gateway.restricted_open",transport)
    assert probe(dsn,uid,iid,profile).outcome=="SUCCESS"
    assert probe(dsn,uid,iid,profile).outcome=="UNAVAILABLE"
    respond(dsn,uid,turn(dsn,uid,iid))
    with pytest.raises(ModelUnavailable,match="budget"):
        respond(dsn,uid,turn(dsn,uid,iid))
    assert len(sent)==2
    window,=windows(client)["records"]
    assert window["totals"]["requests"]=="2" and window["hard_remaining"]=="0"
    assert window["non_p0_remaining"]=="0" and window["soft_exceeded"] is True
    assert window["totals"]["input_tokens_reported"]=="20"
    assert window["totals"]["output_tokens_reported"]=="10"
    assert window["totals"]["tokens"]=="30"
    assert window["totals"]["active_input_reserved"] is None
    observed=usage(client)
    assert observed["monetary_cost"] is None and observed["currency"] is None and observed["rate_revision"] is None
    assert len(observed["groups"])==2
    for group in observed["groups"]:
        assert group["admitted_attempts"]=="1" and group["latency_samples"]=="1"
        assert group["latency_mean_ms"] is not None
        assert group["input_tokens_reported"]=="10" and group["output_tokens_reported"]=="5"
        assert group["configured_input_reserved"]=="1000"
        assert group["estimated_input_reserved"] is None
    rejected=[d for d in observed["dispatches"] if d["status"]=="REJECTED"]
    assert len(rejected)==2 and all(d["reason"]=="BUDGET" and d["input_tokens_reserved"] is None for d in rejected)
    assert observed["active_profiles"][0]["active_requests"]=="0"
    assert "Explain oak trees." not in repr(observed)
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT count(*) FROM model_budget_reservations WHERE user_id=%s",(uid,)).fetchone()==(2,)


def test_unknown_historical_consumption_not_zero_and_hard_token_denial(dsn,configured,monkeypatch):
    uid,iid,backend,admin,client=configured
    _,profiles=install_models(dsn,uid,iid,{"CONVERSATION":("local-chat",)})
    profile=profiles["local-chat"]
    sent=[]
    def transport(req,timeout):
        sent.append(req.full_url)
        return FakeHTTPResponse(b'{"message":{"content":"OK"},"done_reason":"stop"}')
    monkeypatch.setattr("persona_agent.registered_model_gateway.restricted_open",transport)
    assert probe(dsn,uid,iid,profile).outcome=="SUCCESS"
    assert login(client,"configuration",CONFIG).status_code==200
    commit(client,preview(client,{"action":"UPSERT_PROFILE_BUDGET","profile":{
        "profile_id":str(profile.profile_id),"input_token_bound":1000}}))
    commit(client,preview(client,{"action":"UPSERT_RULE","rule":request_rule(
        metric="TOKENS",hard_limit=100000,soft_limit=None,p0_reserved=0)}))
    window,=windows(client)["records"]
    assert window["accounted_unknown"] is True
    assert window["hard_remaining"] is None and window["totals"]["unknown"]=="1"
    assert probe(dsn,uid,iid,profile).outcome=="UNAVAILABLE"
    assert len(sent)==1
    group,=usage(client)["groups"]
    assert group["input_tokens_reported"] is None and group["input_known_attempts"]=="0"
    assert group["output_tokens_reported"] is None and group["output_known_attempts"]=="0"
    assert group["configured_input_reserved"] is None


def test_window_pages_and_exact_revisions(dsn,configured):
    uid,iid,backend,admin,client=configured
    assert login(client,"configuration",CONFIG).status_code==200
    # Multiple bounded windows, no provider calls.
    configure(dsn,uid,iid,*(rule(**request_rule(window_seconds=60+i)) for i in range(17)))
    first=windows(client)
    assert len(first["records"])==16 and first["next_offset"]==16
    last=windows(client,16)
    assert len(last["records"])==1 and last["next_offset"] is None
    assert all(r["totals"]["requests"]=="0" and r["hard_remaining"]=="2" for r in first["records"]+last["records"])
    assert client.post(PATH+"/windows",json={**revision(client),"offset":129}).status_code==422
    assert client.post(PATH+"/windows",json={**revision(client),"expected_revision":"0","offset":0}).status_code==409


def test_estimated_bounds_and_user_wide_scope_do_not_leak_foreign_user(dsn,monkeypatch):
    from persona_agent.admin_budgets import BudgetAdmin
    from persona_agent.admin_configuration import LocalConfigurationAuthority
    from persona_agent.admin_budget_contracts import WindowsRequest
    from persona_agent.execution_budgets import inspect_budgets

    uid,iid,sibling=seed(dsn,two=True)
    foreign,other=seed(dsn)
    _,profiles=install_models(dsn,uid,iid,{"CONVERSATION":("local-chat",)})
    _,others=install_models(dsn,foreign,other,{"CONVERSATION":("foreign-chat",)})
    profile=profiles["local-chat"]
    configure(dsn,uid,iid,rule(metric="REQUESTS",hard_limit=20))
    monkeypatch.setattr("persona_agent.registered_model_gateway.restricted_open",lambda *a,**k:reply())
    assert probe(dsn,uid,iid,profile).outcome=="SUCCESS"
    assert probe(dsn,uid,sibling,profile).outcome=="SUCCESS"
    assert probe(dsn,foreign,other,others["foreign-chat"]).outcome=="SUCCESS"
    admin=BudgetAdmin(dsn=dsn,authority=LocalConfigurationAuthority(uid,iid,uuid4()))
    observed=admin.usage()
    group,=observed.groups
    assert group.admitted_attempts=="2" and group.input_tokens_reported=="20"
    assert group.estimated_input_samples=="2" and int(group.estimated_input_reserved)>0
    assert group.configured_input_reserved is None
    assert {d.instance_id for d in observed.dispatches}=={iid,sibling}
    window,=admin.windows(WindowsRequest(expected_revision="1",expected_registry_revision="1")).records
    assert window.totals.requests=="2" and window.hard_remaining=="18"
    instance=call(dsn,inspect_budgets,credential(dsn,uid,iid).token,iid)
    assert instance["rules"][0]["instance_totals"]["requests"]==1
    assert instance["rules"][0]["hard_remaining"] is None
    assert str(sibling) not in repr(instance) and str(other) not in repr(observed)


def test_registry_fence_is_rechecked_in_owner_transaction(dsn,configured,monkeypatch):
    from persona_agent.admin_budgets import BudgetAdmin
    uid,iid,backend,admin,client=configured
    install_models(dsn,uid,iid,{"CONVERSATION":("local-chat",)})
    assert login(client,"configuration",CONFIG).status_code==200
    p=preview(client,{"action":"UPSERT_RULE","rule":request_rule()})
    original=BudgetAdmin._change
    def changed(self,plan):
        result=original(self,plan)
        registry=call(dsn,read_registry,operator(uid),iid)
        call(dsn,replace_registry,operator(uid),replace_command(iid,registry.spec,registry.revision))
        return result
    monkeypatch.setattr(BudgetAdmin,"_change",changed)
    assert client.post(PATH+"/apply",json={**p,"confirmed":True}).status_code==409
    assert revision(client)=={"expected_revision":"0","expected_registry_revision":"2"}
