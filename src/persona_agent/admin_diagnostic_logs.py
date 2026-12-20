"""ADM-6A: bounded, audited diagnostic logs and sanitized failure overview.

Metadata export repeats the guarded owner read. It does not expose a raw
database dump, private capture, arbitrary source text or exception payload.
"""
from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, Field, StrictBool, field_validator

from .admin_execution import _read
from .background_inference import stored_failure_category
from .admin_stream import DiagnosticFrame, _cursor, _public, PAGE_SIZE
from .admin_turns import Cursor
from .inspection_views import PageCursor
from .diagnostic_collection import tail_collected_diagnostics
from .diagnostics import DiagnosticDomain, DiagnosticReason, DiagnosticCode, DiagnosticOutcome, Severity
from .diagnostic_level_control import Level
from .model_registry_contracts import Contract


class LogQuery(Contract):
    after: str = Field(default="0",strict=True,pattern=r"^(0|[1-9][0-9]{0,18})$")
    minimum_level: Level = "TRACE"
    domain: DiagnosticDomain | None = None
    trace_id: UUID | None = None
    turn_id: UUID | None = None
    operation_id: UUID | None = None
    since: AwareDatetime | None = None

    @field_validator("after")
    @classmethod
    def bounded_cursor(cls,value):
        _cursor(value)
        return value


class LogPage(DiagnosticFrame):
    filtered: int = Field(ge=0,le=PAGE_SIZE)
    query: LogQuery


class ExportRequest(Contract):
    query: LogQuery
    confirmed: StrictBool


class Export(Contract):
    format: Literal["persona-diagnostic-metadata.v1"]="persona-diagnostic-metadata.v1"
    metadata_only: Literal[True]=True
    private_content_included: Literal[False]=False
    access_audit: Literal["READ_METADATA"]="READ_METADATA"
    page: LogPage


def read_logs(connection,token,instance_id,query:LogQuery):
    after=_cursor(query.after)
    p=tail_collected_diagnostics(connection,token,instance_id,after=after,limit=PAGE_SIZE,
        minimum_level=Severity[query.minimum_level],domain=query.domain,
        trace_id=query.trace_id,turn_id=query.turn_id,operation_id=query.operation_id,
        since=query.since,live_bound_consent=True)
    public=_public(p,instance_id,after)
    return LogPage(**public.model_dump(),filtered=p.filtered,query=query)


def export_logs(connection,token,instance_id,query:LogQuery):
    # Existing access audit commits before release. It records metadata
    # access, not proof that the browser saved a file. No private export.
    return Export(page=read_logs(connection,token,instance_id,query))


class FailureQuery(Contract):
    operation_before: Cursor | None = None
    model_before: Cursor | None = None


class FailureObservation(Contract):
    record_id: UUID
    trace_id: UUID
    recorded_at: datetime
    code: DiagnosticCode
    outcome: DiagnosticOutcome
    reason: DiagnosticReason


class OperationFailure(Contract):
    operation_id: UUID
    task_id: UUID | None
    status: Literal["FAILED","OUTCOME_UNKNOWN"]
    effect_class: Literal["NONE","READ_ONLY","EXTERNAL"]
    effect_status: str
    attempt_count: int
    max_attempts: int
    created_at: datetime
    updated_at: datetime
    claim_generation: str
    error_reference_present: StrictBool
    last_failure_observation: FailureObservation | None
    failure_category: str | None = None


class ModelFailure(Contract):
    dispatch_id: UUID
    source_kind: Literal["TURN","OPERATION","DELIVERY","REVIEW","PROBE"]
    source_id: UUID
    profile_id: UUID | None
    status: Literal["FAILED","REJECTED","STOPPED"]
    reason: str
    created_at: datetime
    finished_at: datetime | None
    invocation_duration_ms: str | None


class FailurePage(Contract):
    instance_id: UUID
    observed_at: datetime
    operations: list[OperationFailure] = Field(max_length=32)
    operation_next_before: Cursor | None
    model_dispatches: list[ModelFailure] = Field(max_length=32)
    model_next_before: Cursor | None


