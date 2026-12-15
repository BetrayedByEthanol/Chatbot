"""Restricted transports for F3 registered models.

The OpenAI adapter uses Chat Completions, text/object schema only, store=false.
No tools, arbitrary origins, environment proxies, redirects, raw usage storage or
automatic transport retries. Existing owner validation is still required.
"""
import json
from dataclasses import dataclass,field,replace
from http.client import HTTPException
from typing import Sequence
from urllib.error import URLError
from urllib.request import HTTPRedirectHandler,ProxyHandler,Request,build_opener
from uuid import UUID

from .conversation_contracts import ModelMessage,ModelReply,ModelUnavailable
from .inference_usage import UsageObserver,normalize_openai_usage
from .model_gateway import OllamaChatGateway,ModelGatewayFailureCode,StructuredModelFailure,_request_failure_message
from .model_registry_contracts import (
    CredentialRef,ProviderKind,ProviderConfig,ModelProfile,OPENAI_ENDPOINT,
)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,req,fp,code,msg,headers,newurl):
        return None


def restricted_open(request,*,timeout):
    # Explicitly ignore HTTP(S)_PROXY and do not forward authorization to
    # any redirect destination. Default HTTPSHandler verifies TLS.
    return build_opener(ProxyHandler({}),NoRedirect()).open(request,timeout=timeout)


def credential_environment_name(user_id:UUID,ref:CredentialRef)->str:
    if type(user_id) is not UUID or type(ref) is not CredentialRef:
        raise ValueError("invalid credential reference")
    return "PERSONA_MODEL_KEY_"+user_id.hex.upper()+"_"+ref.credential_id.hex.upper()


def resolve_credential(user_id,ref,*,env=None,backend=None):
    """Resolve each invocation; selected protected backend never falls back.

    An explicitly injected backend is a trusted internal verification seam,
    not a browser/provider/configuration parameter.
    """
    from .credential_backend import configured_backend,CredentialUnavailable,valid_secret
    try:
        value=(backend if backend is not None else configured_backend(env)).resolve(user_id,ref)
        if not valid_secret(value):
            raise CredentialUnavailable("model credential unavailable")
        return value
    except Exception:
        raise ModelUnavailable("model credential unavailable") from None


