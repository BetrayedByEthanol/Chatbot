"""ADM-3B: actual retrieval, private source reads and registered dispatch evidence."""
import json
from uuid import uuid4

import pytest
psycopg=pytest.importorskip("psycopg")

from persona_agent.application_contracts import InspectionContent
from persona_agent.conversation import respond_to_text
from persona_agent.conversation_contracts import ModelUnavailable
from persona_agent.diagnostic_collection import collect_diagnostics
from persona_agent.diagnostics import DiagnosticBuffer, DiagnosticSpan, Severity
from persona_agent.inspection_consent import revoke_inspection_consent
from persona_agent.runtime_model_routing import RegistryRuntime
from test_admin_turns import client_for, PATH
from test_admin_http import login
from test_phase1_conversation import actor, call, seed, FakeGateway
from test_phase2_retrieval import remember, open_topic, turn as topic_turn, episode
from test_p35_f1_inspection import operator, snapshot
from test_p35_f2a_developer_cli import credential
from test_p35_f2b_private_diagnostics import private_token
from test_p35_f3b_runtime_routing import install_models, dispatch_rows
from test_p35_f4c_budget_enforcement import configure, reply, turn, rule
from workflow_evidence_helpers import invalidate


def context(client,tid):
    response=client.get(PATH+"/"+str(tid)+"/context")
    assert response.status_code==200,response.text
    return response.json()


def candidate_path(tid,record_id):
    return PATH+"/"+str(tid)+"/candidates/"+str(record_id)


def focused(dsn,uid,iid,title):
    conv=uuid4()
    initial=topic_turn(dsn,uid,iid,conv,"Let's discuss "+title+".")
    open_topic(dsn,uid,iid,conv,initial,title)
    return topic_turn(dsn,uid,iid,conv,"What about that?")


def test_actual_rank_format_and_committed_context_with_live_private_consent(dsn):
    uid,iid=seed(dsn)
    foreign,other=seed(dsn)
    source,saved=remember(dsn,uid,iid,uuid4(),"My favorite drink is tea.")
    other_source,other_saved=remember(dsn,foreign,other,uuid4(),
        "My favorite drink is coffee.",value="coffee")
    entered=focused(dsn,uid,iid,"favorite drink")
    buffer=DiagnosticBuffer(minimum_level=Severity.DEBUG)
    span=DiagnosticSpan(buffer,uid,iid,uuid4(),entered.turn_id)
    gateway=FakeGateway("Private generated answer")
    committed=call(dsn,respond_to_text,actor(uid),entered.turn_id,gateway,diagnostic_span=span)
    assert "Potentially relevant historical context" in gateway.calls[0][0].content
    assert str(source.turn_id) in gateway.calls[0][0].content
    assert call(dsn,respond_to_text,actor(uid),entered.turn_id,gateway,diagnostic_span=span).replayed
    assert len(gateway.calls)==1
    call(dsn,collect_diagnostics,operator(uid),iid,buffer,limit=200)
    inspector=credential(dsn,uid,iid)
    _,_,grant,private=private_token(dsn,uid,iid,InspectionContent.MEMORY)
    before=snapshot(dsn,uid)
    with client_for(dsn,iid) as client:
        assert client.get(PATH+"/"+str(entered.turn_id)+"/context").status_code==401
        assert login(client,"inspection",inspector.token).status_code==200
        result=context(client,entered.turn_id)
        assert any(c["category"]=="TOPIC_RECALL" and c["decision"]=="INCLUDED"
                   for c in result["components"])
        rows=[r for r in result["retrieval"] if r["source_id"]==str(saved.memory_id)]
        ranked,= [r for r in rows if r["rank"] is not None]
        assert ranked["rank"]==1 and ranked["score_millionths"]>0
        formatted,= [r for r in rows if r["rank"] is None and r["response_id"] is None]
        assert formatted["decision"]=="INCLUDED"
        linked,= [e for e in result["evidence"] if e["kind"]=="TOPIC_CONTEXT"]
        assert linked["response_id"]==str(committed.response_id) and linked["source_id"]==str(saved.memory_id)
        assert linked["relation"]=="COMMITTED_CONTEXT"
        assert not result["dispatches"]
        for secret in ("tea","Private generated answer","My favorite drink",inspector.token,str(other_saved.memory_id)):
            assert secret not in repr(result)
        path=candidate_path(entered.turn_id,ranked["record_id"])
        assert client.get(path).status_code==403
        assert client.get(PATH+"/"+str(other_source.turn_id)+"/context").status_code==403
        assert login(client,"inspection",private.token).status_code==200
        current=client.get(path)
        assert current.status_code==200,current.text
        assert current.json()["content"]=="tea" and current.json()["current_version"]=="1"
        assert client.get(candidate_path(entered.turn_id,uuid4())).status_code==403
        assert client.get(candidate_path(source.turn_id,ranked["record_id"])).status_code==403
        assert client.get(path,headers={"Origin":"http://evil.test"}).status_code==403
        assert snapshot(dsn,uid)==before
        invalidate(dsn,uid,iid,saved,"EXPIRE")
        withheld=client.get(path)
        assert withheld.status_code==200 and withheld.json()["content"] is None
        call(dsn,revoke_inspection_consent,operator(uid),grant.grant_id)
        assert client.get(path).status_code==403
        assert client.get(PATH+"/"+str(entered.turn_id)+"/context").status_code==403
    assert len(gateway.calls)==1


