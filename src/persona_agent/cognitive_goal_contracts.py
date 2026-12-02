"""Goal discovery has a separate bounded wire; CognitiveDraft is unchanged."""
from dataclasses import dataclass
import hashlib
import json
import re
from uuid import UUID

from pydantic import BaseModel,ConfigDict,Field,ValidationError,model_validator


@dataclass(frozen=True)
class CognitiveGoalSource:
    reflection_id: UUID
    request_turn_id: UUID
    source_turn_id: UUID
    source_quote: str
    evidence_quote: str
    reflection_text: str
    source_ids: tuple[UUID,...]
    user_context: tuple[str,...]
    snapshot_digest: str
    proactive: bool = False


# A bounded foreground occasion, not a goal classifier or commitment.
# Only a continuing first-person obstacle report can reach source lookup.
_RECURRING_REPORT=re.compile(
    r"i (?:still |keep |often |repeatedly |always )"
    r"(?:miss(?:ing)?|forget(?:ting)?|struggl(?:e|ing)|fail(?:ing)?|lose|losing|"
    r"skip(?:ping)?|overlook(?:ing)?|run(?:ning)? out of|have trouble with)"
    r" [^.!?;:\r\n\t]{3,170}[.!]?",
    re.I,
)
_UNSAFE_REPORT=re.compile(
    r"\b(?:not|never|don't|doesn't|can't|cannot|won't|no longer|"
    r"maybe|perhaps|if|unless|but|or|instead|used to|hypothetically|"
    r"don't want|stop|stopped|finished|fixed|solved|resolved|better)\b",re.I,
)

def proactive_report(text):
    """High-precision timing prefilter; broader semantic timing is deferred."""
    if not isinstance(text,str) or not 1<=len(text)<=200:
        return False
    value=text.strip().replace("’","'")
    if not _RECURRING_REPORT.fullmatch(value) or _UNSAFE_REPORT.search(value):
        return False
    from .pragmatic_response import pragmatic_cue
    from .goal_conversation_contracts import parse_goal_dialogue
    from .intent_interpretation import classify_intent
    cue=classify_intent(value)
    return (pragmatic_cue(value) is None and parse_goal_dialogue(value) is None
            and (cue is None or cue.kind=="OBSERVATION"))


class CognitiveGoalDraft(BaseModel):
    """Either one possible outcome with exact evidence, or explicit abstention."""
    model_config=ConfigDict(extra="forbid",frozen=True)
    outcome:str|None=Field(min_length=3,max_length=120,strict=True)
    evidence_quote:str|None=Field(min_length=1,max_length=300,strict=True)

    @model_validator(mode="after")
    def check_pair(self):
        if (self.outcome is None)!=(self.evidence_quote is None):
            raise ValueError("outcome and evidence must be supplied together")
        if self.outcome is not None:
            if (self.outcome!=self.outcome.strip()
                or any(c in self.outcome for c in '.;!?:"\r\n\t')
                or any(ord(c)<32 for c in self.outcome)
                or "approve this goal" in self.outcome.casefold()
                or "save this goal" in self.outcome.casefold()
                or not any(c.isalpha() for c in self.outcome)):
                raise ValueError("expected one bounded outcome, not dialogue or instructions")
        return self


def qualified_draft(raw,source):
    """Exact evidence and structural checks, not a semantic truth verifier."""
    if not isinstance(raw,str) or len(raw)>2048:
        return None
    def pairs(items):
        result={}
        for key,value in items:
            if key in result:
                raise ValueError("duplicate key")
            result[key]=value
        return result
    try:
        draft=CognitiveGoalDraft.model_validate(json.loads(raw,object_pairs_hook=pairs))
    except (ValueError,TypeError,ValidationError):
        return None
    if (draft.outcome is None or draft.evidence_quote!=source.evidence_quote
            or source.evidence_quote not in source.source_quote):
        return None
    return draft.outcome


def origin_digest(source,outcome):
    """Bind the owner candidate to the selected source snapshot and outcome."""
    return hashlib.sha256(json.dumps([source.snapshot_digest,outcome],
        ensure_ascii=False,separators=(",",":")).encode("utf-8")).hexdigest()
