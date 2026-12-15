"""No-network model adapters: bounded inputs, exact origin, redacted failure."""
import json
from urllib.error import HTTPError
from io import BytesIO
from uuid import uuid4

import pytest

from persona_agent.conversation_contracts import ModelMessage,ModelUnavailable
from persona_agent.model_gateway import ModelGatewayFailureCode,StructuredModelFailure
from persona_agent.registered_model_gateway import (
    OpenAIChatGateway,NoRedirect,resolve_credential,_build_gateway,
)
from persona_agent.model_registry_contracts import CredentialRef
from test_p35_f3a_model_contracts import fixture_spec
from credential_fixture import provisioned_backend
from test_phase1_model_gateway import FakeHTTPResponse


def response(content="OK",finish="stop",**extra):
    return FakeHTTPResponse(json.dumps({"choices":[{"finish_reason":finish,
        "message":{"content":content,**extra}}]}).encode())


def test_openai_exact_origin_and_structured_request(monkeypatch):
    captured=[]
    def stub(req,*,timeout):
        captured.append((req,timeout,json.loads(req.data)))
        return response('{"ok":true}' if len(captured)==2 else "OK")
    monkeypatch.setattr("persona_agent.registered_model_gateway.restricted_open",stub)
    gateway=OpenAIChatGateway(model="configured-coder",api_key="test-key",max_output_tokens=64)
    messages=[ModelMessage("user","Synthetic fixture")]
    assert gateway.generate(messages).text=="OK"
    schema={"type":"object","properties":{"ok":{"type":"boolean"}},"required":["ok"],"additionalProperties":False}
    assert json.loads(gateway.generate_structured(messages,schema=schema,max_tokens=32).text)=={"ok":True}
    for req,timeout,body in captured:
        assert req.full_url=="https://api.openai.com/v1/chat/completions"
        assert req.get_header("Authorization")=="Bearer test-key"
        assert timeout==25 and body["store"] is False and body["stream"] is False
        assert "test-key" not in repr(body) and "tools" not in body
    assert captured[0][2]["max_completion_tokens"]==64
    assert captured[1][2]["max_completion_tokens"]==32
    assert captured[1][2]["response_format"]["json_schema"]["schema"]==schema
    assert captured[1][2]["response_format"]["json_schema"]["strict"] is True
    assert "test-key" not in repr(gateway)


@pytest.mark.parametrize("reply",[
    ("partial","length",{}),("refused","stop",{"refusal":"private"}),
    ("tool","tool_calls",{"tool_calls":[{}]}),("","stop",{}),
])
def test_reject_incomplete_or_unusable_provider_output(monkeypatch,reply):
    monkeypatch.setattr("persona_agent.registered_model_gateway.restricted_open",
                        lambda req,timeout:response(reply[0],reply[1],**reply[2]))
    with pytest.raises(ModelUnavailable):
        OpenAIChatGateway("configured","key").generate([ModelMessage("user","fixture")])


def test_secret_and_provider_body_not_in_error(monkeypatch):
    err=HTTPError("https://api.openai.com/v1/chat/completions",401,"secret-body",None,BytesIO(b"secret"))
    def fail(req,timeout):
        raise err
    monkeypatch.setattr("persona_agent.registered_model_gateway.restricted_open",fail)
    gateway=OpenAIChatGateway("configured","secret-key")
    with pytest.raises(ModelUnavailable) as failure:
        gateway.generate([ModelMessage("user","fixture")])
    assert str(failure.value)=="model gateway request failed (HTTP 401)"
    assert failure.value.__cause__ is None and failure.value.__suppress_context__
    assert NoRedirect().redirect_request(None,None,302,None,None,"https://other.invalid")==None


def test_limits_checked_before_transport_and_structured_length_failure(monkeypatch):
    calls=[]
    def stub(req,timeout):
        calls.append(req)
        return response('{"ok":true}',finish="length")
    monkeypatch.setattr("persona_agent.registered_model_gateway.restricted_open",stub)
    gateway=OpenAIChatGateway("configured","key",max_context_chars=512,max_output_tokens=32)
    with pytest.raises(ModelUnavailable):
        gateway.generate([ModelMessage("user","x"*513)])
    with pytest.raises(ModelUnavailable):
        gateway.generate_structured([ModelMessage("user","fixture")],schema={"type":"object"},max_tokens=33)
    assert not calls
    with pytest.raises(StructuredModelFailure) as failure:
        gateway.generate_structured([ModelMessage("user","fixture")],schema={"type":"object"},max_tokens=32)
    assert failure.value.code==ModelGatewayFailureCode.GENERATION_LIMIT


def test_credentials_scoped_and_registered_ollama_limits(monkeypatch):
    spec=fixture_spec()
    local,cloud=spec.providers
    primary,_,coder=spec.profiles
    uid,other=uuid4(),uuid4()
    ref=cloud.credential
    backend=provisioned_backend(uid,ref,"test-key")
    assert resolve_credential(uid,ref,backend=backend)=="test-key"
    with pytest.raises(ModelUnavailable):
        resolve_credential(other,ref,backend=backend)
    with pytest.raises(ModelUnavailable):
        resolve_credential(uid,CredentialRef(credential_id=uuid4()),backend=backend)
    requests=[]
    def stub(req,timeout):
        requests.append(json.loads(req.data))
        return FakeHTTPResponse(b'{"message":{"content":"OK"},"done_reason":"stop"}')
    monkeypatch.setattr("persona_agent.registered_model_gateway.restricted_open",stub)
    gateway=_build_gateway(uid,local,primary,probe=True)
    assert gateway.generate([ModelMessage("user","fixture")]).text=="OK"
    assert requests[0]["options"]["num_predict"]==128
    assert _build_gateway(uid,cloud,coder,backend=backend,probe=True).max_output_tokens==128
