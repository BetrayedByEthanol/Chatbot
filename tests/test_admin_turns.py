"""ADM-D1–D6/D11: real owner timelines and actual diagnostic producers."""
from datetime import datetime
from uuid import UUID, uuid4

import pytest
psycopg = pytest.importorskip("psycopg")

from fastapi.testclient import TestClient
from persona_agent.admin_http import create_admin_api, PREFIX
from persona_agent.application_host import AuthenticatedTextApplication
from persona_agent.conversation import ingest_text, respond_to_text
from persona_agent.diagnostic_collection import collect_diagnostics
from persona_agent.diagnostics import DiagnosticBuffer, DiagnosticSpan, Severity
from persona_agent.inspection import revoke_inspection_session
from persona_agent.operation_control import CancelOperationCommand, cancel_operation
from persona_agent.operation_scheduler import configure_resource_pool
from persona_agent.response_orchestrator import respond_to_user_text
from persona_agent.runtime_model_routing import RegistryRuntime
from persona_agent.tool_contracts import RESOURCE_KEY
from test_admin_http import BASE, login
from test_mvp07a_application import provision
from test_p35_f1_inspection import operator, snapshot
from test_p35_f2a_developer_cli import credential, submit, ack
from test_phase1_conversation import actor, call, seed, command, FakeGateway
from test_p35_f3b_runtime_routing import install_models
from test_p35_f4c_budget_enforcement import reply as provider_reply

PATH = PREFIX + "/turns"


def client_for(dsn, iid):
    return TestClient(create_admin_api(dsn=dsn,directory="/unused",instance_id=iid),
                      base_url=BASE,headers={"Origin":BASE})


def timeline(client, tid):
    response=client.get(PATH+"/"+str(tid)+"/timeline")
    assert response.status_code==200,response.text
    return response.json()


