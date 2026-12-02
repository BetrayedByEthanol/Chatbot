"""MVP-01B: Ollama structured interpretation uses only one network call."""
import json
from io import BytesIO

import pytest

from persona_agent.conversation_contracts import ModelMessage,ModelUnavailable
from persona_agent.model_gateway import OllamaChatGateway


class FakeResponse:
    def __init__(self,payload):
        self.raw=BytesIO(payload)
    def __enter__(self):
        return self
    def __exit__(self,*args):
        return False
    def read(self,n=-1):
        return self.raw.read(n)


def _stub(monkeypatch,output):
    requests=[]
    def urlopen(req,timeout):
        requests.append(json.loads(req.data))
        return FakeResponse(json.dumps({
            "message":{"role":"assistant","content":output},
        }).encode())
    monkeypatch.setattr("persona_agent.model_gateway.urlopen",urlopen)
    return requests


def test_single_call_structured_response_preserves_spoken_text(monkeypatch):
    reply = {
        "reply":"That sounds worth exploring.",
        "intent":{
            "kind":"OBJECTIVE",
            "evidence_quote":"Maybe I should run regularly.",
            "confidence":.88,
            "reference":"NONE",
        },
    }
    calls=_stub(monkeypatch,json.dumps(reply))
    result=OllamaChatGateway(model="small").generate_interpreted([
        ModelMessage("system","Persona identity is persistent."),
        ModelMessage("user","Maybe I should run regularly."),
    ])
    assert len(calls)==1
    assert calls[0]["format"]=="json"
    assert calls[0]["stream"] is False
    assert len(calls[0]["messages"])==3
    assert result.text=="That sounds worth exploring."
    assert result.intent_candidate.kind=="OBJECTIVE"
    assert result.intent_candidate.evidence_quote=="Maybe I should run regularly."
    assert "confidence" not in result.text


def test_nonreferential_objective_prompt_requires_none_not_null(monkeypatch):
    """Regression: instructions must not lead the model to send reference:null."""
    evidence="Maybe I should run regularly."
    calls=_stub(monkeypatch,json.dumps({
        "reply":"That sounds doable.",
        "intent":{
            "kind":"OBJECTIVE",
            "evidence_quote":evidence,
            "confidence":0.9,
            "reference":"NONE",
        },
    }))
    result=OllamaChatGateway(model="small").generate_interpreted([
        ModelMessage("user",evidence),
    ])
    assert len(calls)==1
    prompt=calls[0]["messages"][0]["content"]
    assert "otherwise set 'reference' to the string 'NONE' (never null)" in prompt
    assert "Set 'intent' to null ONLY when" in prompt
    assert result.text=="That sounds doable."
    assert result.intent_candidate is not None
    assert result.intent_candidate.kind=="OBJECTIVE"
    assert result.intent_candidate.reference=="NONE"


def test_absent_intent_uses_null_envelope_not_null_reference(monkeypatch):
    calls=_stub(monkeypatch,json.dumps({
        "reply":"Hello!",
        "intent":None,
    }))
    result=OllamaChatGateway(model="small").generate_interpreted([
        ModelMessage("user","Hello!"),
    ])
    assert len(calls)==1
    assert result.text=="Hello!"
    assert result.intent_candidate is None


def test_malformed_optional_model_intent_does_not_cancel_valid_reply(monkeypatch):
    calls=_stub(monkeypatch,json.dumps({
        "reply":"Ordinary reply.",
        "intent":{
            "kind":"AUTHORIZE_TOOL",
            "evidence_quote":"fake",
            "confidence":1.0,
            "reference":"PRIOR_OBJECTIVE",
        },
    }))
    response=OllamaChatGateway(model="tiny").generate_interpreted([
        ModelMessage("user","Maybe we should revise that.")
    ])
    assert len(calls)==1
    assert response.text=="Ordinary reply."
    assert response.intent_candidate is None


def test_plain_text_fallback_does_not_require_second_request(monkeypatch):
    calls=_stub(monkeypatch,"We could discuss an easier routine.")
    response=OllamaChatGateway(model="tiny").generate_interpreted([
        ModelMessage("user","I wish exercise were easier.")
    ])
    assert len(calls)==1
    assert response.text=="We could discuss an easier routine."
    assert response.intent_candidate is None


