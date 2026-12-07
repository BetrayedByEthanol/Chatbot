"""Whole-turn guided procedure dialogue; no implicit tool or completion authority."""
from dataclasses import dataclass
import re
ROUTE_ID="conversation.procedure_guidance.v1"
@dataclass(frozen=True)
class GuidanceAction:
    kind: str
    title: str | None=None
    detail: str | None=None
    cause: str | None=None
    contextual: bool=False

_NAMED=re.compile(r"(?P<action>guide me through|continue review of|continue|resume|pause|cancel) procedure:\s*(?P<title>[^.!?;\r\n\t]{1,120})[.!]?",re.I)
_ACTIONS={
    "next":"NEXT","continue":"NEXT","repeat":"REPEAT","back":"BACK","skip":"SKIP",
    "continue review":"CONTINUE_REVIEW",
    "clarify":"CLARIFY","pause":"PAUSE","resume":"RESUME","cancel":"CANCEL",
    "next step":"NEXT","repeat step":"REPEAT","repeat this step":"REPEAT",
    "previous step":"BACK","back one step":"BACK","skip step":"SKIP",
    "skip this step":"SKIP","clarify step":"CLARIFY","clarify this step":"CLARIFY",
    "pause this procedure":"PAUSE","resume this procedure":"RESUME","cancel this procedure":"CANCEL",
    "confirm procedure pause":"CONFIRM_PAUSE","confirm procedure resume":"CONFIRM_RESUME",
    "confirm procedure cancellation":"CONFIRM_CANCEL",
    "i tried this step":"ATTEMPTED","i completed this step":"USER_REPORTED_DONE",
    "i confirm this step passed its check":"USER_CONFIRMED",
    "review the optional step":"BRANCH_REVIEW",
    "confirm including the optional step":"CONFIRM_BRANCH_INCLUDE",
    "confirm skipping the optional step":"CONFIRM_BRANCH_SKIP",
    "help diagnose this step":"DIAGNOSE",
    "confirm correcting this step":"CONFIRM_CORRECTION",
}
_OBSTACLE=re.compile(r"this step (?P<kind>failed|is blocked): (?P<detail>[^;\r\n\t]{10,250})",re.I)

_BRANCH=re.compile(r"(?P<choice>include|skip) the optional step because (?P<detail>[^;?\r\n\t]{10,250})",re.I)
_NATURAL_OBSTACLE=re.compile(r"(?P<kind>i couldn't complete this step because|i could not complete this step because|i am blocked on this step because|i'm blocked on this step because) (?P<detail>[^;?\r\n\t]{10,250})",re.I)
_CAUSE=re.compile(r"the failure was caused by (?P<cause>incorrect input|the environment|an incomplete action|a method mismatch|an incorrect success check|an unknown cause): (?P<detail>[^;?\r\n\t]{10,250})",re.I)
_CORRECTION=re.compile(r"correct this step: (?P<detail>[^;!?\r\n\t]{10,250})",re.I)
_CAUSES={"incorrect input":"INCORRECT_INPUT","the environment":"ENVIRONMENT",
         "an incomplete action":"INCOMPLETE_USER_ACTION","a method mismatch":"METHOD_MISMATCH",
         "an incorrect success check":"INVALID_SUCCESS_CRITERIA","an unknown cause":"UNDETERMINED"}

def parse_guidance(text: str) -> GuidanceAction | None:
    if not isinstance(text,str) or not 1<=len(text)<=300:
        return None
    text=text.strip().replace("’","'")
    if any(c in text for c in ("\r","\n","\t")):
        return None
    named=_NAMED.fullmatch(text)
    if named:
        title=named["title"].strip()
        if not title:
            return None
        kind={"guide me through":"NEXT","continue review of":"CONTINUE_REVIEW","continue":"NEXT","resume":"RESUME",
              "pause":"PAUSE","cancel":"CANCEL"}[named["action"].casefold()]
        return GuidanceAction(kind,title=title)
    for regex in (_BRANCH,_CAUSE,_NATURAL_OBSTACLE):
        match=regex.fullmatch(text)
        if match:
            detail=match["detail"].strip()
            if len(detail)<10:
                return None
            if regex is _BRANCH:
                return GuidanceAction("BRANCH_"+match["choice"].upper(),detail=detail)
            if regex is _CAUSE:
                return GuidanceAction("DIAGNOSIS_REPORT",detail=detail,
                                      cause=_CAUSES[match["cause"].casefold()])
            kind="BLOCKED" if "blocked" in match["kind"].casefold() else "FAILED"
            return GuidanceAction(kind,detail=detail)
    correction=_CORRECTION.fullmatch(text)
    if correction and len(correction["detail"].strip())>=10:
        return GuidanceAction("CORRECTION",detail=correction["detail"].strip())
    obstacle=_OBSTACLE.fullmatch(text)
    if obstacle:
        detail=obstacle["detail"].strip()
        if len(detail)<10:
            return None
        return GuidanceAction("FAILED" if obstacle["kind"].casefold()=="failed" else "BLOCKED",detail=detail)
    # Questions, quoted commands, hypotheticals, and bare 'yes/done' abstain.
    kind=_ACTIONS.get(text.casefold().rstrip(".!"))
    return GuidanceAction(kind) if kind else None

CONFIRMATION={"PAUSE":"Confirm procedure pause.","RESUME":"Confirm procedure resume.",
              "CANCEL":"Confirm procedure cancellation."}
STEP_REPORTS=frozenset({"ATTEMPTED","USER_REPORTED_DONE","USER_CONFIRMED","FAILED","BLOCKED"})


# Deictic statements are never standalone owner commands. Only an adjacent,
# current delivered USER instruction can give them an unambiguous referent.
_SHORT_REPORTS={
    "i did it":"USER_REPORTED_DONE","i finished it":"USER_REPORTED_DONE",
    "i tried it":"ATTEMPTED",
}
_SHORT_OBSTACLE=re.compile(
    r"(?P<kind>it didn't work because|it did not work because|"
    r"i couldn't do it because|i could not do it because|"
    r"i'm stuck because|i am stuck because) (?P<detail>[^;!?\r\n\t]{10,250})",re.I)

# A diagnostic observation is not a classified cause. Only a current
# delivered diagnostic question may give this generic statement meaning.
_OBSERVATION=re.compile(
    r"(?:i noticed|i observed|i'm not sure why it failed, but|i am not sure why it failed, but) "
    r"(?P<detail>[^;!?\r\n\t]{10,250})",re.I)

def parse_contextual_guidance(text: str) -> GuidanceAction | None:
    if not isinstance(text,str) or not 1<=len(text)<=300:
        return None
    text=text.strip().replace("’","'")
    if any(c in text for c in ("\r","\n","\t")):
        return None
    kind=_SHORT_REPORTS.get(text.casefold().rstrip(".!"))
    if kind:
        return GuidanceAction(kind,contextual=True)
    observation=_OBSERVATION.fullmatch(text)
    if observation and len(observation["detail"].strip())>=10:
        return GuidanceAction("DIAGNOSIS_REPORT",detail=observation["detail"].strip(),
                              cause="UNDETERMINED",contextual=True)
    match=_SHORT_OBSTACLE.fullmatch(text)
    if not match:
        return None
    detail=match["detail"].strip()
    if len(detail)<10:
        return None
    return GuidanceAction("BLOCKED" if "stuck" in match["kind"].casefold() else "FAILED",
                          detail=detail,contextual=True)
