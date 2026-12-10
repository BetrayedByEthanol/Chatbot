"""Pure normalization and provider-boundary fixtures for F4a."""
import json

import pytest

from persona_agent.inference_usage import (
    InferenceUsage,normalize_ollama_usage,normalize_openai_usage,
)
from persona_agent.conversation_contracts import ModelMessage,ModelUnavailable
from persona_agent.model_gateway import OllamaChatGateway
from persona_agent.registered_model_gateway import OpenAIChatGateway
from io import BytesIO


class Response:
    def __init__(self,value):
        self.body=BytesIO(json.dumps(value).encode())
    def __enter__(self):
        return self
    def __exit__(self,*args):
        return False
    def read(self,n=-1):
        return self.body.read(n)


@pytest.mark.parametrize("bad",[None,True,-1,1.5,"12",2**31,{},[]])
def test_malformed_provider_counts_remain_unknown(bad):
    assert normalize_ollama_usage({"prompt_eval_count":bad,"eval_count":0})==InferenceUsage(output_tokens=0)
    assert normalize_openai_usage({"usage":{"prompt_tokens":bad,"completion_tokens":0}})==InferenceUsage(output_tokens=0)


def test_openai_subsets_are_not_extra_tokens():
    usage=normalize_openai_usage({"usage":{"prompt_tokens":100,"completion_tokens":60,
        "prompt_tokens_details":{"cached_tokens":30},
        "completion_tokens_details":{"reasoning_tokens":20},
        "total_tokens":999,"private_field":"ignored"}})
    assert usage==InferenceUsage(100,60,30,20)
    assert normalize_openai_usage({"usage":{"prompt_tokens":10,"completion_tokens":0,
        "prompt_tokens_details":{"cached_tokens":11},
        "completion_tokens_details":{"reasoning_tokens":1}}})==InferenceUsage(10,0)
    assert normalize_openai_usage({"usage":None})==InferenceUsage()
    with pytest.raises(ValueError):
        InferenceUsage(input_tokens=2,cached_input_tokens=3)
    with pytest.raises(ValueError):
        InferenceUsage(output_tokens=True)


@pytest.mark.parametrize("provider",["ollama","openai"])
@pytest.mark.parametrize("limited",[False,True])
def test_provider_usage_captured_even_when_result_rejected(monkeypatch,provider,limited):
    observations=[]
    if provider=="ollama":
        body={"message":{"content":"OK","thinking":"private reasoning"},
            "prompt_eval_count":12,"eval_count":5,"done_reason":"length" if limited else "stop"}
        gateway=OllamaChatGateway(model="fixture",max_output_tokens=16,usage_observer=observations.append,
            request_opener=lambda *a,**k:Response(body))
    else:
        body={"choices":[{"finish_reason":"length" if limited else "stop",
            "message":{"content":"OK"}}],"usage":{"prompt_tokens":12,"completion_tokens":5}}
        monkeypatch.setattr("persona_agent.registered_model_gateway.restricted_open",
            lambda *a,**k:Response(body))
        gateway=OpenAIChatGateway(model="fixture",api_key="synthetic-key",usage_observer=observations.append)
    messages=(ModelMessage("user","Synthetic check"),)
    if limited:
        with pytest.raises(ModelUnavailable):
            gateway.generate(messages)
    else:
        assert gateway.generate(messages).text=="OK"
    assert observations==[InferenceUsage(12,5)]
    assert "private" not in repr(observations)
