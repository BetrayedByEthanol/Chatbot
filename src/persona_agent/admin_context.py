"""ADM-D7–D10: read existing context and dispatch evidence, never rerun it."""
from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import Field, model_validator

from .application_contracts import InspectionContent
from .conversation_contracts import StaleConversation
from .diagnostics import ContextCategory, DiagnosticCode, DiagnosticReason, ProcessingDecision, RetrievalSource
from .inspection import InspectionAction, _authorized_read
from .inspection_views import _diagnostic_refs
from .memory_read_policy import (capture_historical_read_fence, require_historical_read_fence,
    eligible_record_sql, eligible_episode_source_sql)
from .model_admission import dispatch_metadata
from .model_registry_contracts import Contract, RoutingMode, Workload, ModelCapability, DataClass
from .observability import _read_turn_trace
from .runtime import PermissionDenied, VersionConflict


class Processing(Contract):
    record_id: UUID
    trace_id: UUID
    response_id: UUID | None
    recorded_at: datetime
    code: DiagnosticCode
    category: ContextCategory | None
    decision: ProcessingDecision | None
    reason: DiagnosticReason
    source_type: RetrievalSource | None
    source_id: UUID | None
    rank: int | None
    score_millionths: int | None
    chars: int | None
    budget_chars: int | None
    message_count: int | None
    attempt: int | None


class Allocation(Contract):
    version: Literal[1]
    unit: Literal["characters"]
    basis: Literal["OWNER_COMPONENTS","MESSAGE_ROLES"]
    message_count: int = Field(ge=0)
    message_chars: int = Field(ge=0)
    schema_chars: int = Field(ge=0)
    categories: dict[str,int]
    category_limits_chars: dict[str,int]

    @model_validator(mode="after")
    def exact(self):
        names={c.value for c in ContextCategory}
        extra={"UNATTRIBUTED_SYSTEM","GATEWAY_ENRICHMENT","ROLE_SYSTEM","ROLE_USER","ROLE_ASSISTANT"}
        if (not self.categories.keys()<=names|extra
            or not self.category_limits_chars.keys()<=names
            or any(v<0 for v in (*self.categories.values(),*self.category_limits_chars.values()))
            or sum(self.categories.values())!=self.message_chars):
            raise ValueError("invalid recorded allocation")
        return self


DecisionReason = Literal["ELIGIBLE","NO_POLICY","DISABLED","PROVIDER_DISABLED","PROFILE_DISABLED",
    "WORKLOAD_DENIED","CAPABILITY_MISSING","DATA_DENIED","PERSONA_RESTRICTED","CONTEXT_LIMIT",
    "OUTPUT_LIMIT","UNSUPPORTED","APPROVED_MODEL_MISMATCH","CAPACITY","SELECTED","LOWER_PREFERENCE","BUDGET"]


class Candidate(Contract):
    profile_id: UUID
    provider_id: UUID
    reason: DecisionReason
    optional_enrichment: DecisionReason | None = None


class Dispatch(Contract):
    dispatch_id: UUID
    source_kind: Literal["TURN","OPERATION"]
    source_id: UUID
    registry_revision: str | None
    budget_policy_revision: str | None
    profile_id: UUID | None
    provider_id: UUID | None
    workload: Workload | None
    capability: ModelCapability
    data_class: DataClass
    routing_mode: RoutingMode | None
    decisions: list[Candidate] = Field(max_length=32)
    status: Literal["ACTIVE","REJECTED","SUCCEEDED","FAILED","STOPPED"]
    reason: str = Field(max_length=64)
    created_at: datetime
    finished_at: datetime | None
    owner_committed_at: datetime | None
    owner_result_id: UUID | None
    exact_response_link: bool
    context_chars: int
    output_tokens: int | None
    allocation: Allocation | None
    input_bound_kind: Literal["CONFIGURED","ESTIMATED"] | None
    input_tokens_reserved: str | None
    output_tokens_reserved: str | None
    input_tokens_reported: str | None
    output_tokens_reported: str | None
    cached_input_tokens_reported: str | None
    reasoning_output_tokens_reported: str | None
    invocation_duration_ms: str | None
    soft_limit_findings: int


