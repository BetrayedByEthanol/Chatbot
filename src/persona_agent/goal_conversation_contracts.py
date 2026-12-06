"""Bounded goal candidate requests, not a general intent classifier.

Explicit goals and bounded related habit requests can be captured as drafts.
Standalone ordinary wishes, ambiguous compounds and hypotheticals abstain.
No model output can enter this grammar as evidence or authorization.
"""
from dataclasses import dataclass
import re
from typing import Literal
from uuid import UUID
from pydantic import BaseModel,ConfigDict,Field

APPROVE="Approve this goal."
REJECT="Don't save this goal."
ROUTE_ID="conversation.goal_candidate.v1"

MAX_RELATED_GOALS=4


class GoalDraft(BaseModel):
    model_config=ConfigDict(extra="forbid",frozen=True)
    outcome:str=Field(min_length=1,max_length=120)
    criterion:str|None=Field(default=None,min_length=1,max_length=160)


@dataclass(frozen=True)
class GoalDialogueAction:
    kind: Literal["PROPOSE","PROPOSE_GROUP","CONTEXTUAL_PROPOSE","COGNITIVE_PROPOSE","REFINE","CRITERION","APPROVE","REJECT",
                  "REPORT_PROGRESS","REPORT_OBSTACLE","REPORT_SUCCESS","LEARNING_RECALL",
                  "STRATEGY_FEEDBACK","APPROVE_STRATEGY_FEEDBACK","DECLINE_STRATEGY_FEEDBACK","LEARNING_SUPPORT","RESEARCH_PROPOSAL"]
    outcome: str | None=None
    criterion: str | None=None
    drafts:tuple[GoalDraft,...]=()
    reference:str|None=None
    feedback:str|None=None

_REQUEST=re.compile(
    r"(?P<prefix>(?:please )?(?:set|create|help me set) a goal to|"
    r"(?:i want to|i'd like to) (?:set|create) a goal to|my goal is to|"
    r"(?:please )?change (?:this|the) goal to) "
    r"(?P<outcome>[^.;!?\r\n\t]{1,120}?)"
    r"(?:; success means (?P<criterion>[^.;!?\r\n\t]{1,160}))?[.!]?",
    re.I,
)
_COGNITIVE_REQUEST=re.compile(
    r"(?:(?:please )?suggest a goal based on (?:our conversation|what we've discussed)"
    r"|(?:can|could) you suggest a goal based on (?:our conversation|what we've discussed)"
    r"|what goal would you suggest based on (?:our conversation|what we've discussed))[.?!]?",
    re.I,
)
_CONTEXTUAL_REQUEST=re.compile(
    r"(?:(?:please |let(?:'s| us) )?make (?:that|this) a goal[.!]?|"
    r"let(?:'s| us) turn (?:that|this) into a goal[.!]?|"
    r"(?:can|could) we (?:make (?:that|this) a goal|"
    r"turn (?:that|this) into a goal)[.?]?)",re.I,
)
_CRITERION=re.compile(r"(?:for this goal, )?success means (?P<criterion>[^.;!?\r\n\t]{1,160})[.!]?",re.I)
_UNCERTAIN=re.compile(r"\b(?:maybe|perhaps|hypothetically|not sure|not a commitment|if|unless|but|or)\b",re.I)
# Ambiguous singular compounds remain discussion, not guessed subgoals.
_COMPOUND=re.compile(r"\b(?:and|then|also)\b",re.I)
_RELATED_REQUEST=re.compile(
    r"(?P<prefix>(?:please )?(?:set|create|help me set) (?:related )?goals to|"
    r"my goals are to|i want to|i'd like to) "
    r"(?P<outcomes>[^.;!?\r\n\t]{1,260})[.!]?",re.I,
)
# These are complete outcome phrases, not broad verb or keyword matches.
# All standalone ordinary wishes keep the existing intent/discussion route.
# Supported frequency and habit phrases may be split in a related group.
_HABIT_OUTCOMES=frozenset((
    "eat fewer sweets","eat less sweets","eat less sugar","exercise more",
    "work out more","workout more","work out","workout","read more",
    "sleep better","drink more water","eat healthier","cook more meals at home",
))
_SPLIT_RELATED=re.compile(r"\s+and\s+(?:to\s+)?",re.I)
_WEEKLY=re.compile(
    r"(?P<activity>walk|exercise|run|cycle|read|work out|practice piano) "
    r"(?P<count>once|twice|(?:[1-7]|one|two|three|four|five|six|seven) times?) "
    r"(?:a|per|each) week",re.I,
)
_NUMBERS={"one":1,"two":2,"three":3,"four":4,"five":5,"six":6,"seven":7,
          "once":1,"twice":2}

