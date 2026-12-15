"""Explicit local-operator synthetic probe; never send conversation data.

A connection probe validates one enabled profile using constant synthetic
text. A workload probe selects only an eligible policy profile. No automatic
retry after a network attempt (its outcome/cost may be unknown).
"""
from uuid import UUID,uuid4
import json
from time import monotonic_ns

from .conversation_contracts import ModelMessage,ModelUnavailable
from .model_registry_contracts import (
    Contract,Workload,ModelCapability,DataClass,RouteRequest,plan_route,
)
from .model_registry import read_registry,_scope,_event,REGISTRY_OPERATOR
from .model_admission import lock_registry,profile_available,insert_dispatch,finish_dispatch
from .registered_model_gateway import _build_gateway,with_usage_observer
from .model_gateway import StructuredModelFailure, ModelGatewayFailureCode
from .inference_usage import InferenceUsage
from .budget_contracts import BudgetUnavailable
from .context_accounting import context_allocation
from .execution_budgets import current_budget,profile_budget,reserve_live_dispatch
from .lifecycle import TrustedPlatformActor
from .operation_contracts import require_idle
from .runtime import PermissionDenied
from psycopg.rows import dict_row
from typing import Literal

PROBE_MESSAGES=(ModelMessage("user","Synthetic connection check. Reply with OK."),)
STRUCTURED_MESSAGES=(ModelMessage("user",'Synthetic connection check. Return {"ok":true}.'),)
PROBE_SCHEMA={"type":"object","properties":{"ok":{"type":"boolean"}},"required":["ok"],"additionalProperties":False}


class ProbeResult(Contract):
    probe_id: UUID
    registry_revision: int
    profile_id: UUID | None
    workload: Workload | None
    capability: ModelCapability = ModelCapability.TEXT
    outcome: Literal["SUCCESS","FAILED","UNAVAILABLE","STALE"]
    duration_ms: int | None = None
    reason: Literal["COMPLETED","STALE_REGISTRY","NO_POLICY","DISABLED","PROVIDER_DISABLED",
        "PROFILE_DISABLED","WORKLOAD_DENIED","CAPABILITY_MISSING","DATA_DENIED","PERSONA_RESTRICTED",
        "CONTEXT_LIMIT","OUTPUT_LIMIT","UNSUPPORTED","PROFILE_UNAVAILABLE","CREDENTIAL_OR_GATEWAY_UNAVAILABLE",
        "CAPACITY","BUDGET","TIMEOUT","INVALID_PROVIDER_RESPONSE","GENERATION_LIMIT","INVOCATION_FAILED","UNKNOWN"] = "UNKNOWN"


