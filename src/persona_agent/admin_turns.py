"""ADM-3A: bounded metadata-only views of already executed turns.

No reconstruction of prompts, new model calls, persona activation or inferred
causation. Existing Inspection guard owns every read and its audit.
"""
from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import Field

from .model_registry_contracts import Contract
from .diagnostics import (
    DiagnosticCode, DiagnosticDomain, DiagnosticOutcome, DiagnosticReason,
    DiagnosticRoute, ContextCategory, ProcessingDecision,
)
from .inspection import InspectionAction, _authorized_read
from .inspection_views import PageCursor, _page, _VIEWS, _event_metadata, _diagnostic_refs
from .observability import _read_turn_trace
from .tool_gateway import _DIRECT_MODEL, _DEFERRED_MODEL


class Cursor(Contract):
    at: datetime
    id: UUID


class PageRequest(Contract):
    before: Cursor | None = None


class TurnRow(Contract):
    turn_id: UUID
    conversation_id: UUID
    sequence: str
    status: str
    selection_generation: str
    created_at: datetime
    updated_at: datetime


class TurnPage(Contract):
    instance_id: UUID
    records: list[TurnRow] = Field(max_length=32)
    next_before: Cursor | None
    truncated: bool


class Entry(Contract):
    source: Literal["OWNER_TIMESTAMP", "EVENT", "DIAGNOSTIC", "DISPATCH", "OPERATION", "INTERPRETATION"]
    stage: str
    at: datetime
    ref_id: UUID
    association: Literal["TURN", "LINKED_OPERATION", "OWNER_EVENT"]
    trace_id: UUID | None = None
    turn_id: UUID | None = None
    response_id: UUID | None = None
    operation_id: UUID | None = None
    event_id: UUID | None = None
    dispatch_id: UUID | None = None
    correlation_id: UUID | None = None
    causation_id: UUID | None = None
    domain: DiagnosticDomain | None = None
    outcome: str | None = None
    reason: str | None = None
    route: DiagnosticRoute | None = None
    category: ContextCategory | None = None
    decision: ProcessingDecision | None = None
    duration_ms: str | None = None
    attempt: int | None = None


class Activation(Contract):
    record_id: UUID
    trace_id: UUID
    at: datetime
    domain: DiagnosticDomain
    code: DiagnosticCode
    category: ContextCategory | None
    decision: ProcessingDecision | None
    reason: DiagnosticReason
    outcome: DiagnosticOutcome
    attempt: int | None
    duration_ms: str | None


class IntentSignal(Contract):
    signal_id: UUID
    intent_kind: str
    confidence: float = Field(ge=0, le=1)
    epistemic_status: str
    proposal_status: str
    source_event_id: UUID
    source_response_id: UUID | None
    related_signal_id: UUID | None
    created_at: datetime


class ToolDependency(Contract):
    tool_call_id: UUID
    operation_id: UUID | None
    admission_state: str
    initial_reply_mode: Literal["DIRECT", "DEFERRED"] | None
    committed_reply_mode: Literal["DIRECT", "DEFERRED"] | None
    followup_state: str
    created_at: datetime
    operation_status: str | None
    execution_policy: str | None
    eligible_at: datetime | None
    claimed_at: datetime | None
    operation_created_at: datetime | None
    operation_updated_at: datetime | None
    attempt_count: int | None
    claim_generation: str | None


class CognitiveRange(Contract):
    operation_id: UUID
    start_sequence: str
    end_sequence: str
    created_at: datetime
    committed_at: datetime | None