class RecallRef(Contract):
    kind: str = Field(max_length=32)
    id: UUID
    version: str | None = None


class Recall(Contract):
    response_id: UUID
    route: str
    outcome: str
    observed_at: datetime
    refs: list[RecallRef] = Field(max_length=16)
    withheld_refs: int


class Evidence(Contract):
    kind: Literal["TOPIC_CONTEXT","SUBJECTIVE_EXPECTATION","SUBJECTIVE_INTENTION","APPROACH_REVISION",
                  "FOLLOWUP_DELIVERY","TOOL_RESULT_ASSOCIATION"]
    source_id: UUID
    source_type: RetrievalSource | None = None
    response_id: UUID | None = None
    source_turn_id: UUID | None = None
    context_turn_id: UUID | None = None
    delivery_turn_id: UUID | None = None
    operation_id: UUID | None = None
    recorded_at: datetime
    relation: Literal["COMMITTED_CONTEXT","RESPONSE_LINEAGE","ACKNOWLEDGED_FOLLOWUP","ASSOCIATED_ONLY"]
    trace_id: UUID | None = None
    attempt: int | None = None


class ContextView(Contract):
    instance_id: UUID
    turn_id: UUID
    response_id: UUID | None
    observed_at: datetime
    context_revision: str | None
    historical_revision: str | None
    response_lineage_current: bool | None
    raw_source_turn_ids: list[UUID] = Field(max_length=128)
    components: list[Processing] = Field(max_length=200)
    components_truncated: bool
    retrieval: list[Processing] = Field(max_length=200)
    retrieval_truncated: bool
    dispatches: list[Dispatch] = Field(max_length=64)
    dispatches_truncated: bool
    recall: Recall | None
    evidence: list[Evidence] = Field(max_length=64)
    evidence_truncated: bool


class CandidateContent(Contract):
    instance_id: UUID
    turn_id: UUID
    record_id: UUID
    source_id: UUID
    source_type: RetrievalSource
    observed_at: datetime
    content: str | None = Field(max_length=1000)
    truncated: bool
    current_version: str | None
    evidence_revision: str


def _number(value):
    return str(value) if value is not None else None


def _processing(row):
    return Processing(record_id=row["record_id"],trace_id=row["trace_id"],response_id=row["response_id"],
        recorded_at=row["recorded_at"],code=row["code"],category=row["context_category"],
        decision=row["processing_decision"],reason=row["reason"],source_type=row["source_type"],
        source_id=row["source_id"],rank=row["candidate_rank"],score_millionths=row["candidate_score_millionths"],
        chars=row["context_chars"],budget_chars=row["budget_chars"],message_count=row["message_count"],
        attempt=row["attempt"])


def _dispatch(row, response_id):
    # Explicit public fields only. Never forward provider config, raw JSON
    # findings, query keys, errors or arbitrary owner result payloads.
    fields=set(Dispatch.model_fields)-{"allocation","exact_response_link","soft_limit_findings"}
    numeric={"registry_revision","budget_policy_revision","input_tokens_reserved","output_tokens_reserved",
        "input_tokens_reported","output_tokens_reported","cached_input_tokens_reported",
        "reasoning_output_tokens_reported","invocation_duration_ms"}
    return Dispatch(**{k:_number(row[k]) if k in numeric else row[k] for k in fields},
        allocation=row["context_allocation"],soft_limit_findings=len(row["budget_findings"]),
        exact_response_link=row["source_kind"]=="TURN" and response_id is not None
            and row["owner_result_id"]==response_id)


