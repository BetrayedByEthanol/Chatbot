"""Scoped, read-only historical dispatch attribution for admin inspection.

No current registry lookup, prompt, output, credential reference, endpoint or
provider response is exposed. A selected profile is admission evidence, not
proof that a provider received or completed an invocation.
"""
from datetime import datetime
from uuid import UUID

from .model_registry_contracts import Contract, ModelName, ProviderKind, Workload, RoutingMode


class DispatchAttribution(Contract):
    registry_revision: str | None
    profile_id: UUID | None
    provider_id: UUID | None
    workload: Workload | None
    routing_mode: RoutingMode | None
    model: ModelName | None
    provider_kind: ProviderKind | None
    configured_timeout_seconds: int | None
    configured_thinking: str | None
    context_chars: int
    requested_output_tokens: int | None
    input_tokens_reported: str | None
    output_tokens_reported: str | None


class DispatchObservation(Contract):
    dispatch_id: UUID
    status: str
    reason: str
    created_at: datetime
    finished_at: datetime | None
    invocation_duration_ms: str | None
    claim_generation: str | None
    attribution: DispatchAttribution


def _number(value):
    return str(value) if value is not None else None


def attribution(row, *, include_model_configuration=False):
    return DispatchAttribution(
        registry_revision=_number(row["registry_revision"]),
        profile_id=row["profile_id"], provider_id=row["provider_id"],
        workload=row["workload"], routing_mode=row["routing_mode"],
        model=row["model"] if include_model_configuration else None,
        provider_kind=row["provider_kind"] if include_model_configuration else None,
        configured_timeout_seconds=row["configured_timeout_seconds"] if include_model_configuration else None,
        configured_thinking=row["configured_thinking"] if include_model_configuration else None,
        context_chars=row["context_chars"], requested_output_tokens=row["output_tokens"],
        input_tokens_reported=_number(row["input_tokens_reported"]),
        output_tokens_reported=_number(row["output_tokens_reported"]),
    )


def observation(row, *, include_model_configuration=False):
    return DispatchObservation(
        dispatch_id=row["dispatch_id"], status=row["status"], reason=row["reason"],
        created_at=row["created_at"], finished_at=row["finished_at"],
        invocation_duration_ms=_number(row["invocation_duration_ms"]),
        claim_generation=_number(row["claim_generation"]), attribution=attribution(row,include_model_configuration=include_model_configuration),
    )


def read_dispatch_rows(cur, user_id, instance_id, *, turn_id=None, operation_id=None):
    """Call only inside an existing authorized read of the exact source.

    Return at most 33 rows (32 + truncation sentinel). Resolve the profile
    and provider from the immutable, user-scoped revision pinned at admission.
    A denied dispatch without a selected profile stays unattributed.
    """
    cur.execute("""SELECT d.dispatch_id,d.source_kind,d.source_id,d.owner_result_id,
        d.status,d.reason,d.created_at,d.finished_at,d.invocation_duration_ms,
        d.claim_generation,d.registry_revision,d.profile_id,d.provider_id,d.workload,
        d.routing_mode,d.context_chars,d.output_tokens,d.input_tokens_reported,
        d.output_tokens_reported,p.value->>'model' AS model,
        v.value->>'kind' AS provider_kind,
        CASE WHEN p.value IS NOT NULL AND v.value IS NOT NULL THEN
            COALESCE((p.value->>'timeout_seconds')::int,
                     (v.value->>'timeout_seconds')::int) END AS configured_timeout_seconds,
        CASE WHEN p.value IS NOT NULL AND v.value IS NOT NULL THEN
            COALESCE(p.value->>'thinking','default') END AS configured_thinking
        FROM model_dispatches d
        LEFT JOIN model_registry_revisions r
          ON r.user_id=d.user_id AND r.revision=d.registry_revision
        LEFT JOIN LATERAL (
          SELECT value FROM jsonb_array_elements(r.spec->'profiles')
          WHERE value->>'profile_id'=d.profile_id::text
            AND value->>'provider_id'=d.provider_id::text
          LIMIT 1
        ) p ON true
        LEFT JOIN LATERAL (
          SELECT value FROM jsonb_array_elements(r.spec->'providers')
          WHERE value->>'provider_id'=d.provider_id::text
          LIMIT 1
        ) v ON p.value IS NOT NULL
        WHERE d.user_id=%s AND d.instance_id=%s
          AND ((d.source_kind='TURN' AND d.source_id=%s)
            OR (d.source_kind='OPERATION' AND d.source_id=%s))
        ORDER BY d.created_at,d.dispatch_id LIMIT 33""",
        (user_id,instance_id,turn_id,operation_id))
    return cur.fetchall()
