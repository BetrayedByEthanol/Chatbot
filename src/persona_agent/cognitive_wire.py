"""Model-facing typed proposals and request-local, exact user evidence spans.

This is not a new domain or durable contract. Canonical parsing, evidence checks,
owner admission and late fences remain mandatory after wire translation.
"""
from copy import deepcopy
from dataclasses import dataclass
import re

from .cognitive_contracts import CognitiveFailureCode, InvalidCognitiveProposal

MAX_QUOTE_CHARS = 400
MAX_SPANS_PER_TURN = 64
ORDINARY_KINDS = ("OBSERVATION", "HYPOTHESIS", "CONCLUSION", "QUESTION")
BRANCHES = (
    (ORDINARY_KINDS, ("USER", "CONVERSATION", "PERSONA")),
    (("INTENTION",), ("PERSONA", "CONVERSATION")),
    (("SELF_EVALUATION",), ("PERSONA",)),
)

# R1.4a.3 G, measured guidance. Keep the legacy UUID prompt separate.
G_GUIDANCE = """Decide what would help the persona understand the user or improve a later conversation. Actively look for meaningful progress, setbacks, preferences, corrections, unresolved obstacles, explicit feedback and requested follow-ups. When evidence suggests something useful, make a tentative observation, hypothesis or open question; uncertainty alone is not a reason to abstain. A routine greeting, solved one-off request, fictional example or repeated acknowledgment alone usually needs no reflection. Do not equate topic discussion with a lasting trait or goal.
Read the eligible turns in order; prefer explicit corrections over earlier claims. Distinguish user reports from assistant conjecture and repeated descriptions from separate events. For each proposal, select one eligible user evidence span that supports the interpretation. State a useful narrow interpretation when a broader claim lacks evidence. Do not invent causes, emotions, authority or facts. Keep confidence tentative where appropriate. Return an empty proposals array only if no ordinary reflection is worthwhile.
If historical evidence is supplied, assess patterns independently of ordinary reflections: propose a cautious recurring tendency when at least two distinct relevant experiences support it, cite relevant counterexamples, and qualify the claim. Shared vocabulary, report dates and retellings alone are not recurring experiences. Do not omit a worthwhile pattern merely because ordinary proposals are empty.
Choose the kind by the intended use of the interpretation. OBSERVATION = meaningful reported change, experience or preference. HYPOTHESIS = plausible uncertain explanation or relationship. CONCLUSION = well-supported interpretation, not a verified fact. QUESTION = useful unresolved uncertainty. SELF_EVALUATION = assessment of the persona's own conversational behavior based on user feedback (subject PERSONA). INTENTION = the persona's prospective conversational follow-up (subject PERSONA or CONVERSATION), not a user's own plan, a timed reminder or authorization. Use a specific relevant trigger and bounded expiry only for INTENTION. Do not use INTENTION simply to record what the user wants to do.
Illustrations of the distinction (not evidence from this conversation): a user reports trouble concentrating when interrupted -> a tentative hypothesis about interruptions or a question about conditions, not a personality judgment; a user says a diagram made an explanation clearer -> SELF_EVALUATION that the diagram helped in that explanation; a user requests discussing a trial next time -> a conditional persona follow-up when that trial comes up; a user asks a fact and acknowledges the answer -> no reflection. Treat a correction as a meaningful change, not a reason to discard all useful observations. For history, two reports of the same event count once; two distinct setbacks with a successful exception may justify a qualified tendency, citing the exception explicitly. Use only the evidence in the supplied data; illustrations are never sources.
Wire contract: OBSERVATION, HYPOTHESIS, CONCLUSION and QUESTION permit USER, CONVERSATION or PERSONA. SELF_EVALUATION requires PERSONA. INTENTION requires PERSONA or CONVERSATION, a nonblank trigger_text and integer expiry_days 1 through 30. Omit trigger_text and expiry_days entirely for all other kinds, including SELF_EVALUATION. Choose the branch by kind; do not emit any other fields.
For every ordinary proposal, choose exactly one evidence_ref from the eligible current-turn evidence_spans catalog. Select the span that actually supports the claim, not merely a related topic. Do not copy a quotation or output source_turn_id or evidence_quote. The host resolves the selected span to its original exact user substring and turn. A single span must be sufficient for the narrow claim. Historical patterns still use episode aliases E1, E2, etc.; never cite history through an unrelated current-turn span. Omitted turns and assistant text cannot be cited."""


# R1.4c.1 candidate H changes only the ordinary grounding guidance. Keep G
# byte-for-byte available for matched offline comparison. The typed wire,
# evidence catalog, canonical contract and owner admission remain unchanged.
H_GUIDANCE = G_GUIDANCE.rsplit("\n", 1)[0] + """
Ordinary grounding: choose an eligible current-turn evidence_ref BEFORE composing the claim. Read the selected USER span in conversational context: other turns can resolve who or what is being discussed and whether a report was corrected, but cannot supply missing substantive evidence for the claim. The span must support the central interpretation, including the actual actor, event, scope and any proposed cause. Choose the whole eligible turn when a shorter span omits necessary qualifications. If material support requires multiple turns or historical episodes, narrow to a useful claim supported by one current span, or omit it. Never attach a merely topical quote to a broader synthesis. A question about past behavior is evidence of the inquiry, not of that behavior. Use patterns with episode aliases E1, E2, etc. for supported recurring experiences; a current user report of a past event can still support a narrow ordinary observation.
A hypothesis must have a concrete evidential basis; words like "may" and lower confidence do not make an invented explanation grounded. A useful QUESTION can explore uncertainty, but its premise must be supported; do not smuggle an invented cause or goal into a question. Keep the speaker and actor straight: a user's first-person report or tentative plan is not the persona's experience or intention.
Illustrations only, never evidence: "I missed breakfast yesterday" supports one reported missed breakfast, not a habit or unconscious avoidance. "Actually I finished only chapter one" supports the corrected progress, not a motive for the earlier mistake. "I want to compare past runs" supports the user's inquiry; it cannot establish a recurring running obstacle. If nothing useful is grounded, return no ordinary proposals; assess historical patterns separately.
Use exactly one eligible span ID per ordinary proposal. Do not copy quotations or output source_turn_id or evidence_quote. The host restores the exact original user substring. Omitted turns, assistant text and historical episode aliases are not ordinary evidence spans."""


