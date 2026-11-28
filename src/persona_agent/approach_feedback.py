"""Relationship-owned later feedback, never a causal estimate or preference.

V1 uses narrow authenticated adjacent reports. The reported referent must
match a delivered descriptor; non-approach and unknown reports remain
distinct. No suitability update, mood/goal mutation, model or scheduler.
"""
from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from uuid import UUID

from psycopg import Connection
from psycopg.rows import dict_row

from .affect_events import write_domain_event
from .contracts import TrustedActor
from .conversation_contracts import StaleHistoricalContext
from .operation_contracts import require_idle
from .runtime import PermissionDenied


Target = Literal["RESPONSE_LENGTH","RESPONSE_STRUCTURE","CONTENT_ACCURACY","TASK_OUTCOME","UNKNOWN"]
Status = Literal["ATTRIBUTED","UNKNOWN","CONTRADICTORY"]
Outcome = Literal["POSITIVE","NEGATIVE","UNKNOWN","CONTRADICTORY"]
Direction = Literal["SHORTER","LONGER","NONE"]
METHOD_VERSION=1


@dataclass(frozen=True)
class FeedbackSignal:
    target: Target
    outcome: Outcome
    direction: Direction = "NONE"
    required_length: str | None = None
    required_structure: str | None = None


@dataclass(frozen=True)
class FeedbackAttribution:
    reported_target: Target
    attribution_status: Status
    outcome: Outcome
    direction: Direction = "NONE"


@dataclass(frozen=True)
class ApproachFeedbackEvidence:
    feedback_turn_id: UUID
    user_id: UUID
    instance_id: UUID
    conversation_id: UUID
    response_id: UUID
    feedback_event_id: UUID
    attribution_event_id: UUID
    control_version: int
    reset_generation: int
    method_version: int
    reported_target: Target
    attribution_status: Status
    outcome: Outcome
    direction: Direction
    recorded_at: datetime
    source_turn_id: UUID
    delivery_event_id: UUID
    approach_method_version: int
    origin: str
    request_kind: str
    length_band: str
    structure: str
    character_count: int


_SHORTER=FeedbackSignal("RESPONSE_LENGTH","NEGATIVE","SHORTER")
_LONGER=FeedbackSignal("RESPONSE_LENGTH","NEGATIVE","LONGER")
_RIGHT=FeedbackSignal("RESPONSE_LENGTH","POSITIVE")
_NUMBERED_POS=FeedbackSignal("RESPONSE_STRUCTURE","POSITIVE",required_structure="NUMBERED_LIST")
_NUMBERED_NEG=FeedbackSignal("RESPONSE_STRUCTURE","NEGATIVE",required_structure="NUMBERED_LIST")
_UNKNOWN=FeedbackSignal("UNKNOWN","UNKNOWN")

_REPORTS={
    "that was too long":_SHORTER,
    "that answer was too long":_SHORTER,
    "that was too short":_LONGER,
    "that answer was too short":_LONGER,
    "that was the right length":_RIGHT,
    "that answer was the right length":_RIGHT,
    "i prefer these shorter answers":FeedbackSignal("RESPONSE_LENGTH","POSITIVE",required_length="SHORT"),
    "the numbered steps made it easier to follow":_NUMBERED_POS,
    "the numbered steps made it harder to follow":_NUMBERED_NEG,
    "i prefer this answer without numbered steps":FeedbackSignal(
        "RESPONSE_STRUCTURE","POSITIVE",required_structure="NO_NUMBERED_LIST"),
    "that explanation was incorrect":FeedbackSignal("CONTENT_ACCURACY","NEGATIVE"),
    "that answer was incorrect":FeedbackSignal("CONTENT_ACCURACY","NEGATIVE"),
    "that explanation was correct":FeedbackSignal("CONTENT_ACCURACY","POSITIVE"),
    "that answer was correct":FeedbackSignal("CONTENT_ACCURACY","POSITIVE"),
    "the steps worked":FeedbackSignal("TASK_OUTCOME","POSITIVE"),
    "the steps didn't work":FeedbackSignal("TASK_OUTCOME","NEGATIVE"),
    "the steps did not work":FeedbackSignal("TASK_OUTCOME","NEGATIVE"),
    "that answer was both too long and too short":FeedbackSignal("RESPONSE_LENGTH","CONTRADICTORY"),
    "thanks":_UNKNOWN,
    "thank you":_UNKNOWN,
    "that helped":_UNKNOWN,
    "that was helpful":_UNKNOWN,
    "that was not helpful":_UNKNOWN,
}


def classify_approach_feedback(text: str) -> FeedbackSignal | None:
    """Exact report only, not a classifier of arbitrary conversation.

    Quotes, questions, hypothetical statements, compound requests and
    unsolicited silence cannot create evidence. Current user preferences
    continue to be handled independently by the existing owner.
    """
    if not 1<=len(text)<=200 or "\n" in text or "\r" in text:
        return None
    normalized=text.strip().replace("’","'").casefold().rstrip("!.").strip()
    return _REPORTS.get(normalized)