MODEL_REASONS=frozenset(("ADMITTED","COMPLETED","MODEL_UNAVAILABLE","INTERNAL_ERROR","NO_POLICY","DISABLED",
    "PROVIDER_DISABLED","PROFILE_DISABLED","WORKLOAD_DENIED","CAPABILITY_MISSING","DATA_DENIED",
    "PERSONA_RESTRICTED","CONTEXT_LIMIT","OUTPUT_LIMIT","UNSUPPORTED","CAPACITY","SOURCE_BUSY",
    "STALE_REGISTRY","CONFIRMED_STOPPED","BUDGET"))
EFFECT_STATUSES=frozenset(("PREPARED","DISPATCHED","CONFIRMED","FAILED","UNKNOWN"))


def read_failures(connection,token,instance_id,request:FailureQuery):
    op=PageCursor(request.operation_before.at,request.operation_before.id) if request.operation_before else None
    model=PageCursor(request.model_before.at,request.model_before.id) if request.model_before else None
    def query(cur,identity,now):
        scope=(identity.user_id,identity.instance_id)
        cur.execute("""WITH candidates AS MATERIALIZED (
            SELECT operation_id,task_id,status,effect_class,effect_status,attempt_count,max_attempts,
                created_at,updated_at,claim_generation,operation_type,last_error,
                last_error IS NOT NULL AS error_reference_present
            FROM operations WHERE user_id=%s AND instance_id=%s AND status IN ('FAILED','OUTCOME_UNKNOWN')
                AND (%s::timestamptz IS NULL OR (updated_at,operation_id)<(%s,%s))
            ORDER BY updated_at DESC,operation_id DESC LIMIT 33)
            SELECT o.*,d.record_id,d.trace_id,d.recorded_at,d.code,d.outcome,d.reason
            FROM candidates o LEFT JOIN LATERAL (
                SELECT record_id,trace_id,recorded_at,code,outcome,reason FROM collected_diagnostics
                WHERE user_id=%s AND instance_id=%s AND operation_id=o.operation_id
                    AND outcome='FAILED' AND expires_at>clock_timestamp()
                ORDER BY recorded_at DESC,record_id DESC LIMIT 1
            ) d ON true ORDER BY o.updated_at DESC,o.operation_id DESC""",
            (*scope,op.at if op else None,op.at if op else None,op.id if op else None,*scope))
        operations=cur.fetchall()
        cur.execute("""SELECT dispatch_id,source_kind,source_id,profile_id,status,reason,created_at,finished_at,
            invocation_duration_ms FROM model_dispatches WHERE user_id=%s AND instance_id=%s
            AND status IN ('FAILED','REJECTED','STOPPED')
            AND (%s::timestamptz IS NULL OR (created_at,dispatch_id)<(%s,%s))
            ORDER BY created_at DESC,dispatch_id DESC LIMIT 33""",
            (*scope,model.at if model else None,model.at if model else None,model.id if model else None))
        models=cur.fetchall()
        result=[]
        for r in operations[:32]:
            d=FailureObservation(**{k:r[k] for k in FailureObservation.model_fields}) if r["record_id"] else None
            fields={k:r[k] for k in OperationFailure.model_fields if k not in ("last_failure_observation", "failure_category")}
            fields["claim_generation"]=str(r["claim_generation"])
            fields["effect_status"]=r["effect_status"] if r["effect_status"] in EFFECT_STATUSES else "UNKNOWN"
            result.append(OperationFailure(**fields,last_failure_observation=d,
                failure_category=stored_failure_category(r["operation_type"], r["last_error"])))
        return FailurePage(instance_id=scope[1],observed_at=now,operations=result,
            operation_next_before=Cursor(at=operations[31]["updated_at"],id=operations[31]["operation_id"])
                if len(operations)>32 else None,
            model_dispatches=[ModelFailure(**{**r,"reason":r["reason"] if r["reason"] in MODEL_REASONS else "UNKNOWN",
                "invocation_duration_ms":str(r["invocation_duration_ms"]) if r["invocation_duration_ms"] is not None else None})
                for r in models[:32]],
            model_next_before=Cursor(at=models[31]["created_at"],id=models[31]["dispatch_id"])
                if len(models)>32 else None)
    return _read(connection,token,instance_id,query)
