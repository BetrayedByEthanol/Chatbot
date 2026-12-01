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
    turns=tuple({"turn_id":ident,"source_eligible":eligible and i!=1,
                 "input_text":f"Garden progress {ident}" if eligible and i!=1 else ""}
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


def proposal(ref="T1-S1"):
    return {"kind":"OBSERVATION","subject":"USER","content":"Progress was reported.",
            "evidence_ref":ref,"confidence":0.8}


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
    branches=defs["CognitiveProposal"]["anyOf"]
    assert len(branches)==3
    for branch in branches:
        props=branch["properties"]
        assert props["evidence_ref"]["enum"]==["T1-S1","T3-S1"]
        assert not {"source_turn_id","evidence_quote"}.intersection(props)
    assert "evidence_spans" not in evidence[1]
    assert request.spans["T1-S1"].quote==work.turns[0]["input_text"]
    with pytest.raises(TypeError):
        request.spans["T1-S1"]=None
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
    draft=CognitiveDraft.model_validate_json(resolve_draft(json.dumps(raw),request,work))
    assert draft.proposals[0].evidence_quote==work.turns[0]["input_text"]
    assert draft.proposals[0].source_turn_id==work.turns[0]["turn_id"]
    assert draft.proposals[0].content==p["content"]
    assert draft.patterns[0].supporting_episode_ids==tuple(
        ep.episode_id for ep in work.pattern_candidates[:2])
    assert draft.patterns[0].counter_episode_ids==(work.pattern_candidates[2].episode_id,)
    # Wire branch validation rejects metadata; canonical validation still
    # applies independently to the resolved claim.
    raw["proposals"][0]["expiry_days"]=7
    with pytest.raises(InvalidCognitiveProposal) as err:
        resolve_draft(json.dumps(raw),request,work)
    assert err.value.code==CognitiveFailureCode.TYPED_INTENTION_METADATA
    del raw["proposals"][0]["expiry_days"]
    raw["proposals"][0]["confidence"]=2
    from pydantic import ValidationError
    with pytest.raises(ValidationError):
        CognitiveDraft.model_validate_json(resolve_draft(json.dumps(raw),request,work))


@pytest.mark.parametrize("ref,code",[
    ("T4-S1",CognitiveFailureCode.UNKNOWN_SPAN),
    ("E1",CognitiveFailureCode.UNKNOWN_SPAN),
    ("H1",CognitiveFailureCode.UNKNOWN_SPAN),
    ("T2-S1",CognitiveFailureCode.UNKNOWN_SPAN),
    ("T1",CognitiveFailureCode.UNKNOWN_SPAN),
    ([],CognitiveFailureCode.UNKNOWN_SPAN),
])
def test_bad_alias_never_guessed(ref,code):
    work,messages=fixture()
    with pytest.raises(InvalidCognitiveProposal) as err:
        resolve_draft(json.dumps({"proposals":[proposal(ref)]}),
                      structured_request(work,messages),work)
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
        resolve_draft(text,request,work)
    assert err.value.code==code
    assert CognitiveDraft.model_validate_json(
        resolve_draft('{"proposals":[]}',request,work)).proposals==()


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


@pytest.mark.parametrize("case",["valid","empty","intention","alias","quote","schema","subject","limit","stale_lease"])
@pytest.mark.parametrize("variant",["H","I","J"])
def test_real_leased_path_resolves_before_commit_and_rejects_without_watermark(
    dsn,monkeypatch,case,variant,
):
    import psycopg
    from test_phase2_cognition import seed,turns,call,platform,claim,cancel_pending
    from persona_agent.cognitive_engine import schedule_cognition,run_cognition
    from persona_agent.operation_contracts import StaleOperation
    from persona_agent.operation_control import reap_stale_operations
    if variant in ("I","J"):
        # Exercise candidates through the real leased worker without
        # changing the production default until behavioral evaluation.
        monkeypatch.setattr("persona_agent.cognitive_engine.structured_request",
                            lambda work,messages: structured_request(work,messages,guidance_variant=variant))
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
            from persona_agent.cognitive_wire import H_GUIDANCE,I_GUIDANCE,J_GUIDANCE
            assert {"H":H_GUIDANCE,"I":I_GUIDANCE,"J":J_GUIDANCE}[variant] in body["messages"][0]["content"]
            assert body["format"]["$defs"]["CognitiveProposal"]["anyOf"][0]["properties"][
                "evidence_ref"]["enum"]==["T1-S1","T2-S1","T3-S1"]
            evidence=json.loads(body["messages"][-1]["content"])
            if variant in ("I","J"):
                assert evidence["current_claim_evidence"]["spans"][0]["text"]==evidence["conversation_context_only"][0]["user"]
            else:
                assert evidence[0]["evidence_spans"][0]["text"]==evidence[0]["user"]
            value={"proposals":[proposal()]}
            if case=="empty":
                value={"proposals":[]}
            elif case=="alias":
                value={"proposals":[proposal("E1")]}
            elif case=="quote":
                value={"proposals":[dict(proposal(),evidence_quote="invented evidence")]}
            elif case=="schema":
                value={"proposals":[dict(proposal(),expiry_days=7)]}
            elif case=="subject":
                value={"proposals":[dict(proposal(),kind="SELF_EVALUATION")]}
            elif case=="intention":
                value={"proposals":[dict(proposal(),kind="INTENTION",subject="PERSONA",
                                         trigger_text="garden discussion",expiry_days=7)]}
                if variant in ("I","J"):
                    value["proposals"][0]["persona_followup"]=value["proposals"][0].pop("content")
            elif case=="stale_lease":
                conn.execute("UPDATE operations SET lease_until=clock_timestamp()-interval '1 second' WHERE operation_id=%s",
                             (lease.operation_id,))
            return FakeHTTPResponse(json.dumps({
                "done_reason":"length" if case=="limit" else "stop",
                "message":{"content":json.dumps(value)}}).encode())
        monkeypatch.setattr("persona_agent.model_gateway.urlopen",stub)
        gateway=OllamaChatGateway("fixture")
        success=case in ("valid","empty","intention")
        if success:
            result=run_cognition(conn,lease,gateway)
            assert result.end_sequence==3
            assert result.reflection_count==int(case!="empty")
            assert result.intention_count==int(case=="intention")
        elif case=="stale_lease":
            with pytest.raises(StaleOperation):
                run_cognition(conn,lease,gateway)
        else:
            codes={"alias":CognitiveFailureCode.UNKNOWN_SPAN,
                   "quote":CognitiveFailureCode.SCHEMA_VIOLATION,
                   "schema":CognitiveFailureCode.TYPED_INTENTION_METADATA,
                   "subject":CognitiveFailureCode.TYPED_SUBJECT_OR_KIND,
                   "limit":ModelGatewayFailureCode.GENERATION_LIMIT}
            with pytest.raises((InvalidCognitiveProposal,StructuredModelFailure)) as err:
                run_cognition(conn,lease,gateway)
            assert err.value.code==codes[case]
        assert len(seen)==1
        assert conn.execute(
            "SELECT cognitive_watermark FROM conversations WHERE conversation_id=%s",
            (conv,)).fetchone()[0]==(3 if success else 0)
        rows=conn.execute(
            "SELECT evidence_turn_id,evidence_quote FROM cognitive_reflections WHERE operation_id=%s",
            (lease.operation_id,)).fetchall()
        input_data=json.loads(seen[0]["messages"][-1]["content"])
        context=input_data["conversation_context_only"] if variant in ("I","J") else input_data
        assert rows==([(history[0].turn_id,context[0]["user"])]
                      if case in ("valid","intention") else [])
        status=conn.execute("SELECT status FROM operations WHERE operation_id=%s",
                            (lease.operation_id,)).fetchone()[0]
        if case!="stale_lease":
            assert status==("COMPLETED" if success else "RETRY_WAIT")
    if case=="stale_lease":
        assert call(dsn,reap_stale_operations,limit=100)>=1
    if not success:
        cancel_pending(dsn,user,lease.operation_id)



@pytest.mark.parametrize("text",[
    "", " \n\t ", "  Café. Übermorgen! ¿Qué tal?  ",
    "日本語。 次の文！\n👩🏽‍💻 e\u0301",
    "x"*12000, ("a. "*4000), ("Z"*399+" ")*30,
])
def test_span_offsets_bounds_and_complete_nonwhitespace_coverage(text):
    from persona_agent.cognitive_wire import evidence_spans,MAX_SPANS_PER_TURN
    spans=evidence_spans(text)
    covered=set()
    for a,b,quote in spans:
        assert 0<=a<b<=len(text)
        assert quote==text[a:b] and quote.strip()==quote and 1<=len(quote)<=400
        covered.update(range(a,b))
    assert all(ch.isspace() or i in covered for i,ch in enumerate(text))
    assert len(spans)<=MAX_SPANS_PER_TURN
    assert len(spans)==len(set(spans))


def test_short_span_catalog_matches_measured_segmentation():
    from persona_agent.cognitive_wire import evidence_spans
    assert evidence_spans("  Café. Next! ")==(
        (2,13,"Café. Next!"),(2,7,"Café."),(8,13,"Next!"))
    assert evidence_spans("Hi there.")==((0,9,"Hi there."),)


@pytest.mark.parametrize("fields,code",[
    ({"kind":"INTENTION","subject":"USER","trigger_text":"x","expiry_days":1},
     CognitiveFailureCode.TYPED_SUBJECT_OR_KIND),
    ({"kind":"SELF_EVALUATION","subject":"CONVERSATION"},
     CognitiveFailureCode.TYPED_SUBJECT_OR_KIND),
    ({"kind":"INTENTION","subject":"PERSONA"},
     CognitiveFailureCode.TYPED_INTENTION_METADATA),
    ({"kind":"INTENTION","subject":"PERSONA","trigger_text":" ","expiry_days":1},
     CognitiveFailureCode.TYPED_INTENTION_METADATA),
    ({"kind":"INTENTION","subject":"PERSONA","trigger_text":"x","expiry_days":True},
     CognitiveFailureCode.TYPED_INTENTION_METADATA),
    ({"kind":"INTENTION","subject":"PERSONA","trigger_text":"x","expiry_days":31},
     CognitiveFailureCode.TYPED_INTENTION_METADATA),
    ({"trigger_text":None},CognitiveFailureCode.TYPED_INTENTION_METADATA),
    ({"source_turn_id":"T1"},CognitiveFailureCode.SCHEMA_VIOLATION),
    ({"additional_evidence":[]},CognitiveFailureCode.SCHEMA_VIOLATION),
])
def test_wire_rejects_bad_branches_even_if_provider_ignores_schema(fields,code):
    work,messages=fixture()
    with pytest.raises(InvalidCognitiveProposal) as err:
        resolve_draft(json.dumps({"proposals":[dict(proposal(),**fields)]}),
                      structured_request(work,messages),work)
    assert err.value.code==code


def test_span_resolver_rechecks_snapshot_and_never_uses_another_turn():
    from dataclasses import replace
    work,messages=fixture()
    request=structured_request(work,messages)
    raw=json.dumps({"proposals":[proposal()]})
    for change,code in [
        ({"source_eligible":False},CognitiveFailureCode.INELIGIBLE_SOURCE),
        ({"input_text":"different source"},CognitiveFailureCode.INVALID_SPAN_MAPPING),
    ]:
        changed=replace(work,turns=(dict(work.turns[0],**change),*work.turns[1:]))
        with pytest.raises(InvalidCognitiveProposal) as err:
            resolve_draft(raw,request,changed)
        assert err.value.code==code


def test_empty_eligible_text_has_no_spans():
    from dataclasses import replace
    work,messages=fixture(historical=False)
    work=replace(work,turns=tuple(dict(row,input_text=" \n ") for row in work.turns))
    evidence=json.loads(messages[-1].content)
    for row in evidence:
        row["user"]=" \n "
    request=structured_request(work,(*messages[:-1],ModelMessage("user",json.dumps(evidence))))
    assert not request.spans
    assert request.schema["properties"]["proposals"]["maxItems"]==0


def test_structured_prompt_matches_benchmarked_g_greeting():
    # This imports the database-backed engine, unlike the pure wire tests.
    # The dependency-free CI pass deliberately uninstalls Psycopg.
    pytest.importorskip("psycopg")
    import hashlib
    from dataclasses import replace
    from persona_agent.cognitive_engine import _messages
    work,_=fixture(historical=False)
    pairs=(("Hi there.","Hello!"),("Good evening.","Good evening. How can I help?"),
           ("Thanks, bye.","See you."))
    work=replace(work,turns=tuple(dict(row,sequence=n,source_eligible=True,
                    input_text=user,response_text=assistant,delivery_status="DELIVERED")
                    for n,(row,(user,assistant)) in enumerate(zip(work.turns,pairs),1)))
    request=structured_request(work,_messages(work,span_wire=True),guidance_variant="G")
    assert hashlib.sha256(request.messages[0].content.encode()).hexdigest()=="54dfc88f7d44f37662130ad410bf8aec8d4b8bbd87ba46f1f79491be122146a8"
    h=structured_request(work,_messages(work,span_wire=True),guidance_variant="H")
    assert hashlib.sha256(h.messages[0].content.encode()).hexdigest()=="10560588287174b705c38242643f2444f5f2c6b95d06e35ba16b538b343ce852"
    i=structured_request(work,_messages(work,span_wire=True),guidance_variant="I")
    assert hashlib.sha256(i.messages[0].content.encode()).hexdigest()=="56c9921c2ef1a5ca84607476745d88463a31554af7901d8b4e0c9f41c11041ab"
    assert "Each proposal has these fields: kind, subject, temporal_scope, content," not in i.messages[0].content
    assert "persona_followup for INTENTION" in i.messages[0].content
    legacy=_messages(work)[0].content
    assert "evidence_quote" in legacy and "must be JSON null" in legacy
    assert "evidence_ref" not in legacy


@pytest.mark.parametrize("eligible,historical", [(True,True),(True,False),(False,True),(False,False)])
def test_grounding_candidate_changes_only_system_guidance(eligible,historical):
    from persona_agent.cognitive_wire import G_GUIDANCE,H_GUIDANCE
    work,messages=fixture(eligible=eligible,historical=historical)
    control=structured_request(work,messages,guidance_variant="G")
    candidate=structured_request(work,messages)
    assert candidate.messages[0].content==control.messages[0].content.replace(G_GUIDANCE,H_GUIDANCE)
    assert candidate.messages[0].content!=control.messages[0].content
    assert H_GUIDANCE.startswith(G_GUIDANCE.rsplit("\n",1)[0]+"\n")
    assert candidate.messages[1:]==control.messages[1:]
    assert candidate.schema==control.schema
    assert candidate.spans==control.spans
    assert candidate.turns==control.turns and candidate.eligible_turns==control.eligible_turns
    assert candidate.episodes==control.episodes
    raw=json.dumps({"proposals":[proposal()] if eligible else [],
                    "patterns":[{"topic":"garden","hypothesis":"Tentative tendency",
                    "supporting_episode_ids":["E1","E2"],"counter_episode_ids":["E3"]}] if historical else []})
    assert resolve_draft(raw,candidate,work)==resolve_draft(raw,control,work)
    # This tests the representation, not whether any generated claim is grounded.


def test_grounding_candidate_rejects_unknown_guidance_variant():
    work,messages=fixture()
    with pytest.raises(ValueError,match="unknown cognitive guidance variant"):
        structured_request(work,messages,guidance_variant="unknown")


@pytest.mark.parametrize("eligible,historical", [(True,True),(True,False),(False,True),(False,False)])
def test_scoped_i_separates_same_evidence_and_preserves_canonical_bounds(eligible,historical):
    work,messages=fixture(eligible=eligible,historical=historical)
    control=structured_request(work,messages,guidance_variant="H")
    scoped=structured_request(work,messages,guidance_variant="I")
    assert scoped.guidance_variant=="I"
    assert scoped.spans==control.spans
    assert scoped.turns==control.turns and scoped.eligible_turns==control.eligible_turns
    assert scoped.episodes==control.episodes
    data=json.loads(scoped.messages[-1].content)
    assert set(data)=={"conversation_context_only","current_claim_evidence"}
    context=data["conversation_context_only"]
    catalog=data["current_claim_evidence"]
    assert catalog["speaker"]=="USER" and catalog["allowed_output"]=="proposals"
    assert catalog["spans"]==[
        {"evidence_ref":ref,"turn_id":span.turn_alias,"text":span.quote}
        for ref,span in scoped.spans.items()]
    for row in context:
        assert "evidence_spans" not in row
        if row["turn_id"] not in scoped.eligible_turns:
            assert row["user"]=="" and row["assistant"] is None
    if historical:
        history=json.loads(scoped.messages[-2].content)
        assert history.pop("evidence_scope")=="patterns_only"
        assert history==json.loads(control.messages[-2].content)
    else:
        assert len(scoped.messages)==2
    assert scoped.schema["properties"]==control.schema["properties"]
    assert scoped.schema["$defs"]["PatternProposal"]==control.schema["$defs"]["PatternProposal"]
    old_branches=control.schema["$defs"]["CognitiveProposal"]["anyOf"]
    new_branches=scoped.schema["$defs"]["CognitiveProposal"]["anyOf"]
    assert len(new_branches)==len(old_branches)==3
    for old,new,field in zip(old_branches,new_branches,
                             ("content","persona_followup","persona_assessment"),strict=True):
        props=new["properties"]
        assert list(props)[:3]==["evidence_ref","subject","kind"]
        assert new["required"][:3]==["evidence_ref","subject","kind"]
        assert new["additionalProperties"] is False
        assert set(props)==(set(old["properties"])-{"content"})|{field}
        assert set(new["required"])==(set(old["required"])-{"content"})|{field}
        for key in ("evidence_ref","subject","kind"):
            assert props[key].get("enum")==old["properties"][key].get("enum")
        assert props[field]["minLength"]==1 and props[field]["maxLength"]==600
    if not eligible:
        assert scoped.schema["properties"]["proposals"]["maxItems"]==0


def test_scoped_i_retains_eligible_context_but_never_exposes_omitted_text():
    work,messages=fixture()
    context=json.loads(messages[-1].content)
    context[0]["assistant"]="Eligible context response"
    context[0]["experience_attention"]="USER_MARKED_IMPORTANT"
    context[1]["user"]="withdrawn user text"
    context[1]["assistant"]="withdrawn assistant text"
    request=structured_request(work,(*messages[:-1],ModelMessage("user",json.dumps(context))),
                               guidance_variant="I")
    serialized=request.messages[-1].content
    assert "withdrawn" not in serialized
    data=json.loads(serialized)
    assert data["conversation_context_only"][0]["assistant"]=="Eligible context response"
    assert data["conversation_context_only"][0]["experience_attention"]=="USER_MARKED_IMPORTANT"
    assert all(p["text"]!="Eligible context response" for p in data["current_claim_evidence"]["spans"])


@pytest.mark.parametrize("kind,subject,field", [
    ("OBSERVATION","USER","content"),("HYPOTHESIS","USER","content"),
    ("CONCLUSION","CONVERSATION","content"),("QUESTION","CONVERSATION","content"),
    ("SELF_EVALUATION","PERSONA","persona_assessment"),
    ("INTENTION","PERSONA","persona_followup"),("INTENTION","CONVERSATION","persona_followup"),
])
def test_scoped_i_restores_exact_canonical_proposal(kind,subject,field):
    work,messages=fixture()
    control=structured_request(work,messages,guidance_variant="H")
    scoped=structured_request(work,messages,guidance_variant="I")
    p=dict(proposal(),kind=kind,subject=subject)
    if kind=="INTENTION":
        p.update(trigger_text="garden discussion",expiry_days=7)
    q=dict(p)
    q[field]=q.pop("content")
    raw={"proposals":[p],"patterns":[{"topic":"garden","hypothesis":"Tentative tendency",
         "supporting_episode_ids":["E1","E2"],"counter_episode_ids":["E3"]}]}
    expected=CognitiveDraft.model_validate_json(resolve_draft(json.dumps(raw),control,work))
    raw["proposals"]=[q]
    actual=CognitiveDraft.model_validate_json(resolve_draft(json.dumps(raw),scoped,work))
    assert actual==expected
    assert actual.proposals[0].evidence_quote==work.turns[0]["input_text"]


@pytest.mark.parametrize("mutation,code",[
    ("legacy_content",CognitiveFailureCode.SCHEMA_VIOLATION),
    ("mixed_fields",CognitiveFailureCode.SCHEMA_VIOLATION),
    ("wrong_actor_field",CognitiveFailureCode.SCHEMA_VIOLATION),
    ("user_subject",CognitiveFailureCode.TYPED_SUBJECT_OR_KIND),
    ("episode_ref",CognitiveFailureCode.UNKNOWN_SPAN),
    ("omitted_ref",CognitiveFailureCode.UNKNOWN_SPAN),
    ("invalid_expiry",CognitiveFailureCode.TYPED_INTENTION_METADATA),
])
@pytest.mark.parametrize("variant",["I","J"])
def test_scoped_i_rejects_mixed_wire_and_ineligible_evidence(mutation,code,variant):
    work,messages=fixture()
    request=structured_request(work,messages,guidance_variant=variant)
    p=dict(proposal(),kind="INTENTION",subject="PERSONA",trigger_text="garden discussion",expiry_days=7)
    p["persona_followup"]=p.pop("content")
    if mutation=="legacy_content":
        p["content"]=p.pop("persona_followup")
    elif mutation=="mixed_fields":
        p["content"]="extra"
    elif mutation=="wrong_actor_field":
        p["persona_assessment"]=p.pop("persona_followup")
    elif mutation=="user_subject":
        p["subject"]="USER"
    elif mutation=="episode_ref":
        p["evidence_ref"]="E1"
    elif mutation=="omitted_ref":
        p["evidence_ref"]="T2-S1"
    else:
        p["expiry_days"]=True
    with pytest.raises(InvalidCognitiveProposal) as err:
        resolve_draft(json.dumps({"proposals":[p]}),request,work)
    assert err.value.code==code


def test_scoped_i_still_checks_snapshot_and_supports_historical_only_draft():
    from dataclasses import replace
    work,messages=fixture()
    request=structured_request(work,messages,guidance_variant="I")
    changed=replace(work,turns=(dict(work.turns[0],source_eligible=False),*work.turns[1:]))
    with pytest.raises(InvalidCognitiveProposal) as err:
        resolve_draft(json.dumps({"proposals":[proposal()]}),request,changed)
    assert err.value.code==CognitiveFailureCode.INELIGIBLE_SOURCE
    work,messages=fixture(eligible=False)
    request=structured_request(work,messages,guidance_variant="I")
    raw={"proposals":[],"patterns":[{"topic":"garden","hypothesis":"Tentative tendency",
                                    "supporting_episode_ids":["E1","E2"]}]}
    draft=CognitiveDraft.model_validate_json(resolve_draft(json.dumps(raw),request,work))
    assert not draft.proposals and len(draft.patterns)==1


@pytest.mark.parametrize("eligible,historical", [(True,True),(True,False),(False,True),(False,False)])
def test_selectivity_j_changes_only_i_guidance(eligible,historical):
    from persona_agent.cognitive_wire import I_GUIDANCE,J_GUIDANCE
    work,messages=fixture(eligible=eligible,historical=historical)
    control=structured_request(work,messages,guidance_variant="I")
    candidate=structured_request(work,messages,guidance_variant="J")
    assert candidate.guidance_variant=="J"
    assert candidate.messages[0].content==control.messages[0].content.replace(I_GUIDANCE,J_GUIDANCE)
    assert candidate.messages[0].content!=control.messages[0].content
    assert json.dumps(candidate.schema)==json.dumps(control.schema)
    assert candidate.messages[1:]==control.messages[1:]
    assert candidate.spans==control.spans
    assert candidate.turns==control.turns and candidate.eligible_turns==control.eligible_turns
    assert candidate.episodes==control.episodes
    # Keep the independent historical guidance, all schema bounds and the
    # existing empty draft semantics. This is not a behavior-quality test.
    history_line=next(line for line in I_GUIDANCE.splitlines()
                      if line.startswith("Assess historical patterns separately"))
    assert history_line in J_GUIDANCE
    raw={"proposals":[],"patterns":[{"topic":"garden","hypothesis":"Tentative tendency",
         "supporting_episode_ids":["E1","E2"],"counter_episode_ids":["E3"]}] if historical else []}
    assert resolve_draft(json.dumps(raw),candidate,work)==resolve_draft(json.dumps(raw),control,work)
    assert CognitiveDraft.model_validate_json(
        resolve_draft('{"proposals":[]}',candidate,work)).proposals==()


@pytest.mark.parametrize("kind,subject,field", [
    ("OBSERVATION","USER","content"),("HYPOTHESIS","USER","content"),
    ("CONCLUSION","CONVERSATION","content"),("QUESTION","CONVERSATION","content"),
    ("SELF_EVALUATION","PERSONA","persona_assessment"),
    ("INTENTION","PERSONA","persona_followup"),("INTENTION","CONVERSATION","persona_followup"),
])
def test_selectivity_j_canonical_projection_identical_to_i(kind,subject,field):
    work,messages=fixture()
    control=structured_request(work,messages,guidance_variant="I")
    candidate=structured_request(work,messages,guidance_variant="J")
    p=dict(proposal(),kind=kind,subject=subject)
    if kind=="INTENTION":
        p.update(trigger_text="garden discussion",expiry_days=7)
    p[field]=p.pop("content")
    raw=json.dumps({"proposals":[p]})
    assert resolve_draft(raw,candidate,work)==resolve_draft(raw,control,work)
    draft=CognitiveDraft.model_validate_json(resolve_draft(raw,candidate,work))
    assert draft.proposals[0].content==p[field]
    assert draft.proposals[0].evidence_quote==work.turns[0]["input_text"]


def test_selectivity_j_does_not_impose_new_proposal_quota_or_heuristic_filter():
    work,messages=fixture()
    request=structured_request(work,messages,guidance_variant="J")
    assert request.schema["properties"]["proposals"]["maxItems"]==5
    raw={"proposals":[dict(proposal(),content=f"Distinct fixture interpretation {i}")
                      for i in range(5)]}
    draft=CognitiveDraft.model_validate_json(resolve_draft(json.dumps(raw),request,work))
    assert len(draft.proposals)==5
