"""Production model-boundary contracts, without a network or new owner authority."""
import json
from datetime import datetime, timezone
from uuid import uuid4

import pytest

from persona_agent.cognitive_contracts import (
    CognitiveDraft, CognitiveFailureCode, CognitiveWork, InvalidCognitiveProposal,
)
from persona_agent.cognitive_inference import structured_request, resolve_draft
from persona_agent.conversation_contracts import ModelMessage, ModelUnavailable
from persona_agent.meta_episodic_contracts import PatternEpisode
from persona_agent.model_gateway import (
    OllamaChatGateway, StructuredModelFailure, ModelGatewayFailureCode,
)
from test_phase1_model_gateway import FakeHTTPResponse


def fixture(*,eligible=True,historical=True):
    ids=[uuid4(),uuid4(),uuid4()]
    turns=tuple({"turn_id":ident,"source_eligible":eligible and i!=1}
                for i,ident in enumerate(ids))
    episodes=tuple(PatternEpisode(
        uuid4(),uuid4(),uuid4(),datetime.now(timezone.utc),"garden",
        "Report","Quote","hash") for _ in range(3)) if historical else ()
    work=CognitiveWork(
        operation_id=uuid4(),user_id=uuid4(),instance_id=uuid4(),
        conversation_id=uuid4(),expected_generation=1,start_sequence=1,
        end_sequence=3,source_digest="fixture",turns=turns,
        pattern_candidates=episodes,
    )
    # UUIDs appearing in user prose are data, not identifier fields.
    evidence=[{"turn_id":str(r["turn_id"]),"sequence":i+1,
               "user":f"Garden progress {r['turn_id']}" if r["source_eligible"] else "",
               **({} if r["source_eligible"] else {"source_omitted":True})}
              for i,r in enumerate(turns)]
    messages=[ModelMessage("system","Fixture instructions.")]
    if historical:
        messages.append(ModelMessage("user",json.dumps({"historical_episode_data":[
            {"episode_id":str(ep.episode_id),"source_turn_id":str(ep.source_turn_id),
             "user_quote":ep.source_quote} for ep in episodes]})))
    messages.append(ModelMessage("user",json.dumps(evidence)))
    return work,tuple(messages)


def proposal(ref="T1",quote="Garden progress"):
    return {"kind":"OBSERVATION","subject":"USER","content":"Progress was reported.",
            "source_turn_id":ref,"evidence_quote":quote,"confidence":0.8}


def test_request_aliases_are_local_typed_eligible_and_preserve_prose():
    work,messages=fixture()
    request=structured_request(work,messages)
    evidence=json.loads(request.messages[-1].content)
    original=json.loads(messages[-1].content)
    assert [t["turn_id"] for t in evidence]==["T1","T2","T3"]
    assert [t["user"] for t in evidence]==[t["user"] for t in original]
    assert evidence[1]["source_omitted"] is True
    assert request.eligible_turns=={"T1","T3"}
    schema=request.schema
    assert "proposals" in schema["required"]
    defs=schema["$defs"]
    ref=defs["CognitiveProposal"]["properties"]["source_turn_id"]
    assert ref["enum"]==["T1","T3"] and "format" not in ref
    for field in ("supporting_episode_ids","counter_episode_ids"):
        assert defs["PatternProposal"]["properties"][field]["items"]["enum"]==[
            "E1","E2","E3"]
    history=json.loads(request.messages[-2].content)["historical_episode_data"]
    assert [ep["episode_id"] for ep in history]==["E1","E2","E3"]
    assert [ep["source_turn_id"] for ep in history]==["H1","H2","H3"]
    with pytest.raises(TypeError):
        request.turns["T1"]="foreign"
    second_work,second_messages=fixture()
    second=structured_request(second_work,second_messages)
    assert request.turns["T1"]!=second.turns["T1"]
    # Generating a wire schema never mutates the canonical UUID contract.
    assert CognitiveDraft.model_json_schema()["$defs"]["CognitiveProposal"][
        "properties"]["source_turn_id"]["format"]=="uuid"