def test_actual_ingress_preflight_context_commit_ack_replay_and_privacy(dsn):
    uid,iid=seed(dsn)
    foreign,other=seed(dsn)
    token=credential(dsn,uid,iid)
    app_token=provision(dsn,uid,iid)
    buffer=DiagnosticBuffer(minimum_level=Severity.DEBUG)
    gateway=FakeGateway("Sensitive reply marker")
    app=AuthenticatedTextApplication(dsn,gateway,diagnostics=buffer)
    private="I made a private marker yesterday."
    first=submit(app,app_token,private,"one")
    assert first["type"]=="reply",first
    assert ack(app,app_token,first)["type"]=="ack"
    assert submit(app,app_token,private,"one")["replayed"]
    direct=submit(app,app_token,"What time is it?","two")
    assert direct["type"]=="reply",direct
    assert len(gateway.calls)==1
    call(dsn,collect_diagnostics,operator(uid),iid,buffer,limit=200)
    other_turn=call(dsn,ingest_text,actor(foreign),command(other,text="Foreign secret"))
    before=snapshot(dsn,uid)
    with client_for(dsn,iid) as client:
        assert client.post(PATH+"/page",json={}).status_code==401
        assert login(client,"application",app_token.token).status_code==200
        assert client.get(PATH+"/access").status_code==403
        assert login(client,"inspection",token.token).status_code==200
        page=client.post(PATH+"/page",json={}).json()
        assert {r["turn_id"] for r in page["records"]}=={first["turn_id"],direct["turn_id"]}
        assert page["instance_id"]==str(iid)
        result=timeline(client,first["turn_id"])
        assert result["response_id"]==first["response_id"]
        assert result["response_status"]=="DELIVERED"
        assert result["output_ready_ms"]>=0 and result["delivered_ms"]>=0
        assert result["first_token_ms"] is None
        assert result["general_depth_policy"]==result["passive_policy"]=="UNAVAILABLE"
        entries=result["entries"]
        assert [datetime.fromisoformat(e["at"]) for e in entries]==sorted(datetime.fromisoformat(e["at"]) for e in entries)
        assert any(e["stage"]=="INPUT_PERSISTED" for e in entries)
        assert any(e["stage"]=="OUTPUT_READY" for e in entries)
        assert any(e["stage"]=="DELIVERY_ACK" for e in entries)
        assert any(e["source"]=="EVENT" for e in entries)
        preflight=[e for e in entries if e["stage"]=="DECISION" and e["category"] is None
                   and e["decision"]=="SELECTED"]
        assert preflight and all(e["route"]=="MODEL" and int(e["duration_ms"])>=0 for e in preflight)
        methods=[e for e in entries if e["stage"]=="DECISION" and e["category"]=="OTHER_SYSTEM"]
        assert len(methods)==1 and methods[0]["attempt"]==1
        inference=[e for e in entries if e["stage"]=="INFERENCE_FINISHED"]
        assert len(inference)==1 and int(inference[0]["duration_ms"])>=0
        assert any(e["stage"]=="RESPONSE_COMMITTED" and e["trace_id"]==inference[0]["trace_id"]
                   and e["duration_ms"] is not None for e in entries)
        assert any(e["stage"]=="DELIVERY_ACKNOWLEDGED" and e["duration_ms"] is not None for e in entries)
        assert any(e["reason"]=="REPLAYED" for e in entries)
        assert any(a["category"]=="CURRENT_INPUT" and a["decision"]=="INCLUDED" for a in result["activation"])
        with psycopg.connect(dsn,autocommit=True) as conn:
            saved=conn.execute("""SELECT signal_id,confidence FROM conversation_intent_signals
                WHERE turn_id=%s""",(first["turn_id"],)).fetchall()
        assert saved
        assert {(s["signal_id"],s["confidence"]) for s in result["intent_signals"]}=={
            (str(i),float(c)) for i,c in saved}
        clock=timeline(client,direct["turn_id"])
        assert any(e["stage"]=="INFERENCE_SKIPPED" and e["route"]=="CLOCK" for e in clock["entries"])
        assert not any(e["stage"]=="INFERENCE_FINISHED" for e in clock["entries"])
        for secret in (private,"Sensitive reply marker","Foreign secret",app_token.token,token.token,"fake-model"):
            assert secret not in repr(result)+repr(clock)+repr(page)
        assert client.get(PATH+"/"+str(other_turn.turn_id)+"/timeline").status_code==403
        assert client.get(PATH+"/"+str(uuid4())+"/timeline").status_code==403
        assert client.post(PATH+"/page",json={"instance_id":str(other)}).status_code==422
        assert client.post(PATH+"/page",json={},headers={"Origin":"http://evil.test"}).status_code==403
        assert client.get(PATH+"/access").status_code==200
        call(dsn,revoke_inspection_session,operator(uid),token.session_id)
        assert client.get(PATH+"/access").status_code==403
        assert client.get(PATH+"/"+first["turn_id"]+"/timeline").status_code==403
        assert client.post(PREFIX+"/logout",json={}).status_code==204
        assert client.get(PATH+"/access").status_code==401
    assert snapshot(dsn,uid)==before
    assert len(gateway.calls)==1


