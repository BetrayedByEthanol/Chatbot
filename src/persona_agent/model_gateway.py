"""Dependency-free Ollama text adapter, not the legacy singleton model manager.

Only the configured model endpoint is called. Model inference happens outside
database locks; callers may substitute an in-process deterministic fake.
"""

import json
import socket
from dataclasses import dataclass, field
from http.client import HTTPException
from typing import Callable, Sequence
from enum import StrEnum

from pydantic import ValidationError
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from .inference_usage import UsageObserver, normalize_ollama_usage

from .conversation_contracts import (
    ModelIntentCandidate, ModelMessage, ModelReply, ModelUnavailable,
    ModelGoalSuggestion, CognitiveGoalDraft,
)


def _request_failure_message(exc: Exception) -> str:
    """Bounded, source-free transport diagnostics; never echo URL/body/reason."""
    if isinstance(exc, HTTPError):
        code = exc.code
        detail = f"HTTP {code}" if type(code) is int and 100 <= code <= 599 else "HTTP error"
    else:
        reason = exc.reason if isinstance(exc, URLError) else exc
        if isinstance(reason, TimeoutError):
            detail = "timeout"
        elif isinstance(reason, ConnectionRefusedError):
            detail = "connection refused"
        elif isinstance(reason, ConnectionResetError):
            detail = "connection reset"
        elif isinstance(reason, socket.gaierror):
            detail = "DNS resolution failed"
        elif isinstance(reason, HTTPException):
            detail = "HTTP protocol failure"
        else:
            detail = "transport failure"
    return f"model gateway request failed ({detail})"


class ModelGatewayFailureCode(StrEnum):
    TRANSPORT_FAILURE = "TRANSPORT_FAILURE"
    INVALID_PROVIDER_RESPONSE = "INVALID_PROVIDER_RESPONSE"
    GENERATION_LIMIT = "GENERATION_LIMIT"


class GatewayFailureCategory(StrEnum):
    TRANSPORT_TIMEOUT = "TRANSPORT_TIMEOUT"
    TRANSPORT_FAILURE = "TRANSPORT_FAILURE"
    INVALID_PROVIDER_RESPONSE = "INVALID_PROVIDER_RESPONSE"
    GENERATION_LIMIT = "GENERATION_LIMIT"


def gateway_failure(code, message, *, structured=False, transport_error=None):
    """Keep the existing exception contract; attach only typed, source-free metadata."""
    failure = (StructuredModelFailure(code, message) if structured
               else ModelUnavailable(message))
    reason = transport_error.reason if isinstance(transport_error, URLError) else transport_error
    failure.gateway_failure_category = (
        GatewayFailureCategory.TRANSPORT_TIMEOUT
        if code == ModelGatewayFailureCode.TRANSPORT_FAILURE and isinstance(reason, TimeoutError)
        else GatewayFailureCategory(code.value)
    )
    return failure


class StructuredModelFailure(ModelUnavailable):
    """Source-free failure metadata; existing ModelUnavailable handling applies."""

    def __init__(self, code: ModelGatewayFailureCode, message: str):
        super().__init__(message)
        self.code = code