def _recall(cur, scope, turn_id, response_id):
    cur.execute("""SELECT response_id,route,outcome,observed_at,evidence_refs
                   FROM memory_recall_observations WHERE user_id=%s AND instance_id=%s
                     AND turn_id=%s AND response_id=%s""",(*scope,turn_id,response_id))
    row=cur.fetchone()
    if row is None:
        return None
    refs=[]
    # Only known evidence kinds and exact UUIDs. No untyped JSON forwarding.
    kinds={"MEMORY","TURN","ENTITY","ENTITY_CANDIDATE","PATTERN","DOCUMENT_PASSAGE"}
    for ref in row["evidence_refs"]:
        if not isinstance(ref,dict) or ref.get("kind") not in kinds:
            continue
        try:
            version=ref.get("version")
            if version is not None and (type(version) is not int or not 0<=version<=2**63-1):
                continue
            refs.append(RecallRef(kind=ref["kind"],id=UUID(str(ref["id"])),version=_number(version)))
        except (ValueError,TypeError,KeyError):
            continue
    return Recall(response_id=row["response_id"],route=row["route"],outcome=row["outcome"],
                  observed_at=row["observed_at"],refs=refs,withheld_refs=len(row["evidence_refs"])-len(refs))


def read_context_view(connection,token,instance_id,turn_id):
    if type(turn_id) is not UUID:
        raise ValueError("invalid turn ID")

    def query(cur,identity):
        scope=(identity.user_id,identity.instance_id)
        trace=_read_turn_trace(cur,scope[0],turn_id,instance_id=scope[1])
        cur.execute("SELECT clock_timestamp() AS now")
        observed=cur.fetchone()["now"]
        cur.execute("""SELECT r.response_id,r.context_revision,r.generated_at,
                       l.historical_revision,l.subjective_expectation_id,l.subjective_intention_id,
                       l.subjective_outcome_turn_id,l.approach_revision_id,l.approach_turn_id,
                       raw.source_turn_ids,
                       response_lineage_current(r.response_id,r.user_id,r.instance_id) AS current
                       FROM conversation_responses r
                       LEFT JOIN conversation_response_lineage l ON l.response_id=r.response_id
                         AND l.user_id=r.user_id AND l.instance_id=r.instance_id
                       LEFT JOIN conversation_response_raw_lineage raw ON raw.response_id=r.response_id
                         AND raw.user_id=r.user_id AND raw.instance_id=r.instance_id
                       WHERE r.user_id=%s AND r.instance_id=%s AND r.turn_id=%s AND r.response_id=%s""",
                    (*scope,turn_id,trace.response_id))
        lineage=cur.fetchone()
        components=_diagnostic_refs(cur,identity,turn_id=turn_id,limit=200,
            codes=["CONTEXT_COMPONENT","CONTEXT_PREPARED"])
        retrieval=_diagnostic_refs(cur,identity,turn_id=turn_id,limit=200,
            codes=["RETRIEVAL_STAGE","RETRIEVAL_CANDIDATE"])
        dispatches=dispatch_metadata(cur,*scope,source_kind="TURN",source_id=turn_id)
        linked={"records":[],"truncated":False}
        if trace.operation_id is not None:
            linked=dispatch_metadata(cur,*scope,source_kind="OPERATION",source_id=trace.operation_id)
        evidence=[]
        for row in retrieval["records"]:
            if (trace.response_id is not None and row["response_id"]==trace.response_id
                    and row["source_id"] is not None and row["code"]=="RETRIEVAL_CANDIDATE"
                    and row["processing_decision"] in ("INCLUDED","TRUNCATED")):
                # A recorded episode may have an exact producing summary
                # job. Do not infer the origin of a mutable memory version
                # from today's record, or guess from a nearby completion.
                evidence.append(Evidence(kind="TOPIC_CONTEXT",source_id=row["source_id"],
                    source_type=row["source_type"],response_id=trace.response_id,
                    recorded_at=row["recorded_at"],relation="COMMITTED_CONTEXT",
                    trace_id=row["trace_id"],attempt=row["attempt"]))
        # An immutable episode's summary/job linkage is exact. Use a single
        # bounded query for the recorded incorporated episode IDs.
        episode_ids=list({e.source_id for e in evidence if e.source_type is RetrievalSource.EPISODE})
        if episode_ids:
            cur.execute("""SELECT e.episode_id,e.source_turn_id,j.operation_id
                           FROM memory_episodes e
                           LEFT JOIN conversation_summary_jobs j ON j.summary_id=e.summary_id
                             AND j.user_id=e.user_id AND j.instance_id=e.instance_id
                           WHERE e.user_id=%s AND e.instance_id=%s AND e.episode_id=ANY(%s::uuid[])
                           ORDER BY e.episode_id,j.operation_id LIMIT 65""",(*scope,episode_ids))
            origins={}
            ambiguous=set()
            for row in cur.fetchall():
                if row["episode_id"] in origins:
                    ambiguous.add(row["episode_id"])
                origins[row["episode_id"]]=row
            evidence=[e.model_copy(update={"operation_id":origins[e.source_id]["operation_id"],
                "source_turn_id":origins[e.source_id]["source_turn_id"]})
                if e.source_type is RetrievalSource.EPISODE and e.source_id in origins
                and e.source_id not in ambiguous else e for e in evidence]
        if lineage:
            for field,kind,source in (
                ("subjective_expectation_id","SUBJECTIVE_EXPECTATION","subjective_outcome_turn_id"),
                ("subjective_intention_id","SUBJECTIVE_INTENTION","subjective_outcome_turn_id"),
                ("approach_revision_id","APPROACH_REVISION","approach_turn_id")):
                if lineage[field] is not None:
                    evidence.append(Evidence(kind=kind,source_id=lineage[field],response_id=trace.response_id,
                        context_turn_id=lineage[source],recorded_at=lineage["generated_at"],relation="RESPONSE_LINEAGE"))
        if lineage and lineage["subjective_intention_id"] is not None:
            cur.execute("""SELECT r.operation_id,r.evidence_turn_id
                           FROM cognitive_intentions i JOIN cognitive_reflections r
                             ON r.reflection_id=i.reflection_id AND r.user_id=i.user_id
                             AND r.instance_id=i.instance_id
                           WHERE i.user_id=%s AND i.instance_id=%s AND i.intention_id=%s""",
                        (*scope,lineage["subjective_intention_id"]))
            origin=cur.fetchone()
            if origin:
                evidence=[e.model_copy(update={"operation_id":origin["operation_id"],
                    "source_turn_id":origin["evidence_turn_id"]})
                    if e.kind=="SUBJECTIVE_INTENTION" else e for e in evidence]
        cur.execute("""SELECT f.tool_call_id,f.turn_id,f.delivery_turn_id,f.delivered_at,c.operation_id
                       FROM conversation_assistant_followups f JOIN conversation_tool_calls c
                         ON c.tool_call_id=f.tool_call_id AND c.user_id=f.user_id AND c.instance_id=f.instance_id
                       WHERE f.user_id=%s AND f.instance_id=%s AND (f.delivery_turn_id=%s OR f.turn_id=%s)
                       ORDER BY f.delivered_at,f.tool_call_id LIMIT 33""",(*scope,turn_id,turn_id))
        followups=cur.fetchall()
        for f in followups[:32]:
            evidence.append(Evidence(kind="FOLLOWUP_DELIVERY",source_id=f["tool_call_id"],
                source_turn_id=f["turn_id"],delivery_turn_id=f["delivery_turn_id"],operation_id=f["operation_id"],
                recorded_at=f["delivered_at"],relation="ACKNOWLEDGED_FOLLOWUP"))
        if trace.operation_id is not None:
            cur.execute("""SELECT operation_id,updated_at FROM operations
                WHERE user_id=%s AND instance_id=%s AND operation_id=%s AND status='COMPLETED'""",
                (*scope,trace.operation_id))
            completed=cur.fetchone()
            if completed:
                evidence.append(Evidence(kind="TOOL_RESULT_ASSOCIATION",source_id=completed["operation_id"],
                    operation_id=completed["operation_id"],source_turn_id=turn_id,
                    recorded_at=completed["updated_at"],relation="ASSOCIATED_ONLY"))
        evidence.sort(key=lambda e:(e.recorded_at,e.kind,str(e.source_id)))
        return ContextView(instance_id=scope[1],turn_id=turn_id,response_id=trace.response_id,observed_at=observed,
            context_revision=_number(lineage["context_revision"]) if lineage else None,
            historical_revision=_number(lineage["historical_revision"]) if lineage else None,
            response_lineage_current=lineage["current"] if lineage else None,
            raw_source_turn_ids=(lineage["source_turn_ids"] or []) if lineage else [],
            components=[_processing(r) for r in components["records"]],components_truncated=components["truncated"],
            retrieval=[_processing(r) for r in retrieval["records"]],retrieval_truncated=retrieval["truncated"],
            dispatches=[_dispatch(d,trace.response_id) for d in dispatches["records"]+linked["records"]],
            dispatches_truncated=dispatches["truncated"] or linked["truncated"],
            recall=_recall(cur,scope,turn_id,trace.response_id),
            evidence=evidence[:64],evidence_truncated=len(evidence)>64 or len(followups)>32 or retrieval["truncated"])
    return _authorized_read(connection,token,instance_id,InspectionAction.READ_METADATA,query,live_bound_consent=True)