def _audit(connection,actor,instance_id,result,*,started=False,profile=None,plan=None):
    require_idle(connection)
    with connection.transaction(),connection.cursor(row_factory=dict_row) as cur:
        _scope(cur,actor.user_id,instance_id)
        # Admission is a short snapshot check, not a held network lock.
        if started:
            snapshot=lock_registry(cur,actor.user_id)
            if snapshot.revision!=result.registry_revision:
                return "STALE"
            budget=current_budget(cur,actor.user_id)
            config=profile_budget(budget,profile.profile_id)
            messages=STRUCTURED_MESSAGES if result.capability is ModelCapability.STRUCTURED else PROBE_MESSAGES
            fields=dict(dispatch_id=result.probe_id,user_id=actor.user_id,instance_id=instance_id,
                revision=result.registry_revision,source_kind="PROBE",source_id=result.probe_id,
                claim_generation=None,workload=result.workload,capability=result.capability,data_class=DataClass.SYNTHETIC,
                context_chars=sum(len(m.content) for m in messages),output_tokens=min(profile.max_output_tokens,128),
                mode=plan.mode if plan else None,
                decisions=[{"profile_id":str(profile.profile_id),"provider_id":str(profile.provider_id),"reason":"SELECTED"}],
                profile=profile,priority_class="P1",budget_policy_revision=budget.revision or None,
                context_allocation=context_allocation(messages,schema_chars=(
                    len(json.dumps(PROBE_SCHEMA)) if result.capability is ModelCapability.STRUCTURED else 0)))
            if not profile_available(cur,actor.user_id,profile,priority="P1",
                                     reserved_slots=config.p0_reserved_slots if config else 0):
                # Retain old no-budget probe behavior for compatibility.
                if budget.revision:
                    fields["decisions"][0]["reason"]="CAPACITY"
                    insert_dispatch(cur,**fields,status="REJECTED",reason="CAPACITY")
                return "CAPACITY"
            try:
                with connection.transaction():
                    insert_dispatch(cur,**fields,status="ACTIVE",reason="ADMITTED")
                    reserve_live_dispatch(cur,budget,user_id=actor.user_id,instance_id=instance_id,
                        dispatch_id=result.probe_id,profile=profile,context_chars=fields["context_chars"],
                        output_tokens=fields["output_tokens"],
                        schema_chars=len(json.dumps(PROBE_SCHEMA)) if result.capability is ModelCapability.STRUCTURED else 0)
            except BudgetUnavailable:
                fields["decisions"][0]["reason"]="BUDGET"
                insert_dispatch(cur,**fields,status="REJECTED",reason="BUDGET")
                return "BUDGET"
        _event(cur,actor.user_id,instance_id,result.probe_id,result.registry_revision,
               kind="model.probe.started.v1" if started else "model.probe.finished.v1",
               detail={"probe_id":str(result.probe_id),"profile_id":str(result.profile_id) if result.profile_id else None,
                       "workload":result.workload.value if result.workload else None,
                       "capability":result.capability.value,
                       "outcome":"ADMITTED" if started else result.outcome,
                       "duration_ms":None if started else result.duration_ms,
                       "reason":None if started else result.reason})
        return "ADMITTED" if started else "RECORDED"