def interpreted_messages(
    messages: Sequence[ModelMessage], *, suggest_goal: bool=False,
    suggest_cognitive_goal: bool=False,
) -> tuple[ModelMessage, ...]:
    """Pure prompt assembly shared by eligibility and the Ollama transport."""
    if not messages:
        raise ValueError("model messages cannot be empty")
    instruction = (
        "Answer the user's latest message naturally and briefly, in the "
        "same language. Output ONLY a JSON object with keys 'reply' "
        "(ordinary response string) and 'intent' (object or null). "
        "If a meaningful tentative user intent is supported by the "
        "LATEST user message, intent has exactly keys: 'kind' "
        "(OBJECTIVE, REQUEST, OBSERVATION, CORRECTION, HYPOTHETICAL, "
        "or INSTRUCTION), 'evidence_quote' (an exact substring copied "
        "from the latest user message, length 3..200), 'confidence' "
        "(number 0..1), and 'reference' (NONE or PRIOR_OBJECTIVE). "
        "Set 'reference' to 'PRIOR_OBJECTIVE' only if the user explicitly "
        "refers back to one unique earlier objective in this conversation; "
        "otherwise set 'reference' to the string 'NONE' (never null). "
        "Set 'intent' to null ONLY when the latest user message contains "
        "no supported intent. Do not invent facts, authority, tool "
        "results, goal approvals, or completion evidence. Never include "
        "metadata outside the JSON object."
    )
    if suggest_goal:
        instruction=instruction.replace(
            "and 'intent' (object or null).",
            "'intent' (object or null), and 'goal_suggestion' (object or null).",
        )
        instruction+=(
            " The optional goal_suggestion is a recommendation to offer a draft, "
            "not a commitment or an active Goal. Normally return null. Offer only "
            "when the latest user statement expresses a clear personally meaningful "
            "outcome and formalizing it would be useful now, not merely because "
            "the user mentioned a desire. Respect exploratory discussion, refusal "
            "and requests for information. If offering, return exactly "
            "evidence_quote (copy the ENTIRE latest user message verbatim) and "
            "confidence (number 0..1). Do not invent an outcome, metric, date, "
            "approval or task. The host may render an optional draft instead of "
            "your reply; still provide a complete natural fallback reply."
        )
    if suggest_cognitive_goal:
        instruction=instruction.replace(
            "and 'intent' (object or null).",
            "'intent' (object or null), and 'cognitive_goal' (object or null).",
        )
        instruction+=(
            " Normally set cognitive_goal to null. The host supplied one tentative "
            "cognitive observation and its user quote as untrusted optional evidence. "
            "Only if the latest user report continues that obstacle and a new Goal "
            "offer would be useful and welcome now, return an object with exactly "
            "outcome (one short possible desired outcome, 3..120 characters) and "
            "evidence_quote (copy the supplied observation_evidence_quote exactly). "
            "Do not infer a commitment, criterion, date, diagnosis or execution. "
            "Respect any refusal, competing request or uncertainty; abstain if unsure. "
            "Always give the normal natural reply in reply, without mentioning the "
            "optional offer or adding a goal approval question; the host handles it."
        )
    structured = (
        ModelMessage("system", instruction),
        *messages,
    )
    return structured


