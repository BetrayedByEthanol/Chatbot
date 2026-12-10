"""F4a normalized provider-reported usage, never model-generated authority.

Only allowlisted numeric metadata crosses the transport boundary. Missing or
malformed counts stay unknown; cached/reasoning tokens are subsets, not
additional billable tokens. No tokenizer estimates or prices are assumed.
"""
from dataclasses import dataclass
from typing import Callable

MAX_TOKENS = 2**31 - 1


def _count(value):
    return value if type(value) is int and 0 <= value <= MAX_TOKENS else None


@dataclass(frozen=True, slots=True)
class InferenceUsage:
    input_tokens: int | None = None
    output_tokens: int | None = None
    cached_input_tokens: int | None = None
    reasoning_output_tokens: int | None = None

    def __post_init__(self):
        for value in (self.input_tokens, self.output_tokens,
                      self.cached_input_tokens, self.reasoning_output_tokens):
            if value is not None and _count(value) is None:
                raise ValueError("invalid inference token count")
        for subset, total in ((self.cached_input_tokens, self.input_tokens),
                              (self.reasoning_output_tokens, self.output_tokens)):
            if subset is not None and (total is None or subset > total):
                raise ValueError("invalid inference token subset")


UsageObserver = Callable[[InferenceUsage], None]


def _mapping(value):
    return value if type(value) is dict else {}


def _subset(value, total):
    count = _count(value)
    return count if count is not None and total is not None and count <= total else None


def normalize_ollama_usage(document):
    data = _mapping(document)
    return InferenceUsage(input_tokens=_count(data.get("prompt_eval_count")),
                          output_tokens=_count(data.get("eval_count")))


def normalize_openai_usage(document):
    data = _mapping(_mapping(document).get("usage"))
    inp = _count(data.get("prompt_tokens"))
    out = _count(data.get("completion_tokens"))
    cached = _mapping(data.get("prompt_tokens_details")).get("cached_tokens")
    reasoning = _mapping(data.get("completion_tokens_details")).get("reasoning_tokens")
    return InferenceUsage(inp, out, _subset(cached, inp), _subset(reasoning, out))