def probe_model(connection,actor,instance_id,*,profile_id=None,workload=None,structured=False,env=None,backend=None,
                expected_revision=None,probe_id=None):
    """Only trusted platform provisioning may cause this explicit call.

    No caller prompt, credentials, URL or model selection supplied by a user
    message. A direct profile test is separate from workload permission.
    """
    require_idle(connection)
    if type(actor) is not TrustedPlatformActor or actor.source_id!=REGISTRY_OPERATOR:
        raise PermissionDenied("model probe requires trusted provisioning authority")
    if type(instance_id) is not UUID or (profile_id is None)==(workload is None):
        raise ValueError("select exactly one profile or workload")
    if profile_id is not None and type(profile_id) is not UUID:
        raise ValueError("invalid probe profile")
    if workload is not None and type(workload) is not Workload:
        raise ValueError("invalid probe workload")
    if type(structured) is not bool:
        raise ValueError("invalid probe capability")
    capability=ModelCapability.STRUCTURED if structured else ModelCapability.TEXT
    messages=STRUCTURED_MESSAGES if structured else PROBE_MESSAGES
    snapshot=read_registry(connection,actor,instance_id)
    if probe_id is not None and type(probe_id) is not UUID:
        raise ValueError("invalid probe id")
    probe_id=probe_id or uuid4()
    if expected_revision is not None:
        if type(expected_revision) is not int or expected_revision<0:
            raise ValueError("invalid probe revision")
        if expected_revision!=snapshot.revision:
            return ProbeResult(probe_id=probe_id,registry_revision=snapshot.revision,
                profile_id=profile_id,workload=workload,capability=capability,outcome="STALE",reason="STALE_REGISTRY")
    plan=None
    if workload is not None:
        plan=plan_route(snapshot,RouteRequest(instance_id=instance_id,workload=workload,
            capability=capability,data_class=DataClass.SYNTHETIC,
            context_chars=sum(len(m.content) for m in messages),output_tokens=1))
        eligible=plan.eligible
    else:
        eligible=(profile_id,)
    selected=None
    gateway=None
    reason=plan.reason.value if plan is not None and not eligible else "PROFILE_UNAVAILABLE"
    for pid in eligible:
        p=next((x for x in snapshot.spec.profiles if x.profile_id==pid),None)
        if p is None:
            reason="PROFILE_UNAVAILABLE"
            continue
        if not p.enabled:
            reason="PROFILE_DISABLED"
            continue
        if capability not in p.capabilities:
            reason="CAPABILITY_MISSING"
            continue
        if DataClass.SYNTHETIC not in p.allowed_data:
            reason="DATA_DENIED"
            continue
        provider=next(x for x in snapshot.spec.providers if x.provider_id==p.provider_id)
        if not provider.enabled or (provider.credential and
                provider.credential.credential_id in snapshot.spec.revoked_credentials):
            reason="PROVIDER_DISABLED"
            continue
        try:
            gateway=_build_gateway(actor.user_id,provider,p,env=env,probe=True,backend=backend)
        except ModelUnavailable:
            # Fallback only before any provider dispatch; a policy explicitly
            # orders eligible synthetic candidates. Never retry a failed call.
            reason="CREDENTIAL_OR_GATEWAY_UNAVAILABLE"
            continue
        selected=pid
        break
    base=dict(probe_id=probe_id,registry_revision=snapshot.revision,
              profile_id=selected if selected is not None else profile_id,workload=workload,capability=capability)
    if gateway is None:
        result=ProbeResult(**base,outcome="UNAVAILABLE",reason=reason)
        _audit(connection,actor,instance_id,result)
        return result
    provisional=ProbeResult(**base,outcome="UNAVAILABLE")
    admission=_audit(connection,actor,instance_id,provisional,started=True,profile=p,plan=plan)
    if admission!="ADMITTED":
        result=ProbeResult(**base,outcome="STALE" if admission=="STALE" else "UNAVAILABLE",
                           reason="STALE_REGISTRY" if admission=="STALE" else admission)
        _audit(connection,actor,instance_id,result)
        return result
    observed=[]
    start=monotonic_ns()
    try:
        gateway=with_usage_observer(gateway,observed.append)
        # Valid bounded provider response suffices for a connectivity check.
        # Do not echo it or treat it as owner/task evidence.
        if structured:
            reply=gateway.generate_structured(messages,schema=PROBE_SCHEMA,
                max_tokens=min(p.max_output_tokens,128))
            value=json.loads(reply.text)
            if type(value) is not dict or set(value)!={"ok"} or value["ok"] is not True:
                raise StructuredModelFailure(ModelGatewayFailureCode.INVALID_PROVIDER_RESPONSE,
                                             "structured probe did not satisfy schema")
        else:
            gateway.generate(messages)
        outcome="SUCCESS"
        reason="COMPLETED"
    except (ModelUnavailable,ValueError,TypeError,TimeoutError) as exc:
        outcome="FAILED"
        # Only exact existing sanitized timeout text, never arbitrary error
        # strings or raw response payloads. Timeout does not prove remote stop.
        if isinstance(exc,TimeoutError) or (isinstance(exc,ModelUnavailable) and
                str(exc)=="model gateway request failed (timeout)"):
            reason="TIMEOUT"
        elif isinstance(exc,StructuredModelFailure) and exc.code in (
                ModelGatewayFailureCode.INVALID_PROVIDER_RESPONSE,ModelGatewayFailureCode.GENERATION_LIMIT):
            reason=exc.code.value
        else:
            reason="INVOCATION_FAILED"
    duration_ms=(monotonic_ns()-start)//1_000_000
    finish_dispatch(connection,actor.user_id,instance_id,probe_id,success=outcome=="SUCCESS",
                    reason="COMPLETED" if outcome=="SUCCESS" else "MODEL_UNAVAILABLE",
                    usage=observed[-1] if observed else InferenceUsage(),duration_ms=duration_ms)
    result=ProbeResult(**base,outcome=outcome,duration_ms=duration_ms,reason=reason)
    _audit(connection,actor,instance_id,result)
    return result
