"""Request-local model representation; never a persistent identity or authority.

The canonical CognitiveDraft and owner fences still validate resolved UUIDs.
No network, database access, or repair inference is performed here.
"""
import json
from dataclasses import dataclass
from types import MappingProxyType
from typing import Literal, Mapping, Sequence

from .cognitive_contracts import (
    CognitiveDraft, CognitiveFailureCode, CognitiveWork, InvalidCognitiveProposal,
)
from .conversation_contracts import ModelMessage
from .cognitive_wire import (
    EvidenceSpan, G_GUIDANCE, H_GUIDANCE, evidence_spans, typed_span_schema, validate_wire_proposal,
)

COGNITIVE_MAX_TOKENS = 2048


@dataclass(frozen=True)
class StructuredCognitiveRequest:
    messages: tuple[ModelMessage,...]
    schema: dict
    turns: Mapping[str,str]
    episodes: Mapping[str,str]
    eligible_turns: frozenset[str]
    spans: Mapping[str,EvidenceSpan]


def _restrict(field: dict, aliases: list[str]) -> None:
    field.pop("format",None)
    field["type"]="string"
    if aliases:
        field["enum"]=aliases


def structured_request(
    work: CognitiveWork, messages: Sequence[ModelMessage], *,
    guidance_variant: Literal["G", "H"] = "H",
) -> StructuredCognitiveRequest:
    """Alias exact identifiers; G is retained only as an offline prompt control."""
    if guidance_variant not in ("G", "H"):
        raise ValueError("unknown cognitive guidance variant")
    guidance = G_GUIDANCE if guidance_variant == "G" else H_GUIDANCE
    evidence=json.loads(messages[-1].content)
    turns={}
    eligible=set()
    spans={}
    for i,(row,turn) in enumerate(zip(work.turns,evidence,strict=True),1):
        alias=f"T{i}"
        turns[alias]=str(row["turn_id"])
        if row["source_eligible"]:
            eligible.add(alias)
            entries=[]
            for n,(start,end,quote) in enumerate(evidence_spans(row["input_text"]),1):
                ref=f"{alias}-S{n}"
                spans[ref]=EvidenceSpan(alias,turns[alias],start,end,quote)
                entries.append({"evidence_ref":ref,"text":quote})
            if entries:
                turn["evidence_spans"]=entries
        turn["turn_id"]=alias

    episodes={}
    instruction=messages[0].content+"\n\n"+guidance+(
        " In this request, evidence_ref must copy an eligible T-number-S-number span identifier from the current range. "
        "For patterns, supporting_episode_ids and counter_episode_ids copy E-number identifiers "
        "from historical_episode_data only. Never invent IDs or cite omitted turns."
    )
    result=[ModelMessage("system",instruction)]
    if work.pattern_candidates:
        history=json.loads(messages[-2].content)
        for i,(candidate,entry) in enumerate(zip(
            work.pattern_candidates,history["historical_episode_data"],strict=True),1):
            alias=f"E{i}"
            episodes[alias]=str(candidate.episode_id)
            entry["episode_id"]=alias
            entry["source_turn_id"]=f"H{i}"
        result.append(ModelMessage("user",json.dumps(history,ensure_ascii=False)))
    result.append(ModelMessage("user",json.dumps(evidence,ensure_ascii=False)))

    schema=CognitiveDraft.model_json_schema()
    schema["required"]=list(dict.fromkeys([*schema.get("required",[]),"proposals"]))
    definitions=schema["$defs"]
    _restrict(definitions["CognitiveProposal"]["properties"]["source_turn_id"],
              [alias for alias in turns if alias in eligible])
    pattern=definitions["PatternProposal"]["properties"]
    for field in ("supporting_episode_ids","counter_episode_ids"):
        _restrict(pattern[field]["items"],list(episodes))
    if not eligible:
        schema["properties"]["proposals"]["maxItems"]=0
    if len(episodes)<2:
        schema["properties"]["patterns"]["maxItems"]=0
    return StructuredCognitiveRequest(
        tuple(result),typed_span_schema(schema,list(spans)),MappingProxyType(turns),
        MappingProxyType(episodes),frozenset(eligible),MappingProxyType(spans))


def resolve_draft(text: str, request: StructuredCognitiveRequest, work: CognitiveWork) -> str:
    """Strictly resolve typed spans and episode IDs against the prepared work."""
    try:
        value=json.loads(text)
    except (ValueError,TypeError) as exc:
        raise InvalidCognitiveProposal("invalid bounded cognitive JSON proposal",
            code=CognitiveFailureCode.INVALID_JSON) from exc
    if not isinstance(value,dict) or not isinstance(value.get("proposals"),list):
        raise InvalidCognitiveProposal("structured draft requires proposals array",
            code=CognitiveFailureCode.SCHEMA_VIOLATION)

    def translate(ref,mapping,*,current=False):
        if not isinstance(ref,str) or ref not in mapping:
            raise InvalidCognitiveProposal("cognitive evidence references unknown alias",
                code=CognitiveFailureCode.UNKNOWN_ALIAS)
        if current and ref not in request.eligible_turns:
            raise InvalidCognitiveProposal("cognitive evidence references ineligible source",
                code=CognitiveFailureCode.INELIGIBLE_SOURCE)
        return mapping[ref]

    by_id={str(row["turn_id"]):row for row in work.turns}
    for proposal in value["proposals"]:
        validate_wire_proposal(proposal)
        ref=proposal.pop("evidence_ref")
        if not isinstance(ref,str) or ref not in request.spans:
            raise InvalidCognitiveProposal("cognitive evidence references unknown span",
                                           code=CognitiveFailureCode.UNKNOWN_SPAN)
        span=request.spans[ref]
        uid=translate(span.turn_alias,request.turns,current=True)
        row=by_id.get(uid)
        if row is None or not row["source_eligible"]:
            raise InvalidCognitiveProposal("cognitive evidence references ineligible source",
                                           code=CognitiveFailureCode.INELIGIBLE_SOURCE)
        if (uid!=span.turn_id or not 0<=span.start<span.end<=len(row["input_text"])
                or row["input_text"][span.start:span.end]!=span.quote
                or not 1<=len(span.quote)<=400 or not span.quote.strip()):
            raise InvalidCognitiveProposal("invalid cognitive evidence span mapping",
                                           code=CognitiveFailureCode.INVALID_SPAN_MAPPING)
        proposal["source_turn_id"]=uid
        proposal["evidence_quote"]=span.quote
    patterns=value.get("patterns")
    if isinstance(patterns,list):
        for proposal in patterns:
            if isinstance(proposal,dict):
                for key in ("supporting_episode_ids","counter_episode_ids"):
                    if isinstance(proposal.get(key),list):
                        proposal[key]=[translate(ref,request.episodes) for ref in proposal[key]]
    return json.dumps(value,ensure_ascii=False)