@pytest.mark.parametrize("raw,reply", [
    ('"A short natural answer."',"A short natural answer."),
    ('{"response":"Another natural answer.","intent":null}',"Another natural answer."),
])
def test_single_pass_small_model_reply_aliases(monkeypatch,raw,reply):
    calls=_stub(monkeypatch,raw)
    result=OllamaChatGateway(model="tiny").generate_interpreted([
        ModelMessage("user","That sounds manageable."),
    ])
    assert len(calls)==1
    assert result.text==reply
    assert result.intent_candidate is None


@pytest.mark.parametrize("raw",[
    "{}",
    "[]",
    '{"reply":"","intent":null}',
    "{ malformed json",
])
def test_invalid_response_fails_without_forging_a_reply(monkeypatch,raw):
    calls=_stub(monkeypatch,raw)
    with pytest.raises(ModelUnavailable):
        OllamaChatGateway(model="tiny").generate_interpreted([
            ModelMessage("user","Maybe I should jog.")
        ])
    assert len(calls)==1

@pytest.mark.parametrize("metadata,expected",[
    ({"evidence_quote":"I want to learn Portuguese.","confidence":0.92},True),
    ({"evidence_quote":"I want to learn Portuguese.","confidence":0.92,"approved":True},False),
    ({"evidence_quote":"I want to learn Portuguese.","confidence":"0.92"},False),
    (None,False),
])
def test_optional_goal_suggestion_single_call(monkeypatch,metadata,expected):
    msg="I want to learn Portuguese."
    calls=_stub(monkeypatch,json.dumps({
        "reply":"That could be interesting.","intent":None,"goal_suggestion":metadata,
    }))
    result=OllamaChatGateway(model="small").generate_with_goal_suggestion([ModelMessage("user",msg)])
    assert len(calls)==1 and calls[0]["format"]=="json"
    assert result.text=="That could be interesting."
    assert (result.goal_suggestion is not None)==expected
    assert "goal_suggestion" in calls[0]["messages"][0]["content"]


def test_legacy_interpretation_ignores_unsolicited_goal_metadata(monkeypatch):
    calls=_stub(monkeypatch,json.dumps({"reply":"Normal reply.","intent":None,
        "goal_suggestion":{"evidence_quote":"I want to learn Portuguese.","confidence":0.92}}))
    result=OllamaChatGateway(model="small").generate_interpreted([
        ModelMessage("user","I want to learn Portuguese.")])
    assert len(calls)==1 and result.goal_suggestion is None
    assert "goal_suggestion" not in calls[0]["messages"][0]["content"]

@pytest.mark.parametrize("metadata,expected",[
    ({"outcome":"Keep a consistent study routine","evidence_quote":"I missed study sessions."},True),
    ({"outcome":"Keep a consistent study routine","evidence_quote":"I missed study sessions.",
      "approved":True},False),
    ({"outcome":"Keep a consistent study routine","evidence_quote":None},False),
    (None,False),
])
def test_optional_cognitive_suggestion_preserves_reply_in_one_call(monkeypatch,metadata,expected):
    calls=_stub(monkeypatch,json.dumps({
        "reply":"That sounds frustrating.","intent":None,"cognitive_goal":metadata,
    }))
    result=OllamaChatGateway(model="small").generate_with_cognitive_goal_suggestion([
        ModelMessage("system","Optional evidence: I missed study sessions."),
        ModelMessage("user","I still miss study sessions."),
    ])
    assert len(calls)==1 and calls[0]["format"]=="json"
    assert result.text=="That sounds frustrating."
    assert (result.cognitive_goal_draft is not None)==expected
    assert result.goal_suggestion is None
    assert "cognitive_goal" in calls[0]["messages"][0]["content"]


def test_legacy_interpretation_ignores_unsolicited_cognitive_goal(monkeypatch):
    calls=_stub(monkeypatch,json.dumps({"reply":"Normal reply.","intent":None,
        "cognitive_goal":{"outcome":"Keep a consistent study routine","evidence_quote":"I missed study sessions."}}))
    result=OllamaChatGateway(model="small").generate_interpreted([
        ModelMessage("user","I still miss study sessions.")])
    assert len(calls)==1 and result.cognitive_goal_draft is None
    assert "cognitive_goal" not in calls[0]["messages"][0]["content"]