def _weekly_fields(outcome):
    match=_WEEKLY.fullmatch(outcome)
    if match is None:
        return outcome,None
    activity=match["activity"].lower()
    raw=match["count"].lower().split()[0]
    count=int(raw) if raw.isdigit() else _NUMBERS[raw]
    times="time" if count==1 else "times"
    canonical=f"{activity.capitalize()} {count} {times} per week"
    if activity=="walk":
        from .goal_delegation_contracts import milestone_fields
        _,canonical,criterion=milestone_fields(count)
    else:
        criterion=f"Complete at least {count} {activity} session{'s' if count!=1 else ''} per week"
    return canonical,criterion

def _habit_draft(value):
    value=value.strip()
    if not value or len(value)>120 or _UNCERTAIN.search(value) or _COMPOUND.search(value):
        return None
    if value.casefold() in _HABIT_OUTCOMES:
        return GoalDraft(outcome=value)
    if _WEEKLY.fullmatch(value):
        outcome,criterion=_weekly_fields(value)
        return GoalDraft(outcome=outcome,criterion=criterion)
    return None


def _related_request(value):
    match=_RELATED_REQUEST.fullmatch(value)
    if match is None:
        return None
    body=match["outcomes"].strip()
    if _UNCERTAIN.search(body):
        return None
    parts=_SPLIT_RELATED.split(body)
    # A standalone desire is an intent signal, not a request to enter
    # Goal approval dialogue. Preserve the ordinary inference route and
    # its pending acts, even for an exactly recognized habit phrase.
    if not 2<=len(parts)<=MAX_RELATED_GOALS:
        return None
    # Do not split arbitrary coordinated verbs ("write and publish a
    # report") or partially accept a compound with an unsupported clause.
    drafts=tuple(_habit_draft(p) for p in parts)
    if any(d is None for d in drafts):
        return None
    if len({d.outcome.casefold() for d in drafts})!=len(drafts):
        return None
    return GoalDialogueAction("PROPOSE_GROUP",drafts=drafts)


# Whole-turn attributed reports, not a classifier of implicit success.
# A contextual reference is resolved only by the owner at response commit.
_REPORT=re.compile(
    r"For (?:my goal (?P<title>[^,;.!?\r\n\t]{1,120})|(?P<context>this goal)), "
    r"(?P<kind>I made progress|I hit an obstacle|I met my target): "
    r"(?P<detail>[^;!?\r\n\t]{3,180})",re.I)
_LEARNING=re.compile(
    r"What should I change for (?:my goal (?P<title>[^,;.!?\r\n\t]{1,120})|(?P<context>this goal))\??",
    re.I)

# Named Goal and explicitly current approach, not generic conversational
# praise/blame. A reported experience is not a reviewed outcome.
_FEEDBACK=re.compile(
    r"(?:Actually, )?For my goal (?P<title>[^,;.!?\r\n\t]{1,120}), "
    r"(?:my|the) current approach (?P<feedback>was helpful|was helpful but difficult|"
    r"was not helpful|made me uncomfortable)[.!]?",re.I)
_FEEDBACK_KINDS={"was helpful":"HELPFUL","was helpful but difficult":"MIXED",
                 "was not helpful":"UNHELPFUL","made me uncomfortable":"DISCOMFORT"}
APPROVE_FEEDBACK="Approve this strategy feedback."
DECLINE_FEEDBACK="Don't attach this feedback to that window."
_SUPPORT=re.compile(
    r"I(?:'m| am) struggling with my goal (?P<title>[^,;.!?\r\n\t]{1,120})[.!]?",re.I)

