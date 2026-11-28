"""Conversation-owned delivered text observations, not learned approaches.

Only simple measurable descriptors are supported. Intent, empathy, humor,
teaching quality, effectiveness and attribution are not inferred.
"""
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
import re
from typing import Literal
from uuid import UUID

from psycopg import Connection
from psycopg.rows import dict_row

from .contracts import TrustedActor
from .operation_contracts import require_idle
from .runtime import PermissionDenied


RequestKind = Literal["EXPLANATION_REQUEST", "HOW_TO_REQUEST", "UNKNOWN"]
LengthBand = Literal["SHORT", "MEDIUM", "LONG"]
Structure = Literal["NUMBERED_LIST", "NO_NUMBERED_LIST", "UNKNOWN"]
Origin = Literal["MODEL_FINAL", "HOST_ADJUSTED"]
METHOD_VERSION = 1


@dataclass(frozen=True)
class ApproachDescriptors:
    request_kind: RequestKind
    character_count: int
    length_band: LengthBand
    structure: Structure


@dataclass(frozen=True)
class DeliveredApproachEvidence:
    response_id: UUID
    user_id: UUID
    instance_id: UUID
    conversation_id: UUID
    source_turn_id: UUID
    source_event_id: UUID
    delivery_event_id: UUID
    control_version: int
    reset_generation: int
    method_version: int
    origin: Origin
    request_kind: RequestKind
    character_count: int
    length_band: LengthBand
    structure: Structure
    response_sha256: str
    observed_at: datetime


def describe_approach(input_text: str, final_text: str) -> ApproachDescriptors:
    """V1 observable text surface, not a semantic approach classifier.

    Length bands are provisional character counts, not sentence or speech
    duration limits. Numbered-list detection is deliberately narrow; code,
    quotation and ambiguous numbered syntax abstain. A request category
    alone never establishes comparable contexts or user preference.
    """
    if not 1 <= len(final_text) <= 12000:
        raise ValueError("invalid final response size")
    request: RequestKind = "UNKNOWN"
    if 1 <= len(input_text) <= 220 and "\n" not in input_text and "\r" not in input_text:
        value=input_text.strip().casefold()
        if re.fullmatch(r"(?:please )?explain [^\r\n]+",value):
            request="EXPLANATION_REQUEST"
        elif re.fullmatch(r"(?:how do i|how can i|how to) [^\r\n]+",value):
            request="HOW_TO_REQUEST"
    count=len(final_text)
    length: LengthBand = "SHORT" if count<=240 else "MEDIUM" if count<=800 else "LONG"
    structure: Structure = "NO_NUMBERED_LIST"
    if any(token in final_text for token in ("\x60", "~~~", "<", ">", '"', "“", "”")):
        structure="UNKNOWN"
    else:
        numbers=[m.group(1) for m in re.finditer(r"(?m)^[ \t]{0,3}([0-9]{1,3})[.)][ \t]+\S",final_text)]
        if numbers:
            structure=("NUMBERED_LIST" if len(numbers)>=2
                       and numbers==[str(n) for n in range(1,len(numbers)+1)]
                       else "UNKNOWN")
    return ApproachDescriptors(request,count,length,structure)


def capture_approach_origin(cur,user_id,instance_id,turn_id,*,adjusted:bool) -> Origin | None:
    """Generation marker only; no descriptors or delivered observation.

    Ingress already pinned a live authenticated text input under selection
    SHARE. Commit holds the same selection gate. Equality of versions
    excludes preparation across disable/re-enable even in the same reset
    generation. No backfill or new inference.
    """
    cur.execute("""SELECT 1 FROM predictive_input_admissions a
                   JOIN predictive_learning_controls c
                     ON c.user_id=a.user_id AND c.instance_id=a.instance_id
                   WHERE a.turn_id=%s AND a.user_id=%s AND a.instance_id=%s
                     AND c.learning_enabled AND c.version=a.admitted_control_version
                     AND c.reset_generation=a.reset_generation""",
                (turn_id,user_id,instance_id))
    if cur.fetchone() is None:
        return None
    return "HOST_ADJUSTED" if adjusted else "MODEL_FINAL"