def read_candidate_content(connection,token,instance_id,turn_id,record_id):
    """Explicit, single eligible current source projection, not old prompt text.

    The caller cannot supply a source ID or change the content class. A
    retained candidate in this exact scoped turn must establish the target.
    """
    if type(turn_id) is not UUID or type(record_id) is not UUID:
        raise ValueError("invalid diagnostic candidate")

    def query(cur,identity):
        scope=(identity.user_id,identity.instance_id)
        try:
            fence=capture_historical_read_fence(cur,*scope)
            cur.execute("""SELECT d.source_type,d.source_id,d.expires_at FROM collected_diagnostics d
                JOIN conversation_turns t ON t.turn_id=d.turn_id AND t.user_id=d.user_id
                     AND t.instance_id=d.instance_id
                WHERE d.user_id=%s AND d.instance_id=%s AND d.turn_id=%s AND d.record_id=%s
                  AND d.code='RETRIEVAL_CANDIDATE' AND d.source_type IN ('USER_MEMORY','EPISODE')
                  AND d.source_id IS NOT NULL AND d.expires_at>clock_timestamp()""",(*scope,turn_id,record_id))
            candidate=cur.fetchone()
            if candidate is None:
                raise PermissionDenied("candidate unavailable")
            if candidate["source_type"]=="USER_MEMORY":
                cur.execute(f"""SELECT left(m.value_text,1000) AS content,char_length(m.value_text)>1000 AS truncated,
                    m.version FROM memory_records m WHERE m.user_id=%s AND m.instance_id=%s AND m.memory_id=%s
                    AND {eligible_record_sql("m")}""",(*scope,candidate["source_id"]))
            else:
                cur.execute(f"""SELECT left(description,1000) AS content,char_length(description)>1000 AS truncated,
                    NULL::bigint AS version FROM memory_episodes
                    WHERE user_id=%s AND instance_id=%s AND episode_id=%s AND privacy_class='NORMAL'
                    AND {eligible_episode_source_sql()}""",(*scope,candidate["source_id"]))
            row=cur.fetchone()
            require_historical_read_fence(cur,*scope,fence)
            cur.execute("SELECT clock_timestamp() AS now")
            now=cur.fetchone()["now"]
            if now>=candidate["expires_at"]:
                raise PermissionDenied("candidate expired during read")
        except (StaleConversation,VersionConflict):
            raise PermissionDenied("candidate evidence changed") from None
        return CandidateContent(instance_id=scope[1],turn_id=turn_id,record_id=record_id,
            source_id=candidate["source_id"],source_type=candidate["source_type"],observed_at=now,
            content=row["content"] if row else None,truncated=row["truncated"] if row else False,
            current_version=_number(row["version"]) if row else None,evidence_revision=str(fence.revision))
    return _authorized_read(connection,token,instance_id,InspectionAction.READ_PRIVATE,query,
                            content_scope=InspectionContent.MEMORY)