def parse_goal_dialogue(text: str) -> GoalDialogueAction | None:
    if not isinstance(text,str) or not 1<=len(text)<=300:
        return None
    value=text.strip().replace("’","'")
    if any(c in value for c in ("\r","\n","\t")):
        return None
    research=re.fullmatch(r"Should we research alternatives for my goal (?P<title>[^.;!?\r\n\t]{1,120})\??",value,re.I)
    if research and research["title"].strip():
        return GoalDialogueAction("RESEARCH_PROPOSAL",reference=research["title"].strip())
    feedback=_FEEDBACK.fullmatch(value)
    if feedback and feedback["title"].strip():
        return GoalDialogueAction("STRATEGY_FEEDBACK",reference=feedback["title"].strip(),
            feedback=_FEEDBACK_KINDS[feedback["feedback"].casefold()])
    support=_SUPPORT.fullmatch(value)
    if support and support["title"].strip():
        return GoalDialogueAction("LEARNING_SUPPORT",reference=support["title"].strip())
    if value.casefold().rstrip(".!")==APPROVE_FEEDBACK.casefold().rstrip(".!"):
        return GoalDialogueAction("APPROVE_STRATEGY_FEEDBACK")
    if value.casefold().rstrip(".!")==DECLINE_FEEDBACK.casefold().rstrip(".!"):
        return GoalDialogueAction("DECLINE_STRATEGY_FEEDBACK")
    report=_REPORT.fullmatch(value)
    if report:
        detail=report["detail"].strip().rstrip(".").strip()
        if len(detail)<3 or _UNCERTAIN.search(detail):
            return None
        kind={"i made progress":"REPORT_PROGRESS","i hit an obstacle":"REPORT_OBSTACLE",
              "i met my target":"REPORT_SUCCESS"}[report["kind"].casefold()]
        return GoalDialogueAction(kind,reference=report["title"].strip() if report["title"] else None)
    learning=_LEARNING.fullmatch(value)
    if learning:
        return GoalDialogueAction("LEARNING_RECALL",
            reference=learning["title"].strip() if learning["title"] else None)
    phrase=value.casefold().rstrip(".!")
    if phrase=="approve this goal":
        return GoalDialogueAction("APPROVE")
    if phrase=="don't save this goal" or phrase=="do not save this goal":
        return GoalDialogueAction("REJECT")
    if _COGNITIVE_REQUEST.fullmatch(value):
        return GoalDialogueAction("COGNITIVE_PROPOSE")
    if _CONTEXTUAL_REQUEST.fullmatch(value):
        return GoalDialogueAction("CONTEXTUAL_PROPOSE")
    criterion=_CRITERION.fullmatch(value)
    if criterion:
        content=criterion["criterion"].strip()
        if content and not _UNCERTAIN.search(content):
            return GoalDialogueAction("CRITERION",criterion=content)
        return None
    related=_related_request(value)
    if related is not None:
        return related
    match=_REQUEST.fullmatch(value)
    if not match:
        return None
    outcome=match["outcome"].strip()
    criterion=match["criterion"].strip() if match["criterion"] else None
    if (not outcome or _UNCERTAIN.search(outcome) or _COMPOUND.search(outcome)
            or (criterion is not None and (not criterion or _UNCERTAIN.search(criterion)))):
        return None
    # Preserve exact user-supplied criteria. Normalize only the bounded
    # recurring target when no explicit criterion was supplied.
    if criterion is None:
        outcome,criterion=_weekly_fields(outcome)
    kind="REFINE" if "change " in match["prefix"].casefold() else "PROPOSE"
    return GoalDialogueAction(kind,outcome,criterion)


class GoalCandidateView(BaseModel):
    """Read-only proposal history; approval availability is not authority."""
    model_config=ConfigDict(extra="forbid",frozen=True)
    goal_id:UUID
    version:int=Field(ge=1,le=12)
    conversation_id:UUID
    selection_generation:int
    source_turn_id:UUID
    proposal_turn_id:UUID
    proposal_response_id:UUID
    desired_outcome:str
    success_criterion:str|None
    horizon:Literal["OPEN"]
    status:Literal["PENDING","SUPERSEDED","REJECTED","APPROVED"]
    decision_turn_id:UUID|None
    approval_available:bool
    related_group_id:UUID|None=None
    related_position:int|None=Field(default=None,ge=1,le=MAX_RELATED_GOALS)
    related_count:int|None=Field(default=None,ge=2,le=MAX_RELATED_GOALS)
    contextual_signal_id:UUID|None=None
    contextual_reference_signal_id:UUID|None=None
    contextual_request_turn_id:UUID|None=None
    suggestion_origin_response_id:UUID|None=None
    suggestion_signal_id:UUID|None=None
    suggestion_confidence:float|None=Field(default=None,ge=0.85,le=1)
    cognitive_reflection_id:UUID|None=None
    cognitive_request_turn_id:UUID|None=None
    cognitive_proactive:bool=False
