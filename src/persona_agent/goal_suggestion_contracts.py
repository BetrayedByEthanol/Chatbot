"""Optional source-grounded recommendation to draft a Goal, never approval."""
from pydantic import BaseModel,ConfigDict,Field

from .goal_contextual_capture import contextual_outcome
from .intent_interpretation import classify_intent

MIN_SUGGESTION_CONFIDENCE=0.85


class ModelGoalSuggestion(BaseModel):
    model_config=ConfigDict(extra="forbid",frozen=True)
    evidence_quote:str=Field(min_length=3,max_length=300,strict=True)
    confidence:float=Field(ge=0,le=1,strict=True)


def suggestion_outcome(text):
    """Only unambiguous single-clause current first-person objectives."""
    cue=classify_intent(text)
    if cue is None or cue.kind!="OBJECTIVE":
        return None
    return contextual_outcome(text,cue.label,"RULE_INFERRED")


def validate_suggestion(text,candidate):
    if (type(candidate) is not ModelGoalSuggestion
        or candidate.confidence<MIN_SUGGESTION_CONFIDENCE
        or candidate.evidence_quote!=text):
        return None
    return suggestion_outcome(text)


def suggestion_context_eligible(context):
    """Preserve direct, history-dependent and predictive response routes."""
    raw=context.raw_context_fence
    return (len(context.messages)==2 and context.messages[-1].role=="user"
            and raw is not None and raw.reusable
            and raw.source_turn_ids==(context.turn_id,)
            and context.procedure_fence is None
            and context.preference_fence is None
            and context.historical_fence is None
            and context.presentation_fence is None
            and context.entity_history is None
            and context.pattern_history is None
            and context.predictive_fence is None
            and context.subjective_projection is None
            and context.approach_projection is None
            and context.meaning_change_action is None
            and not context.goal_dialogue_action
            and not context.procedure_guidance_action
            and suggestion_outcome(context.messages[-1].content) is not None)