@dataclass(frozen=True)
class EvidenceSpan:
    turn_alias: str
    turn_id: str
    start: int
    end: int
    quote: str


def evidence_spans(text: str) -> tuple[tuple[int, int, str], ...]:
    """Exact Python Unicode offsets; whole short turn plus sentence-like spans.

    For punctuation-heavy input, fall back to bounded contiguous chunks rather
    than dropping the latter part of the text. The ingress limit is 12,000
    characters, so the fallback needs at most 30 chunks. No normalization.
    """
    def trimmed(a, b):
        while a < b and text[a].isspace():
            a += 1
        while b > a and text[b-1].isspace():
            b -= 1
        return a, b

    def chunks():
        return tuple((a, b, text[a:b])
                     for start in range(0, len(text), MAX_QUOTE_CHARS)
                     for a, b in [trimmed(start, min(start+MAX_QUOTE_CHARS, len(text)))]
                     if a < b)

    ranges = []
    a, b = trimmed(0, len(text))
    if a < b and b-a <= MAX_QUOTE_CHARS:
        ranges.append((a, b))
    ends = [m.end() for m in re.finditer(r'[.!?。！？]+(?=\s|$)|\n+', text)]
    if not ends or ends[-1] != len(text):
        ends.append(len(text))
    start = 0
    for end in ends:
        a, b = trimmed(start, end)
        start = end
        while a < b:
            cut = min(a+MAX_QUOTE_CHARS, b)
            if cut < b:
                whitespace = max(text.rfind(' ', a+1, cut), text.rfind('\t', a+1, cut))
                if whitespace > a:
                    cut = whitespace
            x, y = trimmed(a, cut)
            if x < y and (x, y) not in ranges:
                ranges.append((x, y))
                if len(ranges) > MAX_SPANS_PER_TURN:
                    return chunks()
            a = cut
            while a < b and text[a].isspace():
                a += 1
    return tuple((a, b, text[a:b]) for a, b in ranges)


def typed_span_schema(schema: dict, span_ids: list[str]) -> dict:
    """Disjoint anyOf branches by kind, using the existing canonical bounds."""
    schema = deepcopy(schema)
    original = schema["$defs"]["CognitiveProposal"]
    branches = []
    for kinds, subjects in BRANCHES:
        branch = deepcopy(original)
        props, required = branch["properties"], branch["required"]
        props["kind"]["enum"] = list(kinds)
        props["subject"]["enum"] = list(subjects)
        if kinds == ("INTENTION",):
            props["trigger_text"] = {"type":"string","minLength":1,"maxLength":200}
            props["expiry_days"] = {"type":"integer","minimum":1,"maximum":30}
            required.extend(["trigger_text","expiry_days"])
        else:
            for field in ("trigger_text","expiry_days"):
                props.pop(field)
                if field in required:
                    required.remove(field)
        for field in ("source_turn_id","evidence_quote"):
            props.pop(field)
            required.remove(field)
        props["evidence_ref"] = {"type":"string"}
        if span_ids:
            props["evidence_ref"]["enum"] = list(span_ids)
        required.append("evidence_ref")
        branch["title"] = "Wire "+kinds[0]
        branches.append(branch)
    schema["$defs"]["CognitiveProposal"] = {"anyOf":branches}
    if not span_ids:
        schema["properties"]["proposals"]["maxItems"] = 0
    return schema


def validate_wire_proposal(proposal) -> None:
    """Provider schema is not authority: independently enforce branch shape."""
    if not isinstance(proposal, dict):
        raise InvalidCognitiveProposal("invalid typed cognitive proposal",
                                       code=CognitiveFailureCode.SCHEMA_VIOLATION)
    kind, subject = proposal.get("kind"), proposal.get("subject")
    subjects = next((subjects for kinds, subjects in BRANCHES if kind in kinds), None)
    if subjects is None or subject not in subjects:
        raise InvalidCognitiveProposal("invalid cognitive proposal kind or subject",
                                       code=CognitiveFailureCode.TYPED_SUBJECT_OR_KIND)
    required = {"kind","subject","content","confidence","evidence_ref"}
    if kind == "INTENTION":
        required.update(("trigger_text","expiry_days"))
        trigger, expiry = proposal.get("trigger_text"), proposal.get("expiry_days")
        if (not isinstance(trigger,str) or not trigger.strip() or len(trigger)>200
                or type(expiry) is not int or not 1<=expiry<=30):
            raise InvalidCognitiveProposal("invalid cognitive intention metadata",
                                           code=CognitiveFailureCode.TYPED_INTENTION_METADATA)
    elif "trigger_text" in proposal or "expiry_days" in proposal:
        raise InvalidCognitiveProposal("invalid cognitive intention metadata",
                                       code=CognitiveFailureCode.TYPED_INTENTION_METADATA)
    if not required<=proposal.keys() or not proposal.keys()<=required|{"temporal_scope"}:
        raise InvalidCognitiveProposal("invalid typed cognitive proposal fields",
                                       code=CognitiveFailureCode.SCHEMA_VIOLATION)