class TurnTimeline(Contract):
    instance_id: UUID
    turn_id: UUID
    conversation_id: UUID
    sequence: str
    turn_status: str
    response_id: UUID | None
    response_status: str | None
    input_at: datetime
    output_ready_ms: float | None
    delivered_ms: float | None
    followup_delivered_ms: float | None
    first_token_ms: None = None
    observation_at: datetime
    entries: list[Entry] = Field(max_length=256)
    diagnostics_truncated: bool
    activation: list[Activation] = Field(max_length=100)
    activation_truncated: bool
    owner_event_limit_reached: bool
    dispatches_truncated: bool
    intent_signals: list[IntentSignal] = Field(max_length=16)
    intent_signals_truncated: bool
    tool_dependency: ToolDependency | None
    cognitive_ranges: list[CognitiveRange] = Field(max_length=32)
    cognitive_ranges_truncated: bool
    # The existing implementation has no general multi-level depth selector
    # or generic passive/delayed subsystem activation ledger.
    general_depth_policy: Literal["UNAVAILABLE"] = "UNAVAILABLE"
    passive_policy: Literal["UNAVAILABLE"] = "UNAVAILABLE"


def read_turn_access(connection, token, instance_id):
    """Small periodic reauthorization, without rebuilding a timeline."""
    return _authorized_read(connection, token, instance_id, InspectionAction.READ_METADATA,
                            lambda cur,identity: {"instance_id":identity.instance_id},
                            live_bound_consent=True)


def read_turn_page(connection, token, instance_id, request: PageRequest):
    before = PageCursor(request.before.at, request.before.id) if request.before else None

    def query(cur, identity):
        page = _page(cur, _VIEWS["turns"], identity, 32, before)
        return TurnPage(instance_id=identity.instance_id, records=[
            TurnRow(**{**row, "sequence":str(row["sequence"]),
                       "selection_generation":str(row["selection_generation"])})
            for row in page["records"]],
            next_before=(Cursor(at=page["next_before"].at,id=page["next_before"].id)
                         if page["next_before"] else None),truncated=page["truncated"])
    return _authorized_read(connection, token, instance_id, InspectionAction.READ_METADATA,
                            query, live_bound_consent=True)


def _ms(value):
    return str(value) if value is not None else None


# Keep the timeline stage page separate from high-cardinality component and
# retrieval-candidate detail. ADM-3B will expose actual candidate detail.
STAGE_CODES = [code.value for code in DiagnosticCode if code not in (
    DiagnosticCode.CONTEXT_COMPONENT, DiagnosticCode.RETRIEVAL_CANDIDATE,
    DiagnosticCode.RETRIEVAL_STAGE)]


def _diagnostic_entry(row, turn_id):
    return Entry(source="DIAGNOSTIC",stage=row["code"],at=row["recorded_at"],
        ref_id=row["record_id"],association="TURN" if row["turn_id"]==turn_id else "LINKED_OPERATION",
        trace_id=row["trace_id"],turn_id=row["turn_id"],response_id=row["response_id"],
        operation_id=row["operation_id"],event_id=row["event_id"],domain=row["domain"],
        outcome=row["outcome"],reason=row["reason"],route=row["route"],
        category=row["context_category"],decision=row["processing_decision"],
        duration_ms=_ms(row["duration_ms"]),attempt=row["attempt"])