def test_registered_dispatch_exact_owner_link_and_missing_collected_telemetry(dsn,monkeypatch,tmp_path):
    uid,iid=seed(dsn)
    spec,profiles=install_models(dsn,uid,iid,{"CONVERSATION":("local-chat",)})
    token=credential(dsn,uid,iid)
    entered=call(dsn,ingest_text,actor(uid),command(iid,text="Explain oak trees."))
    monkeypatch.setattr("persona_agent.registered_model_gateway.restricted_open",lambda *a,**k:provider_reply())
    response=call(dsn,respond_to_text,actor(uid),entered.turn_id,RegistryRuntime())
    # Change the same profile ID after execution; old attribution must not
    # resolve against the latest registry or the startup configuration.
    from persona_agent.model_registry import replace_registry
    from persona_agent.model_registry_contracts import RegistrySpec
    from test_p35_f3a_model_registry import operator as registry_operator,replace_command
    revised=spec.model_dump(mode="json")
    revised["profiles"][0].update(model="replacement-chat",timeout_seconds=180,thinking="on")
    call(dsn,replace_registry,registry_operator(uid),replace_command(iid,RegistrySpec.model_validate(revised),1))
    with client_for(dsn,iid) as client:
        assert login(client,"inspection",token.token).status_code==200
        result=timeline(client,entered.turn_id)
        assert not any(e["source"]=="DIAGNOSTIC" for e in result["entries"])
        assert result["activation"]==[]
        dispatch=[e for e in result["entries"] if e["source"]=="DISPATCH"]
        assert [e["stage"] for e in dispatch]==["DISPATCH_ADMITTED","DISPATCH_FINISHED"]
        assert dispatch[0]["dispatch_id"]==dispatch[1]["dispatch_id"]
        assert dispatch[1]["response_id"]==str(response.response_id)
        assert dispatch[1]["outcome"]=="SUCCEEDED" and dispatch[1]["duration_ms"] is not None
        assert all(e["model_attribution"]["model"] is None for e in dispatch)
        assert "local-chat" not in repr(dispatch)
        assert result["delivered_ms"] is None and result["first_token_ms"] is None
    # The unified dashboard has both existing inspection and configuration
    # delegates; model tags are available only in that combined scope.
    import hashlib
    import secrets
    from persona_agent.admin_credentials import CredentialAdmin
    from persona_agent.admin_configuration import LocalConfigurationAuthority
    from persona_agent.credential_backend import DisabledCredentialBackend
    from persona_agent.admin_runtime import RuntimeController
    secret=secrets.token_urlsafe(32)
    config=CredentialAdmin(dsn=dsn,authority=LocalConfigurationAuthority(uid,iid,uuid4()),backend=DisabledCredentialBackend())
    api=create_admin_api(dsn=dsn,directory=tmp_path,instance_id=iid,
        runtime_controller=RuntimeController(tmp_path,env={}),
        operator_digest=hashlib.sha256(secret.encode()).digest(),
        credential_admin=config,configuration_digest=hashlib.sha256(b"separate-unused").digest(),
        unified_issuer=lambda ttl:{"inspection":token.token})
    with TestClient(api,base_url=BASE,headers={"Origin":BASE}) as client:
        assert login(client,"admin",secret).status_code==200
        result=timeline(client,entered.turn_id)
        dispatch=[e for e in result["entries"] if e["source"]=="DISPATCH"]
        assert len(dispatch)==2
        for entry in dispatch:
            metadata=entry["model_attribution"]
            assert metadata["model"]=="local-chat"
            assert metadata["provider_kind"]=="OLLAMA"
            assert metadata["workload"]=="CONVERSATION"
            assert metadata["profile_id"]==str(profiles["local-chat"].profile_id)
            assert metadata["registry_revision"]=="1"
            assert metadata["configured_timeout_seconds"]==25
            assert metadata["configured_thinking"]=="default"
            assert metadata["context_chars"]>0
        assert "replacement-chat" not in repr(dispatch)
        assert "127.0.0.1" not in repr(dispatch)
        assert all(e["model_attribution"] is None for e in result["entries"] if e["source"]!="DISPATCH")
        assert result["delivered_ms"] is None and result["first_token_ms"] is None
    from persona_agent.admin_turns import read_turn_timeline
    wrong=call(dsn,read_turn_timeline,token.token,iid,entered.turn_id,configuration_user_id=uuid4())
    assert all(e.model_attribution is None or e.model_attribution.model is None for e in wrong.entries)