def test_actual_async_episode_producer_link_not_reconstructed(dsn):
    uid,iid=seed(dsn)
    source=episode(dsn,uid,iid)
    entered=focused(dsn,uid,iid,"rescue dog adoption")
    token=credential(dsn,uid,iid)
    buffer=DiagnosticBuffer(minimum_level=Severity.DEBUG)
    gateway=FakeGateway()
    result=call(dsn,respond_to_text,actor(uid),entered.turn_id,gateway,
        diagnostic_span=DiagnosticSpan(buffer,uid,iid,uuid4(),entered.turn_id))
    call(dsn,collect_diagnostics,operator(uid),iid,buffer,limit=200)
    with psycopg.connect(dsn,autocommit=True) as conn:
        eid,oid=conn.execute("""SELECT e.episode_id,j.operation_id FROM memory_episodes e
            JOIN conversation_summary_jobs j ON j.summary_id=e.summary_id
            AND j.user_id=e.user_id AND j.instance_id=e.instance_id
            WHERE e.user_id=%s AND e.instance_id=%s AND e.source_turn_id=%s""",
            (uid,iid,source.turn_id)).fetchone()
    with client_for(dsn,iid) as client:
        assert login(client,"inspection",token.token).status_code==200
        value=context(client,entered.turn_id)
        item,=[e for e in value["evidence"] if e["source_id"]==str(eid)]
        assert item["operation_id"]==str(oid) and item["source_turn_id"]==str(source.turn_id)
        assert item["response_id"]==str(result.response_id)
        assert item["relation"]=="COMMITTED_CONTEXT"
        assert "User reported adopting a rescue dog" not in repr(value)
    assert len(gateway.calls)==1


def test_actual_dispatch_decisions_character_allocation_and_budget_denial(dsn,monkeypatch):
    uid,iid=seed(dsn)
    from persona_agent.model_registry import replace_registry
    from persona_agent.model_registry_contracts import RegistrySpec
    from test_p35_f3a_model_registry import operator as registry_operator, replace_command
    spec,profiles=install_models(dsn,uid,iid,{"CONVERSATION":("local-first","local-second","local-third")})
    updated=spec.model_dump(mode="json")
    updated["profiles"][0]["enabled"]=False
    call(dsn,replace_registry,registry_operator(uid),replace_command(iid,RegistrySpec.model_validate(updated),1))
    configure(dsn,uid,iid,rule(metric="REQUESTS",hard_limit=1))
    seen=[]
    def transport(req,timeout):
        seen.append(json.loads(req.data))
        return reply()
    monkeypatch.setattr("persona_agent.registered_model_gateway.restricted_open",transport)
    first=turn(dsn,uid,iid)
    response=call(dsn,respond_to_text,actor(uid),first.turn_id,RegistryRuntime())
    denied=turn(dsn,uid,iid)
    with pytest.raises(ModelUnavailable,match="budget"):
        call(dsn,respond_to_text,actor(uid),denied.turn_id,RegistryRuntime())
    token=credential(dsn,uid,iid)
    with client_for(dsn,iid) as client:
        assert login(client,"inspection",token.token).status_code==200
        value=context(client,first.turn_id)
        d,=value["dispatches"]
        assert d["exact_response_link"] and d["owner_result_id"]==str(response.response_id)
        assert d["registry_revision"]=="2" and d["workload"]=="CONVERSATION"
        assert d["routing_mode"]=="FALLBACK" and d["profile_id"]==str(profiles["local-second"].profile_id)
        assert [x["reason"] for x in d["decisions"]]==["PROFILE_DISABLED","SELECTED","LOWER_PREFERENCE"]
        assert d["allocation"]==dispatch_rows(dsn,uid,iid)[0]["context_allocation"]
        assert d["allocation"]["message_chars"]==sum(len(m["content"]) for m in seen[0]["messages"])
        assert d["input_tokens_reported"]=="10" and d["output_tokens_reported"]=="5"
        assert not value["components"] and not value["retrieval"]
        rejected,=context(client,denied.turn_id)["dispatches"]
        assert rejected["status"]=="REJECTED" and rejected["reason"]=="BUDGET"
        assert not rejected["exact_response_link"] and rejected["input_tokens_reported"] is None
        assert rejected["decisions"][1]["reason"]=="BUDGET"
        assert "Explain oak trees." not in repr(value)
    assert len(seen)==1
