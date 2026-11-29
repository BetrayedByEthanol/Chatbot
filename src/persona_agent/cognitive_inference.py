"""Request-local model representation; never a persistent identity or authority.

The canonical CognitiveDraft and owner fences still validate resolved UUIDs.
No network, database access, or repair inference is performed here.
"""
import json
from dataclasses import dataclass
from types import MappingProxyType
from typing import Mapping, Sequence

from .cognitive_contracts import (
    CognitiveDraft, CognitiveFailureCode, CognitiveWork, InvalidCognitiveProposal,
)
from .conversation_contracts import ModelMessage

COGNITIVE_MAX_TOKENS = 2048


@dataclass(frozen=True)
class StructuredCognitiveRequest:
    messages: tuple[ModelMessage,...]
    schema: dict
    turns: Mapping[str,str]
    episodes: Mapping[str,str]
    eligible_turns: frozenset[str]


def _restrict(field: dict, aliases: list[str]) -> None:
    field.pop("format",None)
    field["type"]="string"
    if aliases:
        field["enum"]=aliases


def structured_request(
    work: CognitiveWork, messages: Sequence[ModelMessage],
) -> StructuredCognitiveRequest:
    """Alias exact host-generated identifier fields, never rewrite user text."""
    evidence=json.loads(messages[-1].content)
    turns={}
    eligible=set()
    for i,(row,turn) in enumerate(zip(work.turns,evidence,strict=True),1):
        alias=f"T{i}"
        turns[alias]=str(row["turn_id"])
        if row["source_eligible"]:
            eligible.add(alias)
        turn["turn_id"]=alias

    episodes={}
    instruction=messages[0].content+(
        " In this request, source_turn_id must copy a T-number identifier from the current range. "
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
        tuple(result),schema,MappingProxyType(turns),MappingProxyType(episodes),
        frozenset(eligible))


def resolve_draft(text: str, request: StructuredCognitiveRequest) -> str:
    """Strictly translate IDs only; never guess, drop or repair proposals."""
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

    for proposal in value["proposals"]:
        if isinstance(proposal,dict) and "source_turn_id" in proposal:
            proposal["source_turn_id"]=translate(
                proposal["source_turn_id"],request.turns,current=True)
    patterns=value.get("patterns")
    if isinstance(patterns,list):
        for proposal in patterns:
            if isinstance(proposal,dict):
                for key in ("supporting_episode_ids","counter_episode_ids"):
                    if isinstance(proposal.get(key),list):
                        proposal[key]=[translate(ref,request.episodes) for ref in proposal[key]]
    return json.dumps(value,ensure_ascii=False)