def test_resolution_preserves_content_and_canonical_validation():
    work,messages=fixture()
    request=structured_request(work,messages)
    p=proposal()
    p["content"]="T1 E1 are literal text"
    raw={"proposals":[p],"patterns":[{"topic":"garden","hypothesis":"Tentative tendency",
         "supporting_episode_ids":["E1","E2"],"counter_episode_ids":["E3"]}]}
    draft=CognitiveDraft.model_validate_json(resolve_draft(json.dumps(raw),request))
    assert draft.proposals[0].source_turn_id==work.turns[0]["turn_id"]
    assert draft.proposals[0].content==p["content"]
    assert draft.patterns[0].supporting_episode_ids==tuple(
        ep.episode_id for ep in work.pattern_candidates[:2])
    assert draft.patterns[0].counter_episode_ids==(work.pattern_candidates[2].episode_id,)
    # Canonical validators still apply after strict mapping.
    raw["proposals"][0]["expiry_days"]=7
    from pydantic import ValidationError
    with pytest.raises(ValidationError):
        CognitiveDraft.model_validate_json(resolve_draft(json.dumps(raw),request))


@pytest.mark.parametrize("ref,code",[
    ("T4",CognitiveFailureCode.UNKNOWN_ALIAS),
    ("E1",CognitiveFailureCode.UNKNOWN_ALIAS),
    ("H1",CognitiveFailureCode.UNKNOWN_ALIAS),
    ("T2",CognitiveFailureCode.INELIGIBLE_SOURCE),
    ([],CognitiveFailureCode.UNKNOWN_ALIAS),
])
def test_bad_alias_never_guessed(ref,code):
    work,messages=fixture()
    with pytest.raises(InvalidCognitiveProposal) as err:
        resolve_draft(json.dumps({"proposals":[proposal(ref)]}),
                      structured_request(work,messages))
    assert err.value.code==code


@pytest.mark.parametrize("text,code",[
    ("not json",CognitiveFailureCode.INVALID_JSON),
    ("[]",CognitiveFailureCode.SCHEMA_VIOLATION),
    ("{}",CognitiveFailureCode.SCHEMA_VIOLATION),
    ('{"proposals":null}',CognitiveFailureCode.SCHEMA_VIOLATION),
])
def test_explicit_abstention_not_malformed_output(text,code):
    work,messages=fixture()
    request=structured_request(work,messages)
    with pytest.raises(InvalidCognitiveProposal) as err:
        resolve_draft(text,request)
    assert err.value.code==code
    assert CognitiveDraft.model_validate_json(
        resolve_draft('{"proposals":[]}',request)).proposals==()


def test_no_eligible_sources_constrain_arrays_not_empty_enum():
    work,messages=fixture(eligible=False,historical=False)
    request=structured_request(work,messages)
    assert request.schema["properties"]["proposals"]["maxItems"]==0
    assert request.schema["properties"]["patterns"]["maxItems"]==0
    assert not request.eligible_turns and not request.episodes


@pytest.mark.parametrize("model,think",[
    ("qwen2.5:7b",None),("qwen3.5:9b",False),("gpt-oss:latest","low"),
    ("unknown-model",None),
])
def test_gateway_structured_budget_and_thinking_do_not_change_foreground(
    monkeypatch,model,think,
):
    seen=[]
    def stub(req,timeout):
        seen.append(json.loads(req.data))
        return FakeHTTPResponse(json.dumps({"done_reason":"stop",
            "message":{"content":'{"proposals":[]}',"thinking":"private"}}).encode())
    monkeypatch.setattr("persona_agent.model_gateway.urlopen",stub)
    gateway=OllamaChatGateway(model)
    schema={"type":"object"}
    messages=[ModelMessage("user","fixture")]
    assert gateway.generate_structured(messages,schema=schema,max_tokens=2048).text=='{"proposals":[]}'
    gateway.generate(messages)
    assert len(seen)==2 and seen[0]["format"]==schema
    assert seen[0]["options"]=={"num_predict":2048}
    assert seen[0].get("think")==think
    assert not {"format","options","think"}.intersection(seen[1])


@pytest.mark.parametrize("payload,code",[
    ({"done_reason":"length","message":{"content":'{"proposals":[]}'}},
     ModelGatewayFailureCode.GENERATION_LIMIT),
    ({"message":{"content":"","thinking":"private"}},
     ModelGatewayFailureCode.INVALID_PROVIDER_RESPONSE),
    ({"unexpected":"private"},ModelGatewayFailureCode.INVALID_PROVIDER_RESPONSE),
])
def test_provider_failure_is_bounded_and_no_fallback(monkeypatch,payload,code):
    seen=[]
    def stub(req,timeout):
        seen.append(req)
        return FakeHTTPResponse(json.dumps(payload).encode())
    monkeypatch.setattr("persona_agent.model_gateway.urlopen",stub)
    with pytest.raises(ModelUnavailable) as err:
        OllamaChatGateway("fixture").generate_structured(
            [ModelMessage("user","fixture")],schema={"type":"object"},max_tokens=2048)
    assert isinstance(err.value,StructuredModelFailure)
    assert err.value.code==code and "private" not in str(err.value)
    assert len(seen)==1


