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
    EvidenceSpan, G_GUIDANCE, H_GUIDANCE, I_GUIDANCE, J_GUIDANCE, claim_text_field,
    evidence_spans, typed_span_schema, validate_wire_proposal,
)

from .cognitive_pattern_wire import (
    K_HISTORY_GUIDANCE, OLD_HISTORY_GUIDANCE, OLD_PATTERN_FIELDS, NEW_PATTERN_FIELDS,
    scoped_pattern_schema, resolve_pattern_roles,
)

COGNITIVE_MAX_TOKENS = 2048
GuidanceVariant = Literal["G", "H", "I", "J", "K"]


@dataclass(frozen=True)
class StructuredCognitiveRequest:
    messages: tuple[ModelMessage,...]
    schema: dict
    turns: Mapping[str,str]
    episodes: Mapping[str,str]
    eligible_turns: frozenset[str]
    spans: Mapping[str,EvidenceSpan]
    guidance_variant: GuidanceVariant = "H"


def _restrict(field: dict, aliases: list[str]) -> None:
    field.pop("format",None)
    field["type"]="string"
    if aliases:
        field["enum"]=aliases


def structured_request(
    work: CognitiveWork, messages: Sequence[ModelMessage], *,
    guidance_variant: GuidanceVariant = "H",
) -> StructuredCognitiveRequest:
    """Alias exact identifiers; scoped I/J/K candidates, H remains the default."""
    guidance_by_variant = {"G": G_GUIDANCE, "H": H_GUIDANCE, "I": I_GUIDANCE,
                           "J": J_GUIDANCE, "K": J_GUIDANCE}
    if guidance_variant not in guidance_by_variant:
        raise ValueError("unknown cognitive guidance variant")
    guidance = guidance_by_variant[guidance_variant]
    scoped = guidance_variant in ("I", "J", "K")
    historical_roles = guidance_variant == "K" and len(work.pattern_candidates) >= 2
    if historical_roles:
        guidance = guidance.replace(OLD_HISTORY_GUIDANCE, K_HISTORY_GUIDANCE)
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
    base_instruction = messages[0].content
    if scoped:
        # Keep the shared safety/range/pattern instructions; remove the
        # incompatible legacy generic text-field declaration for scoped candidates.
        base_instruction = base_instruction.replace(
            "Each proposal has these fields: kind, subject, temporal_scope, content, "
            "evidence_ref, confidence, trigger_text, expiry_days.",
            "Each proposal has evidence_ref, subject, kind, temporal_scope, confidence "
            "and the kind-specific claim field. Use content for ordinary interpretations "
            "and questions, persona_followup for INTENTION, persona_assessment for "
            "SELF_EVALUATION. Include trigger_text and expiry_days only for INTENTION.",
        ).replace("content is a concise interpretation.",
                  "The kind-specific claim field is a concise interpretation or conversational action.")
    if historical_roles:
        base_instruction = base_instruction.replace(OLD_PATTERN_FIELDS, NEW_PATTERN_FIELDS)
    pattern_alias_instruction = (
        "For patterns, episode_roles keys are exactly the E-number identifiers "
        if historical_roles else
        "For patterns, supporting_episode_ids and counter_episode_ids copy E-number identifiers "
    )
    instruction=base_instruction+"\n\n"+guidance+(
        " In this request, evidence_ref must copy an eligible T-number-S-number span identifier from the current range. "
        +pattern_alias_instruction+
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
        if scoped:
            history = {"evidence_scope": "patterns_only", **history}
        result.append(ModelMessage("user",json.dumps(history,ensure_ascii=False)))
    if scoped:
        # Preserve chronology, speaker labels, and exact eligible source text.
        # Move the existing catalog out of the dialogue and into a distinct
        # admissible evidence namespace. No source summary or new inference.
        catalog = []
        for turn in evidence:
            entries = turn.pop("evidence_spans", [])
            catalog.extend({"evidence_ref": entry["evidence_ref"],
                            "turn_id": turn["turn_id"], "text": entry["text"]}
                           for entry in entries)
            if turn["turn_id"] not in eligible:
                turn["user"] = ""
                turn["assistant"] = None
        evidence = {
            "conversation_context_only": evidence,
            "current_claim_evidence": {
                "speaker": "USER", "allowed_output": "proposals", "spans": catalog,
            },
        }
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
    if historical_roles:
        scoped_pattern_schema(schema,list(episodes))
    return StructuredCognitiveRequest(
        tuple(result),typed_span_schema(schema,list(spans),scoped=scoped),MappingProxyType(turns),
        MappingProxyType(episodes),frozenset(eligible),MappingProxyType(spans),guidance_variant)


def resolve_draft(text: str, request: StructuredCognitiveRequest, work: CognitiveWork) -> str:
    """Strictly resolve typed spans and episode IDs against the prepared work."""
    def unique_keys(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise InvalidCognitiveProposal("duplicate structured JSON key",
                    code=CognitiveFailureCode.SCHEMA_VIOLATION)
            result[key] = value
        return result

    # K's role object must not silently collapse repeated episode keys.
    historical_roles = request.guidance_variant == "K" and len(request.episodes) >= 2
    try:
        value=json.loads(text, object_pairs_hook=unique_keys if historical_roles else None)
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
        scoped = request.guidance_variant in ("I", "J", "K")
        validate_wire_proposal(proposal, scoped=scoped)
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
        field = claim_text_field(proposal["kind"], scoped=scoped)
        if field != "content":
            proposal["content"] = proposal.pop(field)
        proposal["source_turn_id"]=uid
        proposal["evidence_quote"]=span.quote
    patterns=value.get("patterns")
    if request.guidance_variant == "K" and isinstance(patterns,list) and patterns:
        value["patterns"] = [
            resolve_pattern_roles(proposal, request.episodes, work.pattern_candidates)
            for proposal in patterns
        ]
    elif isinstance(patterns,list):
        for proposal in patterns:
            if isinstance(proposal,dict):
                for key in ("supporting_episode_ids","counter_episode_ids"):
                    if isinstance(proposal.get(key),list):
                        proposal[key]=[translate(ref,request.episodes) for ref in proposal[key]]
    return json.dumps(value,ensure_ascii=False)