def read_turn_timeline(connection, token, instance_id, turn_id):
    if type(turn_id) is not UUID:
        raise ValueError("invalid turn ID")

    def query(cur, identity):
        uid,iid = identity.user_id,identity.instance_id
        scope=(uid,iid)
        trace=_read_turn_trace(cur,uid,turn_id,instance_id=iid)
        cur.execute("SELECT clock_timestamp() AS now")
        observed=cur.fetchone()["now"]
        entries=[Entry(source="OWNER_TIMESTAMP",stage="INPUT_PERSISTED",at=trace.input_at,
                       ref_id=turn_id,turn_id=turn_id,association="TURN")]
        # Real owner timestamps, not timestamps reconstructed from latency.
        cur.execute("""SELECT response_id,generated_at,delivered_at FROM conversation_responses
                       WHERE user_id=%s AND instance_id=%s AND turn_id=%s AND response_id=%s""",
                    (*scope,turn_id,trace.response_id))
        response=cur.fetchone()
        if response:
            for field,stage in (("generated_at","OUTPUT_READY"),("delivered_at","DELIVERY_ACK")):
                if response[field] is not None and (field!="delivered_at" or trace.delivered_ms is not None):
                    entries.append(Entry(source="OWNER_TIMESTAMP",stage=stage,at=response[field],
                        ref_id=response["response_id"],response_id=response["response_id"],
                        turn_id=turn_id,association="TURN"))
        # Only the existing owner's correlated event IDs. No event payload.
        events=_event_metadata(cur,identity,ids=trace.event_ids)
        for event in events["records"]:
            entries.append(Entry(source="EVENT",stage=event["event_type"],at=event["recorded_at"],
                ref_id=event["event_id"],event_id=event["event_id"],association="OWNER_EVENT",
                correlation_id=event["correlation_id"],causation_id=event["causation_id"]))
        diagnostics=_diagnostic_refs(cur,identity,turn_id=turn_id,operation_id=trace.operation_id,
                                     limit=100,codes=STAGE_CODES)
        entries.extend(_diagnostic_entry(row,turn_id) for row in diagnostics["records"])
        activation=_diagnostic_refs(cur,identity,turn_id=turn_id,limit=100,codes=[
            DiagnosticCode.CONTEXT_COMPONENT.value,DiagnosticCode.RETRIEVAL_STAGE.value])
        activations=[Activation(record_id=r["record_id"],trace_id=r["trace_id"],at=r["recorded_at"],
            domain=r["domain"],code=r["code"],category=r["context_category"],
            decision=r["processing_decision"],reason=r["reason"],outcome=r["outcome"],
            attempt=r["attempt"],duration_ms=_ms(r["duration_ms"])) for r in activation["records"]]

        # Recorded admission and finish are not provider start or token time.
        # An operation linkage is explicit, never inferred from time proximity.
        cur.execute("""SELECT dispatch_id,source_kind,source_id,owner_result_id,
                       status,reason,created_at,finished_at,invocation_duration_ms
                       FROM model_dispatches WHERE user_id=%s AND instance_id=%s
                         AND ((source_kind='TURN' AND source_id=%s)
                              OR (source_kind='OPERATION' AND source_id=%s))
                       ORDER BY created_at,dispatch_id LIMIT 33""",(*scope,turn_id,trace.operation_id))
        dispatches=cur.fetchall()
        for d in dispatches[:32]:
            assoc="TURN" if d["source_kind"]=="TURN" else "LINKED_OPERATION"
            refs=dict(ref_id=d["dispatch_id"],dispatch_id=d["dispatch_id"],association=assoc,
                      turn_id=turn_id if assoc=="TURN" else None,
                      operation_id=trace.operation_id if assoc=="LINKED_OPERATION" else None,
                      response_id=d["owner_result_id"] if d["owner_result_id"] is not None
                                  and d["owner_result_id"]==trace.response_id else None)
            entries.append(Entry(source="DISPATCH",stage="DISPATCH_REJECTED" if d["status"]=="REJECTED"
                        else "DISPATCH_ADMITTED",at=d["created_at"],
                        outcome=d["status"] if d["status"]=="REJECTED" else None,
                        reason=d["reason"] if d["status"]=="REJECTED" else None,**refs))
            if d["finished_at"] is not None and d["status"]!="REJECTED":
                entries.append(Entry(source="DISPATCH",stage="DISPATCH_FINISHED",at=d["finished_at"],
                    outcome=d["status"],reason=d["reason"],duration_ms=_ms(d["invocation_duration_ms"]),**refs))

        # Source-linked tentative interpretation signals, not labels, raw
        # model candidates or numerical confidence invented by inspection.
        cur.execute("""SELECT signal_id,intent_kind,confidence,epistemic_status,proposal_status,
                       source_event_id,source_response_id,related_signal_id,created_at
                       FROM conversation_intent_signals WHERE user_id=%s AND instance_id=%s AND turn_id=%s
                       ORDER BY created_at,signal_id LIMIT 17""",(*scope,turn_id))
        signals=cur.fetchall()
        for s in signals[:16]:
            entries.append(Entry(source="INTERPRETATION",stage="INTENT_SIGNAL_RECORDED",
                at=s["created_at"],ref_id=s["signal_id"],turn_id=turn_id,
                response_id=s["source_response_id"],event_id=s["source_event_id"],association="TURN"))
        # The existing tool owner uses these exact response identities to
        # reconcile direct vs deferred replies. Never return raw model_id.
        cur.execute("""SELECT c.tool_call_id,c.operation_id,c.admission_state,c.initial_reply_mode,
                       CASE WHEN r.model_id=%s THEN 'DIRECT' WHEN r.model_id=%s THEN 'DEFERRED'
                            ELSE NULL END AS committed_reply_mode,c.followup_state,c.created_at,
                       o.status AS operation_status,o.execution_policy,o.eligible_at,o.claimed_at,
                       o.created_at AS operation_created_at,o.updated_at AS operation_updated_at,
                       o.attempt_count,o.claim_generation
                       FROM conversation_tool_calls c LEFT JOIN operations o
                         ON o.operation_id=c.operation_id AND o.user_id=c.user_id AND o.instance_id=c.instance_id
                       LEFT JOIN conversation_responses r
                         ON r.turn_id=c.turn_id AND r.user_id=c.user_id AND r.instance_id=c.instance_id
                       WHERE c.user_id=%s AND c.instance_id=%s AND c.turn_id=%s""",
                    (_DIRECT_MODEL,_DEFERRED_MODEL,*scope,turn_id))
        tool=cur.fetchone()
        dependency=None
        if tool:
            dependency=ToolDependency(**{**tool,"claim_generation":_ms(tool["claim_generation"])})
            entries.append(Entry(source="OPERATION",stage="TOOL_CALL_RECORDED",at=tool["created_at"],
                ref_id=tool["tool_call_id"],turn_id=turn_id,operation_id=tool["operation_id"],association="TURN"))
            if tool["operation_id"] is not None:
                for key,stage in (("operation_created_at","OPERATION_CREATED"),("claimed_at","RECORDED_CLAIM")):
                    if tool[key] is not None:
                        entries.append(Entry(source="OPERATION",stage=stage,at=tool[key],
                            ref_id=tool["operation_id"],operation_id=tool["operation_id"],association="LINKED_OPERATION"))
        cur.execute("""SELECT operation_id,start_sequence,end_sequence,created_at,committed_at
                       FROM cognitive_jobs WHERE user_id=%s AND instance_id=%s AND conversation_id=%s
                         AND start_sequence<=%s AND end_sequence>=%s
                       ORDER BY created_at DESC,operation_id DESC LIMIT 33""",
                    (*scope,trace.conversation_id,trace.sequence,trace.sequence))
        jobs=cur.fetchall()
        entries.sort(key=lambda e:(e.at,e.source,str(e.ref_id),e.stage))
        return TurnTimeline(instance_id=iid,turn_id=turn_id,conversation_id=trace.conversation_id,
            sequence=str(trace.sequence),turn_status=trace.turn_status,response_id=trace.response_id,
            response_status=trace.response_status,input_at=trace.input_at,output_ready_ms=trace.output_ready_ms,
            delivered_ms=trace.delivered_ms,followup_delivered_ms=trace.followup_delivered_ms,observation_at=observed,
            entries=entries,diagnostics_truncated=diagnostics["truncated"],activation=activations,
            activation_truncated=activation["truncated"],owner_event_limit_reached=len(trace.event_ids)==32,
            dispatches_truncated=len(dispatches)>32,
            intent_signals=[IntentSignal(**s) for s in signals[:16]],intent_signals_truncated=len(signals)>16,
            tool_dependency=dependency,cognitive_ranges=[CognitiveRange(**{**j,"start_sequence":str(j["start_sequence"]),
                "end_sequence":str(j["end_sequence"])}) for j in jobs[:32]],cognitive_ranges_truncated=len(jobs)>32)
    return _authorized_read(connection,token,instance_id,InspectionAction.READ_METADATA,
                            query,live_bound_consent=True)