def record_delivered_approach(cur,*,user_id,instance_id,response_id,delivery_event_id) -> bool:
    """Only on the first successful text ACK, in its existing transaction.

    Selection -> Conversation -> response -> existing lineage read fence
    are already held. No new owner lock or model call. Governance transitions
    need selection UPDATE; Memory source invalidation needs the scope revision
    UPDATE. Failure of an optional eligibility predicate omits evidence,
    without rejecting ordinary delivery. No learned state is mutated.
    """
    cur.execute("""SELECT r.response_id,r.conversation_id,r.turn_id,r.response_text,
                          r.approach_capture_origin,t.input_text,a.source_event_id,
                          a.admitted_control_version,a.reset_generation
                   FROM conversation_responses r
                   JOIN conversation_turns t ON t.turn_id=r.turn_id
                     AND t.conversation_id=r.conversation_id
                     AND t.user_id=r.user_id AND t.instance_id=r.instance_id
                   JOIN predictive_input_admissions a ON a.turn_id=t.turn_id
                     AND a.user_id=t.user_id AND a.instance_id=t.instance_id
                     AND a.source_event_id=t.source_input_event_id
                   JOIN predictive_learning_controls c ON c.user_id=a.user_id AND c.instance_id=a.instance_id
                     AND c.learning_enabled AND c.version=a.admitted_control_version
                     AND c.reset_generation=a.reset_generation
                   JOIN conversation_response_raw_lineage raw ON raw.response_id=r.response_id
                     AND raw.user_id=r.user_id AND raw.instance_id=r.instance_id
                     AND raw.conversation_id=r.conversation_id
                   JOIN events e ON e.event_id=%s AND e.user_id=r.user_id AND e.instance_id=r.instance_id
                   WHERE r.response_id=%s AND r.user_id=%s AND r.instance_id=%s
                     AND r.delivery_status='DELIVERED' AND r.delivered_at IS NOT NULL
                     AND r.approach_capture_origin IS NOT NULL AND NOT r.knowledge_excerpt
                     AND raw.reusable AND NOT raw.legacy_unbound AND raw.source_turn_ids=ARRAY[t.turn_id]
                     AND e.event_type='conversation.response.delivered.v1'
                     AND e.trust_level='AUTHENTICATED_USER'
                     AND e.payload->>'response_id'=r.response_id::text
                     AND e.payload->>'turn_id'=r.turn_id::text AND NOT (e.payload ? 'output_modality')
                     AND NOT EXISTS (SELECT 1 FROM conversation_response_lineage l
                         WHERE l.response_id=r.response_id AND l.user_id=r.user_id AND l.instance_id=r.instance_id)
                     AND NOT EXISTS (SELECT 1 FROM speech_clips s WHERE s.response_id=r.response_id)
                     AND predictive_fence_current(r.user_id,r.instance_id,c.version,c.reset_generation,ARRAY[t.turn_id])
                     AND response_lineage_current(r.response_id,r.user_id,r.instance_id)""",
                (delivery_event_id,response_id,user_id,instance_id))
    row=cur.fetchone()
    if row is None:
        return False
    desc=describe_approach(row["input_text"],row["response_text"])
    digest=sha256(row["response_text"].encode("utf-8")).hexdigest()
    cur.execute("""INSERT INTO conversation_approach_observations(
                       response_id,user_id,instance_id,conversation_id,source_turn_id,source_event_id,
                       delivery_event_id,control_version,reset_generation,method_version,origin,
                       request_kind,character_count,length_band,structure,response_sha256)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                   ON CONFLICT(response_id) DO NOTHING RETURNING response_id""",
                (response_id,user_id,instance_id,row["conversation_id"],row["turn_id"],row["source_event_id"],
                 delivery_event_id,row["admitted_control_version"],row["reset_generation"],METHOD_VERSION,
                 row["approach_capture_origin"],desc.request_kind,desc.character_count,
                 desc.length_band,desc.structure,digest))
    return cur.fetchone() is not None


def read_delivered_approach(connection:Connection,actor:TrustedActor,instance_id:UUID,
                            response_id:UUID) -> DeliveredApproachEvidence | None:
    """Authenticated local, scoped current-only metadata inspection.

    No application management/read grant or historical export is added.
    The read cannot be used as a later owner-write permit; F2.4 must fence
    its own attribution transaction. No missing/unknown evidence is negative.
    """
    require_idle(connection)
    if type(actor) is not TrustedActor or actor.application_session_id is not None:
        raise PermissionDenied("approach inspection requires local authenticated user")
    with connection.transaction(),connection.cursor(row_factory=dict_row) as cur:
        cur.execute("SELECT 1 FROM persona_instances WHERE user_id=%s AND id=%s",
                    (actor.user_id,instance_id))
        if cur.fetchone() is None:
            raise PermissionDenied("approach inspection outside authenticated scope")
        # Memory then Governance, matching predictive owner/output checks.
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
        cur.execute("""SELECT * FROM current_delivered_approach_evidence
                       WHERE user_id=%s AND instance_id=%s AND response_id=%s""",
                    (actor.user_id,instance_id,response_id))
        row=cur.fetchone()
        return DeliveredApproachEvidence(**row) if row is not None else None