@dataclass(frozen=True)
class OpenAIChatGateway:
    model: str
    api_key: str = field(repr=False,compare=False)
    timeout_seconds: int = 25
    max_context_chars: int = 12000
    max_output_tokens: int = 1024
    max_response_chars: int = 12000
    usage_observer: UsageObserver | None = field(default=None,repr=False,compare=False)

    def __post_init__(self):
        # Validate even when this adapter is used directly in a fake test.
        from .model_registry_contracts import ModelName
        from pydantic import TypeAdapter,ValidationError
        try:
            TypeAdapter(ModelName).validate_python(self.model)
        except ValidationError:
            raise ValueError("invalid model identifier") from None
        if (type(self.api_key) is not str or not 1<=len(self.api_key)<=512
            or not self.api_key.isascii() or any(not 33<=ord(ch)<=126 for ch in self.api_key)):
            raise ValueError("invalid model credential")
        if self.usage_observer is not None and not callable(self.usage_observer):
            raise TypeError("usage_observer must be callable")
        for value,lower,upper in ((self.timeout_seconds,1,300),(self.max_context_chars,512,1_000_000),
                                  (self.max_output_tokens,1,8192),(self.max_response_chars,1,12000)):
            if type(value) is not int or not lower<=value<=upper:
                raise ValueError("invalid model gateway limits")

    def _chat(self,messages:Sequence[ModelMessage],*,schema=None,max_tokens=None)->str:
        structured=schema is not None
        def failure(code,message):
            return StructuredModelFailure(code,message) if structured else ModelUnavailable(message)
        if (not messages or len(messages)>256 or any(m.role not in ("system","user","assistant")
                or type(m.content) is not str for m in messages)):
            raise ValueError("invalid model messages")
        if sum(len(m.content) for m in messages)>self.max_context_chars:
            raise failure(ModelGatewayFailureCode.GENERATION_LIMIT,"configured context bound exceeded")
        limit=self.max_output_tokens if max_tokens is None else max_tokens
        if type(limit) is not int or not 1<=limit<=self.max_output_tokens:
            raise failure(ModelGatewayFailureCode.GENERATION_LIMIT,"configured output bound exceeded")
        payload={"model":self.model,"messages":[{"role":m.role,"content":m.content} for m in messages],
                 "stream":False,"store":False,"max_completion_tokens":limit}
        if structured:
            if type(schema) is not dict or schema.get("type")!="object":
                raise ValueError("structured output requires object schema")
            try:
                encoded=json.dumps(schema,allow_nan=False)
            except (TypeError,ValueError,RecursionError):
                raise ValueError("invalid structured schema") from None
            if len(encoded)>32000:
                raise ValueError("structured schema exceeds bound")
            payload["response_format"]={"type":"json_schema","json_schema":{
                "name":"persona_output","schema":schema,"strict":True}}
        request=Request(OPENAI_ENDPOINT+"/chat/completions",
            data=json.dumps(payload,ensure_ascii=True).encode("utf-8"),
            headers={"Content-Type":"application/json","Authorization":"Bearer "+self.api_key},method="POST")
        try:
            with restricted_open(request,timeout=self.timeout_seconds) as response:
                raw=response.read(256001)
        except (URLError,OSError,HTTPException) as exc:
            raise failure(ModelGatewayFailureCode.TRANSPORT_FAILURE,_request_failure_message(exc)) from None
        if len(raw)>256000:
            raise failure(ModelGatewayFailureCode.INVALID_PROVIDER_RESPONSE,"model gateway response exceeds size limit")
        try:
            data=json.loads(raw)
            if self.usage_observer is not None:
                self.usage_observer(normalize_openai_usage(data))
            choices=data["choices"]
            if type(choices) is not list or len(choices)!=1:
                raise ValueError("invalid choice")
            choice=choices[0]
            finish=choice["finish_reason"]
            message=choice["message"]
            if finish=="length":
                raise failure(ModelGatewayFailureCode.GENERATION_LIMIT,"model generation reached its limit")
            if finish!="stop" or message.get("refusal") or message.get("tool_calls") or message.get("function_call"):
                raise ValueError("unusable model response")
            text=message["content"]
            if type(text) is not str or not text.strip() or len(text.strip())>self.max_response_chars:
                raise ValueError("invalid model text")
            text=text.strip()
            if structured and type(json.loads(text)) is not dict:
                raise ValueError("invalid structured model output")
        except (ValueError,TypeError,KeyError,AttributeError,IndexError,RecursionError):
            raise failure(ModelGatewayFailureCode.INVALID_PROVIDER_RESPONSE,"model gateway returned invalid response") from None
        return text

    def generate(self,messages):
        return ModelReply(model_id=self.model,text=self._chat(messages))

    def generate_structured(self,messages,*,schema,max_tokens):
        if type(max_tokens) is not int or schema is None:
            raise ValueError("structured generation requires an explicit bound and schema")
        return ModelReply(model_id=self.model,text=self._chat(messages,schema=schema,max_tokens=max_tokens))


def with_usage_observer(gateway,observer:UsageObserver):
    """Attach a per-invocation observer to a real supported adapter.

    Explicit synthetic/test injection still works but supplies unknown usage.
    No mutable shared gateway state and no extra inference.
    """
    if type(gateway) in (OllamaChatGateway,OpenAIChatGateway):
        return replace(gateway,usage_observer=observer)
    return gateway


def _build_gateway(user_id,provider:ProviderConfig,profile:ModelProfile,*,env=None,probe=False,backend=None):
    """Internal transport construction after the caller's eligibility gate."""
    if not provider.enabled or not profile.enabled or profile.provider_id!=provider.provider_id:
        raise ModelUnavailable("model provider unavailable")
    settings=dict(model=profile.model,timeout_seconds=min(provider.timeout_seconds,15) if probe else provider.timeout_seconds,
                  max_context_chars=profile.max_context_chars,max_output_tokens=min(profile.max_output_tokens,128) if probe else profile.max_output_tokens,
                  max_response_chars=profile.max_response_chars)
    if provider.kind is ProviderKind.OLLAMA:
        return OllamaChatGateway(base_url=provider.endpoint,request_opener=restricted_open,**settings)
    if provider.kind is ProviderKind.OPENAI:
        return OpenAIChatGateway(api_key=resolve_credential(user_id,provider.credential,env=env,backend=backend),**settings)
    raise ModelUnavailable("model provider unsupported")