def attribute_feedback(signal: FeedbackSignal, *, length_band: str,
                       structure: str) -> FeedbackAttribution:
    """Attribute what the user explicitly reports, not actual causation.

    A too-long report can refer to an objectively short answer; the user's
    experience is not a universal threshold. Explicit claims about a
    specific descriptor require matching observed evidence. No attribution
    may imply a durable preference or task/Memory owner mutation.
    """
    if (signal.outcome=="UNKNOWN"
            or (signal.required_length is not None and signal.required_length!=length_band)
            or (signal.required_structure is not None and signal.required_structure!=structure)):
        return FeedbackAttribution(signal.target,"UNKNOWN","UNKNOWN")
    if signal.outcome=="CONTRADICTORY":
        return FeedbackAttribution(signal.target,"CONTRADICTORY","CONTRADICTORY")
    return FeedbackAttribution(signal.target,"ATTRIBUTED",signal.outcome,signal.direction)


def stage_approach_feedback(cur,event,source:dict) -> bool:
    """Existing Relationship observer transaction; no independent authority.

    Caller already holds selected-persona SHARE and Relationship state lock,
    and has observed the historical read fence. Ordinary non-feedback input
    exits before SQL. Current control must equal the feedback ingress stamp;
    delayed processing after a disable/enable or reset cannot revive it.
    """
    signal=classify_approach_feedback(source["input_text"])
    if signal is None:
        return False
    if event.event_type!="conversation.user_text.received.v1" or event.trust_level!="AUTHENTICATED_USER":
        raise PermissionDenied("approach feedback requires authenticated text")
    cur.execute("""SELECT * FROM current_approach_feedback_context
                   WHERE user_id=%s AND instance_id=%s AND conversation_id=%s
                     AND feedback_turn_id=%s AND feedback_event_id=%s
                     AND feedback_control_version=current_control_version""",
                (event.user_id,event.instance_id,source["conversation_id"],
                 source["turn_id"],event.event_id))
    row=cur.fetchone()
    if row is None:
        return False
    cur.execute("""SELECT 1 FROM relationship_approach_feedback
                   WHERE user_id=%s AND instance_id=%s
                     AND (feedback_turn_id=%s OR response_id=%s)""",
                (event.user_id,event.instance_id,source["turn_id"],row["response_id"]))
    if cur.fetchone() is not None:
        return False
    result=attribute_feedback(signal,length_band=row["length_band"],structure=row["structure"])
    event_id=write_domain_event(
        cur,user_id=event.user_id,instance_id=event.instance_id,domain="relationship",
        event_type="relationship.approach_feedback.recorded.v1",
        source_id="relationship.approach_feedback.v1",trust_level="TRUSTED_PLATFORM",
        causation_id=event.event_id,
        payload={"feedback_turn_id":str(source["turn_id"]),"response_id":str(row["response_id"]),
                 "reported_target":result.reported_target,"attribution_status":result.attribution_status,
                 "outcome":result.outcome,"direction":result.direction,"method_version":METHOD_VERSION,
                 "epistemic_status":"USER_REPORTED"},
    )
    cur.execute("""INSERT INTO relationship_approach_feedback(
                       feedback_turn_id,user_id,instance_id,conversation_id,response_id,
                       feedback_event_id,attribution_event_id,control_version,reset_generation,
                       method_version,reported_target,attribution_status,outcome,direction)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                (source["turn_id"],event.user_id,event.instance_id,source["conversation_id"],
                 row["response_id"],event.event_id,event_id,row["feedback_control_version"],
                 row["reset_generation"],METHOD_VERSION,result.reported_target,
                 result.attribution_status,result.outcome,result.direction))
    return True


def require_current_approach_feedback(cur,user_id,instance_id,feedback_turn_id):
    """Late read under the existing historical fence and selection SHARE.

    If expiry or another dependency invalidates staged attribution, roll
    back the observer transaction including its event/outbox and retry.
    No locks acquired after the existing historical scope fence.
    """
    cur.execute("""SELECT 1 FROM current_relationship_approach_feedback
                   WHERE user_id=%s AND instance_id=%s AND feedback_turn_id=%s""",
                (user_id,instance_id,feedback_turn_id))
    if cur.fetchone() is None:
        raise StaleHistoricalContext("approach feedback evidence changed before commit")


def read_approach_feedback(connection:Connection,actor:TrustedActor,instance_id:UUID,
                           feedback_turn_id:UUID) -> ApproachFeedbackEvidence | None:
    """Scoped local inspection only; no application grant or adaptation API."""
    require_idle(connection)
    if type(actor) is not TrustedActor or actor.application_session_id is not None:
        raise PermissionDenied("approach feedback inspection requires local authenticated user")
    with connection.transaction(),connection.cursor(row_factory=dict_row) as cur:
        cur.execute("SELECT 1 FROM persona_instances WHERE user_id=%s AND id=%s",
                    (actor.user_id,instance_id))
        if cur.fetchone() is None:
            raise PermissionDenied("approach feedback inspection outside authenticated scope")
        cur.execute("""SELECT revision FROM historical_recall_revisions
                       WHERE user_id=%s AND instance_id=%s FOR SHARE""",
                    (actor.user_id,instance_id))
        if cur.fetchone() is None:
            return None
        cur.execute("""SELECT version FROM predictive_learning_controls
                       WHERE user_id=%s AND instance_id=%s FOR SHARE""",
                    (actor.user_id,instance_id))
        if cur.fetchone() is None:
            return None
        cur.execute("""SELECT * FROM current_relationship_approach_feedback
                       WHERE user_id=%s AND instance_id=%s AND feedback_turn_id=%s""",
                    (actor.user_id,instance_id,feedback_turn_id))
        row=cur.fetchone()
        return ApproachFeedbackEvidence(**row) if row is not None else None