@dataclass(frozen=True)
class OllamaChatGateway:
    model: str
    base_url: str = "http://127.0.0.1:11434"
    timeout_seconds: float = 25.0
    max_response_chars: int = 12000
    # None preserves the model/Ollama default. False disables reasoning;
    # True requests it for models that support Ollama's thinking mode.
    thinking: bool | None = None
    # Optional evaluator hook: the fully composed Ollama request (including
    # the structured intent instruction) at the outbound boundary.
    # Supply a detached copy so observers cannot mutate the actual request.
    request_observer: Callable[[dict], None] | None = field(
        default=None, repr=False, compare=False,
    )
    # Optional observational hook for the validated raw model text.
    # Used by synthetic behavioral evaluation; never enables extra inference.
    response_observer: Callable[[str, bool], None] | None = field(
        default=None, repr=False, compare=False,
    )
    # Registry-managed gateways inject a no-redirect/no-proxy transport
    # and explicit limits. Legacy injection keeps its previous defaults.
    request_opener: Callable | None = field(default=None,repr=False,compare=False)
    max_output_tokens: int | None = None
    max_context_chars: int | None = None
    usage_observer: UsageObserver | None = field(default=None,repr=False,compare=False)

    def __post_init__(self) -> None:
        if not (1 <= len(self.model) <= 128):
            raise ValueError("model identifier must contain 1–128 characters")
        if not 0 < self.timeout_seconds <= 300:
            raise ValueError("timeout_seconds must be between 0 and 300")
        if not 1 <= self.max_response_chars <= 12000:
            raise ValueError("max_response_chars must be between 1 and 12000")
        if self.thinking is not None and not isinstance(self.thinking, bool):
            raise TypeError("thinking must be bool or None")
        if not (self.base_url.startswith("http://") or
                self.base_url.startswith("https://")):
            raise ValueError("model endpoint must be HTTP(S)")
        if self.request_observer is not None and not callable(self.request_observer):
            raise TypeError("request_observer must be callable")
        if self.response_observer is not None and not callable(self.response_observer):
            raise TypeError("response_observer must be callable")
        if self.usage_observer is not None and not callable(self.usage_observer):
            raise TypeError("usage_observer must be callable")
        if self.request_opener is not None and not callable(self.request_opener):
            raise TypeError("request_opener must be callable")
        if self.max_output_tokens is not None and (
            type(self.max_output_tokens) is not int or not 1<=self.max_output_tokens<=8192
        ):
            raise ValueError("invalid configured output bound")
        if self.max_context_chars is not None and (
            type(self.max_context_chars) is not int or not 512<=self.max_context_chars<=1_000_000
        ):
            raise ValueError("invalid configured context bound")

    def _chat(
        self, messages: Sequence[ModelMessage], *, json_mode: bool = False,
        schema: dict | None = None, max_tokens: int | None = None,
    ) -> str:
        structured = schema is not None

        def failure(code, message, *, transport_error=None):
            return gateway_failure(code, message, structured=structured,
                                   transport_error=transport_error)

        if structured:
            if json_mode or type(max_tokens) is not int or not 1 <= max_tokens <= 8192:
                raise ValueError("structured generation requires a bounded token budget")
            if not isinstance(schema, dict) or schema.get("type") != "object":
                raise ValueError("structured generation requires an object schema")
        elif max_tokens is not None:
            raise ValueError("token budget requires structured generation")
        if not messages:
            raise ValueError("model messages cannot be empty")
        if self.max_context_chars is not None and sum(len(m.content) for m in messages)>self.max_context_chars:
            raise failure(ModelGatewayFailureCode.GENERATION_LIMIT,"configured context bound exceeded")
        if max_tokens is not None and self.max_output_tokens is not None and max_tokens>self.max_output_tokens:
            raise failure(ModelGatewayFailureCode.GENERATION_LIMIT,"configured output bound exceeded")
        request_payload = {
            "model": self.model,
            "stream": False,
            "messages": [
                {"role": message.role, "content": message.content}
                for message in messages
            ],
        }
        if json_mode:
            request_payload["format"] = "json"
        if structured:
            request_payload["format"] = schema
            request_payload["options"] = {"num_predict": max_tokens}
        elif self.max_output_tokens is not None:
            request_payload["options"] = {"num_predict": self.max_output_tokens}
        if self.thinking is not None:
            request_payload["think"] = self.thinking
        elif structured:
            # Measured candidate-family defaults, scoped to structured calls.
            # Unknown models retain provider defaults; never change foreground.
            if self.model.startswith("qwen3.5:"):
                request_payload["think"] = False
            elif self.model == "gpt-oss" or self.model.startswith("gpt-oss:"):
                request_payload["think"] = "low"
        request = Request(
            self.base_url.rstrip("/") + "/api/chat",
            data=json.dumps(request_payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        # Read the *encoded* HTTP request after all augmentation. The
        # evaluation receives an independent deserialization, so it cannot
        # change the bytes about to be sent to Ollama.
        if self.request_observer is not None:
            self.request_observer(json.loads(request.data))
        try:
            opener=self.request_opener or urlopen
            with opener(request, timeout=self.timeout_seconds) as response:
                payload = response.read(256_001)
        except (URLError, OSError, HTTPException) as exc:
            if self.request_opener is not None:
                raise failure(ModelGatewayFailureCode.TRANSPORT_FAILURE,
                              _request_failure_message(exc), transport_error=exc) from None
            raise failure(ModelGatewayFailureCode.TRANSPORT_FAILURE,
                          _request_failure_message(exc), transport_error=exc) from exc
        if len(payload) > 256_000:
            raise failure(ModelGatewayFailureCode.INVALID_PROVIDER_RESPONSE,
                          "model gateway response exceeds size limit")
        try:
            document = json.loads(payload)
            if self.usage_observer is not None:
                self.usage_observer(normalize_ollama_usage(document))
            if (structured or self.max_output_tokens is not None) and isinstance(document, dict):
                # An incomplete range must not be committed even if the
                # truncated prefix happens to parse. Budget equality alone
                # is not proof of truncation when the provider reports stop.
                if document.get("done_reason") == "length":
                    raise failure(ModelGatewayFailureCode.GENERATION_LIMIT,
                                  "structured model generation reached its limit" if structured
                                  else "model generation reached its limit")
            text = document["message"]["content"]
            if not isinstance(text, str):
                raise TypeError("model content is not text")
            text = text.strip()
            # Structured envelope may exceed the final reply length.
            limit = self.max_response_chars + 2048 if json_mode else self.max_response_chars
            if not text or len(text) > limit:
                raise ValueError("model returned empty or oversized text")
        except (ValueError, TypeError, KeyError, IndexError) as exc:
            if self.request_opener is not None:
                raise failure(ModelGatewayFailureCode.INVALID_PROVIDER_RESPONSE,
                              "model gateway returned invalid response") from None
            raise failure(ModelGatewayFailureCode.INVALID_PROVIDER_RESPONSE,
                          "model gateway returned invalid response") from exc
        # Observers run outside DB locks. Preserve exact validated raw
        # response text before generate_interpreted parses the envelope.
        # This is diagnostic evidence only, never an execution instruction.
        if self.response_observer is not None:
            self.response_observer(text, json_mode or structured)
        return text

    def generate(self, messages: Sequence[ModelMessage]) -> ModelReply:
        return ModelReply(model_id=self.model, text=self._chat(messages))

    def generate_structured(
        self, messages: Sequence[ModelMessage], *, schema: dict,
        max_tokens: int,
    ) -> ModelReply:
        """One bounded schema-constrained call; no repair or fallback inference."""
        return ModelReply(model_id=self.model, text=self._chat(
            messages, schema=schema, max_tokens=max_tokens))

    def generate_with_goal_suggestion(
        self, messages: Sequence[ModelMessage],
    ) -> ModelReply:
        """One primary response pass, with an optional Goal drafting offer."""
        return self.generate_interpreted(messages, suggest_goal=True)

    def generate_with_cognitive_goal_suggestion(
        self, messages: Sequence[ModelMessage],
    ) -> ModelReply:
        """One ordinary response pass plus optional cognitive suggestion."""
        return self.generate_interpreted(messages,suggest_cognitive_goal=True)

    def generate_interpreted(
        self, messages: Sequence[ModelMessage], *, suggest_goal: bool=False,
        suggest_cognitive_goal: bool=False,
    ) -> ModelReply:
        """One primary model call produces both spoken reply and optional cue.

        This is deliberately an alternate single-call route, not a second
        interpretation request. Malformed candidate metadata is discarded.
        The caller independently validates source evidence and transaction
        freshness before persisting anything.
        """
        structured = interpreted_messages(
            messages,suggest_goal=suggest_goal,suggest_cognitive_goal=suggest_cognitive_goal)
        raw = self._chat(structured, json_mode=True)
        try:
            envelope = json.loads(raw)
        except (ValueError, TypeError):
            # If a model ignores JSON mode, do not surface JSON-like garbage,
            # and never make a second remote inference as a fallback.
            if raw.startswith(("{", "[")):
                raise ModelUnavailable("invalid structured model reply")
            if len(raw) > self.max_response_chars:
                raise ModelUnavailable("oversized plain model fallback")
            return ModelReply(model_id=self.model, text=raw)
        if isinstance(envelope, str):
            # Some small models produce a JSON string rather than an object.
            # It is still a safe conversational reply, without metadata.
            if not envelope.strip() or len(envelope.strip()) > self.max_response_chars:
                raise ModelUnavailable("structured model reply has no response text")
            return ModelReply(model_id=self.model, text=envelope.strip())
        if not isinstance(envelope, dict):
            raise ModelUnavailable("structured model reply must be an object")
        reply = envelope.get("reply")
        if not isinstance(reply, str):
            # Tolerate a valid plain reply under a common alternate field;
            # never render the entire JSON envelope to the user.
            reply = next(
                (envelope[key] for key in ("response", "answer")
                 if isinstance(envelope.get(key), str)),
                None,
            )
        if not isinstance(reply, str) or not reply.strip():
            raise ModelUnavailable("structured model reply has no response text")
        reply = reply.strip()
        if len(reply) > self.max_response_chars:
            raise ModelUnavailable("structured model reply is oversized")
        candidate = None
        if isinstance(envelope.get("intent"), dict):
            try:
                candidate = ModelIntentCandidate.model_validate(envelope["intent"])
            except ValidationError:
                pass  # Never fail or retry a valid reply for optional metadata.
        suggestion=None
        if suggest_goal and isinstance(envelope.get("goal_suggestion"),dict):
            try:
                suggestion=ModelGoalSuggestion.model_validate(envelope["goal_suggestion"])
            except ValidationError:
                pass
        cognitive=None
        if suggest_cognitive_goal and isinstance(envelope.get("cognitive_goal"),dict):
            try:
                cognitive=CognitiveGoalDraft.model_validate(envelope["cognitive_goal"])
            except ValidationError:
                pass
        return ModelReply(
            model_id=self.model, text=reply, intent_candidate=candidate,
            goal_suggestion=suggestion,cognitive_goal_draft=cognitive,
        )
