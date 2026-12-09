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
from .model_registry import read_registry,_scope,_current,_event,REGISTRY_OPERATOR
from .registered_model_gateway import _build_gateway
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


def _audit(connection,actor,instance_id,result,*,started=False):
    require_idle(connection)
    with connection.transaction(),connection.cursor(row_factory=dict_row) as cur:
        _scope(cur,actor.user_id,instance_id)
        # Admission is a short snapshot check, not a held network lock.
        if started:
            cur.execute("SELECT id FROM users WHERE id=%s FOR SHARE",(actor.user_id,))
            if cur.fetchone() is None or _current(cur,actor.user_id).revision!=result.registry_revision:
                return False
        _event(cur,actor.user_id,instance_id,result.probe_id,result.registry_revision,
               kind="model.probe.started.v1" if started else "model.probe.finished.v1",
               detail={"probe_id":str(result.probe_id),"profile_id":str(result.profile_id) if result.profile_id else None,
                       "workload":result.workload.value if result.workload else None,
                       "capability":result.capability.value,
                       "outcome":"ADMITTED" if started else result.outcome,
                       "duration_ms":None if started else result.duration_ms})
        return True


def probe_model(connection,actor,instance_id,*,profile_id=None,workload=None,structured=False,env=None):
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
    probe_id=uuid4()
    if workload is not None:
        plan=plan_route(snapshot,RouteRequest(instance_id=instance_id,workload=workload,
            capability=capability,data_class=DataClass.SYNTHETIC,
            context_chars=sum(len(m.content) for m in messages),output_tokens=1))
        eligible=plan.eligible
    else:
        eligible=(profile_id,)
    selected=None
    gateway=None
    for pid in eligible:
        p=next((x for x in snapshot.spec.profiles if x.profile_id==pid),None)
        if p is None or not p.enabled or capability not in p.capabilities or DataClass.SYNTHETIC not in p.allowed_data:
            continue
        provider=next(x for x in snapshot.spec.providers if x.provider_id==p.provider_id)
        if not provider.enabled or (provider.credential and
                provider.credential.credential_id in snapshot.spec.revoked_credentials):
            continue
        try:
            gateway=_build_gateway(actor.user_id,provider,p,env=env,probe=True)
        except ModelUnavailable:
            # Fallback only before any provider dispatch; a policy explicitly
            # orders eligible synthetic candidates. Never retry a failed call.
            continue
        selected=pid
        break
    base=dict(probe_id=probe_id,registry_revision=snapshot.revision,
              profile_id=selected if selected is not None else profile_id,workload=workload,capability=capability)
    if gateway is None:
        result=ProbeResult(**base,outcome="UNAVAILABLE")
        _audit(connection,actor,instance_id,result)
        return result
    provisional=ProbeResult(**base,outcome="UNAVAILABLE")
    if not _audit(connection,actor,instance_id,provisional,started=True):
        result=ProbeResult(**base,outcome="STALE")
        _audit(connection,actor,instance_id,result)
        return result
    start=monotonic_ns()
    try:
        # Valid bounded provider response suffices for a connectivity check.
        # Do not echo it or treat it as owner/task evidence.
        if structured:
            reply=gateway.generate_structured(messages,schema=PROBE_SCHEMA,
                max_tokens=min(p.max_output_tokens,128))
            value=json.loads(reply.text)
            if type(value) is not dict or set(value)!={"ok"} or value["ok"] is not True:
                raise ModelUnavailable("structured probe did not satisfy schema")
        else:
            gateway.generate(messages)
        outcome="SUCCESS"
    except (ModelUnavailable,ValueError,TypeError):
        outcome="FAILED"
    result=ProbeResult(**base,outcome=outcome,duration_ms=(monotonic_ns()-start)//1_000_000)
    _audit(connection,actor,instance_id,result)
    return result
