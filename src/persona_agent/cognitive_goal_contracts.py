"""Goal discovery has a separate bounded wire; CognitiveDraft is unchanged."""
from dataclasses import dataclass
import hashlib
import json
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