def test_observed_tool_wait_deferral_and_dependency_no_extra_inference(dsn):
    uid,iid=seed(dsn)
    token=credential(dsn,uid,iid)
    call(dsn,configure_resource_pool,RESOURCE_KEY,capacity_units=2)
    entered=call(dsn,ingest_text,actor(uid),command(iid,text="Count words in: alpha beta beta gamma"))
    buffer=DiagnosticBuffer(minimum_level=Severity.DEBUG)
    span=DiagnosticSpan(buffer,uid,iid,uuid4(),entered.turn_id)
    gateway=FakeGateway()
    response=call(dsn,respond_to_user_text,actor(uid),entered.turn_id,gateway,await_seconds=0,diagnostic_span=span)
    call(dsn,collect_diagnostics,operator(uid),iid,buffer,limit=200)
    with client_for(dsn,iid) as client:
        assert login(client,"inspection",token.token).status_code==200
        result=timeline(client,entered.turn_id)
        dependency=result["tool_dependency"]
        assert dependency["committed_reply_mode"]=="DEFERRED"
        assert dependency["admission_state"]=="QUEUED"
        assert dependency["execution_policy"]=="FOREGROUND_ASYNC"
        assert result["response_id"]==str(response.response_id)
        wait=[e for e in result["entries"] if e["stage"]=="DECISION" and e["domain"]=="TOOL"
              and e["decision"]=="SELECTED"]
        assert len(wait)==1 and wait[0]["outcome"]=="DEFERRED"
        assert wait[0]["operation_id"]==dependency["operation_id"] and int(wait[0]["duration_ms"])>=0
        assert not gateway.calls
        assert any(e["stage"]=="OPERATION_CREATED" and e["operation_id"]==dependency["operation_id"] for e in result["entries"])
    # Scope-specific cleanup of the newly created queued test operation.
    with psycopg.connect(dsn,autocommit=True) as conn:
        version=conn.execute("SELECT version FROM operations WHERE operation_id=%s",
                             (dependency["operation_id"],)).fetchone()[0]
    call(dsn,cancel_operation,actor(uid),CancelOperationCommand(operation_id=UUID(dependency["operation_id"]),
        expected_version=version,idempotency_key=str(uuid4())))


def test_turn_keyset_page_bounded_and_cursor_validation(dsn):
    uid,iid=seed(dsn)
    token=credential(dsn,uid,iid)
    conversation=uuid4()
    ids={str(call(dsn,ingest_text,actor(uid),command(iid,conversation,text="Message "+str(n))).turn_id)
         for n in range(33)}
    with client_for(dsn,iid) as client:
        assert login(client,"inspection",token.token).status_code==200
        first=client.post(PATH+"/page",json={}).json()
        assert len(first["records"])==32 and first["truncated"]
        second=client.post(PATH+"/page",json={"before":first["next_before"]}).json()
        assert len(second["records"])==1 and not second["truncated"]
        assert {r["turn_id"] for r in first["records"]+second["records"]}==ids
        bad={"before":{"at":"2026-01-01T00:00:00","id":str(uuid4())}}
        assert client.post(PATH+"/page",json=bad).status_code==422


def test_interpretation_choice_and_persisted_model_confidence_are_observed_once(dsn):
    from test_mvp01b_model_intent import EnrichedModel, candidate
    uid,iid=seed(dsn)
    token=credential(dsn,uid,iid)
    app_token=provision(dsn,uid,iid)
    buffer=DiagnosticBuffer(minimum_level=Severity.DEBUG)
    message="Lately I've been thinking about walking more."
    gateway=EnrichedModel(candidate(quote=message,confidence=0.9))
    app=AuthenticatedTextApplication(dsn,gateway,diagnostics=buffer)
    response=submit(app,app_token,message,"interpreted")
    assert response["type"]=="reply",response
    call(dsn,collect_diagnostics,operator(uid),iid,buffer,limit=200)
    with client_for(dsn,iid) as client:
        assert login(client,"inspection",token.token).status_code==200
        result=timeline(client,response["turn_id"])
        chosen=[e for e in result["entries"] if e["stage"]=="DECISION" and
                e["category"]=="INTENT" and e["decision"]=="SELECTED"]
        assert len(chosen)==1 and chosen[0]["attempt"]==1
        signal,=result["intent_signals"]
        assert signal["epistemic_status"]=="MODEL_PROPOSED"
        assert signal["confidence"]==0.9 and signal["source_response_id"]==response["response_id"]
        assert message not in repr(result)
    assert gateway.enriched_calls==1 and gateway.plain_calls==0