def test_transport_diagnostic_no_retry(monkeypatch):
    seen=[]
    def stub(req,timeout):
        seen.append(req)
        raise TimeoutError("private endpoint")
    monkeypatch.setattr("persona_agent.model_gateway.urlopen",stub)
    with pytest.raises(StructuredModelFailure) as err:
        OllamaChatGateway("fixture").generate_structured(
            [ModelMessage("user","fixture")],schema={"type":"object"},max_tokens=2048)
    assert err.value.code==ModelGatewayFailureCode.TRANSPORT_FAILURE
    assert "private" not in str(err.value) and len(seen)==1


@pytest.mark.parametrize("case",["valid","empty","alias","quote","schema","limit"])
def test_real_leased_path_resolves_before_commit_and_rejects_without_watermark(
    dsn,monkeypatch,case,
):
    import psycopg
    from test_phase2_cognition import seed,turns,call,platform,claim,cancel_pending
    from persona_agent.cognitive_engine import schedule_cognition,run_cognition
    user,instance,_=seed(dsn)
    conv=uuid4()
    history=turns(dsn,user,instance,conv,4)
    call(dsn,schedule_cognition,platform(user),conv,instance,1)
    lease=claim(dsn)
    seen=[]
    with psycopg.connect(dsn,autocommit=True) as conn:
        def stub(req,timeout):
            assert conn.info.transaction_status==psycopg.pq.TransactionStatus.IDLE
            body=json.loads(req.data)
            seen.append(body)
            assert body["options"]["num_predict"]==2048
            assert body["format"]["$defs"]["CognitiveProposal"]["properties"][
                "source_turn_id"]["enum"]==["T1","T2","T3"]
            value={"proposals":[proposal()]}
            if case=="empty":
                value={"proposals":[]}
            elif case=="alias":
                value={"proposals":[proposal("E1")]}
            elif case=="quote":
                value={"proposals":[proposal(quote="invented evidence")]}
            elif case=="schema":
                value={"proposals":[dict(proposal(),expiry_days=7)]}
            return FakeHTTPResponse(json.dumps({
                "done_reason":"length" if case=="limit" else "stop",
                "message":{"content":json.dumps(value)}}).encode())
        monkeypatch.setattr("persona_agent.model_gateway.urlopen",stub)
        gateway=OllamaChatGateway("fixture")
        if case in ("valid","empty"):
            result=run_cognition(conn,lease,gateway)
            assert result.end_sequence==3
            assert result.reflection_count==int(case=="valid")
        else:
            codes={"alias":CognitiveFailureCode.UNKNOWN_ALIAS,
                   "quote":CognitiveFailureCode.QUOTE_MISMATCH,
                   "schema":CognitiveFailureCode.SCHEMA_VIOLATION,
                   "limit":ModelGatewayFailureCode.GENERATION_LIMIT}
            with pytest.raises((InvalidCognitiveProposal,StructuredModelFailure)) as err:
                run_cognition(conn,lease,gateway)
            assert err.value.code==codes[case]
        assert len(seen)==1
        assert conn.execute(
            "SELECT cognitive_watermark FROM conversations WHERE conversation_id=%s",
            (conv,)).fetchone()[0]==(3 if case in ("valid","empty") else 0)
        rows=conn.execute(
            "SELECT evidence_turn_id FROM cognitive_reflections WHERE operation_id=%s",
            (lease.operation_id,)).fetchall()
        assert rows==([(history[0].turn_id,)] if case=="valid" else [])
        status=conn.execute("SELECT status FROM operations WHERE operation_id=%s",
                            (lease.operation_id,)).fetchone()[0]
        assert status==("COMPLETED" if case in ("valid","empty") else "RETRY_WAIT")
    if case not in ("valid","empty"):
        cancel_pending(dsn,user,lease.operation_id)
