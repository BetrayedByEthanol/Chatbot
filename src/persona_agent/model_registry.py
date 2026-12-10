"""Versioned Model registry owner; local trusted platform provisioning only.

Never promote an inspection credential into a writer. One atomic immutable
snapshot per user, with per-instance restrictions and exact command replay.
The user row serializes replacement; dispatch never holds it during IO.
"""
import hashlib
import json
from uuid import UUID,uuid4,uuid5,NAMESPACE_URL

from psycopg.rows import dict_row

from .lifecycle import TrustedPlatformActor
from .operation_contracts import require_idle
from .runtime import PermissionDenied,VersionConflict,IdempotencyConflict
from .inspection import _authorized_read,InspectionAction
from .model_registry_contracts import RegistrySpec,RegistrySnapshot,ReplaceRegistry,plan_route,RouteRequest

REGISTRY_OPERATOR="model.registry.operator"


def _scope(cur,user_id,instance_id):
    cur.execute("SELECT 1 FROM persona_instances WHERE user_id=%s AND id=%s",(user_id,instance_id))
    if cur.fetchone() is None:
        raise PermissionDenied("model registry scope unavailable")


def _current(cur,user_id):
    cur.execute("""SELECT revision,spec FROM model_registry_revisions WHERE user_id=%s
                   ORDER BY revision DESC LIMIT 1""",(user_id,))
    row=cur.fetchone()
    return RegistrySnapshot(user_id=user_id,revision=row["revision"] if row else 0,
                            spec=RegistrySpec.model_validate(row["spec"]) if row else RegistrySpec())


def _event(cur,user_id,instance_id,request_id,revision,*,kind="model.registry.replaced.v1",detail=None):
    stream_id=uuid5(NAMESPACE_URL,f"persona-agent/model-registry/{user_id}/{instance_id}")
    cur.execute("""INSERT INTO event_streams(stream_id,user_id,instance_id,domain)
                   VALUES(%s,%s,%s,'model-registry') ON CONFLICT(stream_id) DO NOTHING""",
                (stream_id,user_id,instance_id))
    cur.execute("""UPDATE event_streams SET last_sequence=last_sequence+1
                   WHERE stream_id=%s AND user_id=%s AND instance_id=%s RETURNING last_sequence""",
                (stream_id,user_id,instance_id))
    sequence=cur.fetchone()["last_sequence"]
    event_id=uuid4()
    cur.execute("""INSERT INTO events(event_id,event_type,schema_version,user_id,instance_id,
                  stream_id,stream_sequence,source_id,trust_level,correlation_id,payload)
                  VALUES(%s,%s,1,%s,%s,%s,%s,%s,'TRUSTED_PLATFORM',%s,%s::jsonb)""",
                (event_id,kind,user_id,instance_id,stream_id,sequence,REGISTRY_OPERATOR,request_id,
                 json.dumps({"registry_revision":revision,**(detail or {})})))
    cur.execute("INSERT INTO outbox(outbox_id,event_id) VALUES(%s,%s)",(uuid4(),event_id))
    return event_id


def replace_registry(connection,actor,command: ReplaceRegistry)->RegistrySnapshot:
    require_idle(connection)
    with connection.transaction(), connection.cursor(row_factory=dict_row) as cur:
        return _replace_registry_in_transaction(cur,actor,command)

def _replace_registry_in_transaction(cur,actor,command):
    """Owner-internal transaction entry; caller owns the short transaction."""
    if type(actor) is not TrustedPlatformActor or actor.source_id!=REGISTRY_OPERATOR:
        raise PermissionDenied("model registry requires trusted provisioning authority")
    if type(command) is not ReplaceRegistry:
        raise TypeError("expected registry replacement contract")
    # Validate a fresh detached representation even if a trusted caller used
    # model_copy(update=...) or model_construct to assemble a draft.
    command=ReplaceRegistry.model_validate_json(command.model_dump_json())
    fingerprint=hashlib.sha256(json.dumps(command.model_dump(mode="json"),
        sort_keys=True,separators=(",",":")).encode()).hexdigest()
    uid=actor.user_id
    cur.execute("SELECT id FROM users WHERE id=%s FOR NO KEY UPDATE",(uid,))
    if cur.fetchone() is None:
        raise PermissionDenied("model registry scope unavailable")
    _scope(cur,uid,command.instance_id)
    cur.execute("""SELECT revision,spec,request_sha256 FROM model_registry_revisions
                   WHERE user_id=%s AND request_id=%s""",(uid,command.request_id))
    prior=cur.fetchone()
    if prior:
        if prior["request_sha256"]!=fingerprint:
            raise IdempotencyConflict("registry request identity reused")
        return RegistrySnapshot(user_id=uid,revision=prior["revision"],
                                spec=RegistrySpec.model_validate(prior["spec"]))
    current=_current(cur,uid)
    if command.expected_revision!=current.revision:
        raise VersionConflict("model registry revision changed")
    if not set(current.spec.revoked_credentials)<=set(command.spec.revoked_credentials):
        raise VersionConflict("credential revocation cannot be reversed")
    # A removed or rotated reference must be explicitly retired unless
    # another current provider still legitimately shares that reference.
    old={p.credential.credential_id for p in current.spec.providers if p.credential}
    new={p.credential.credential_id for p in command.spec.providers if p.credential}
    if not old-new<=set(command.spec.revoked_credentials):
        raise VersionConflict("removed credential must be revoked")
    for restriction in command.spec.restrictions:
        _scope(cur,uid,restriction.instance_id)
    revision=current.revision+1
    event_id=_event(cur,uid,command.instance_id,command.request_id,revision)
    cur.execute("""INSERT INTO model_registry_revisions(user_id,revision,audit_instance_id,
                   request_id,request_sha256,spec,event_id) VALUES(%s,%s,%s,%s,%s,%s::jsonb,%s)""",
                (uid,revision,command.instance_id,command.request_id,fingerprint,
                 command.spec.model_dump_json(),event_id))
    return RegistrySnapshot(user_id=uid,revision=revision,spec=command.spec)


def read_registry(connection,actor,instance_id)->RegistrySnapshot:
    """Trusted runtime/operator internal read, independent of lifecycle."""
    require_idle(connection)
    if type(actor) is not TrustedPlatformActor or actor.source_id!=REGISTRY_OPERATOR:
        raise PermissionDenied("model registry requires trusted provisioning authority")
    with connection.transaction(),connection.cursor(row_factory=dict_row) as cur:
        _scope(cur,actor.user_id,instance_id)
        return _current(cur,actor.user_id)


def inspect_models(connection,token,instance_id):
    """Audited metadata. Do not return secret locators, endpoints or raw model IDs."""
    def query(cur,identity):
        current=_current(cur,identity.user_id)
        if not current.revision:
            return {"view":"models","available":False,"reason":"no registered configuration"}
        spec=current.spec
        from .model_admission import dispatch_metadata,usage_totals
        cur.execute("""SELECT profile_id,count(*) AS active_requests FROM model_dispatches
                       WHERE user_id=%s AND instance_id=%s AND status='ACTIVE'
                       GROUP BY profile_id ORDER BY profile_id LIMIT 65""",
                    (identity.user_id,identity.instance_id))
        active=cur.fetchall()
        return {"view":"models","available":True,"registry_revision":current.revision,
                "dispatches":dispatch_metadata(cur,identity.user_id,identity.instance_id),
                "usage":usage_totals(cur,identity.user_id,identity.instance_id),
                "scope_active_requests":{"records":[dict(r) for r in active[:64]],"truncated":len(active)>64,
                    "semantics":"this instance only; not total per-user profile occupancy"},
                "providers":[{"provider_id":p.provider_id,"kind":p.kind.value,"enabled":p.enabled,
                              "credential_configured":p.credential is not None,
                              "credential_revoked":bool(p.credential and p.credential.credential_id in spec.revoked_credentials),
                              "timeout_seconds":p.timeout_seconds} for p in spec.providers],
                "profiles":[p.model_dump(mode="json",exclude={"model"}) for p in spec.profiles],
                "policies":[p.model_dump(mode="json") for p in spec.policies],
                "restrictions":[r.model_dump(mode="json") for r in spec.restrictions
                                if r.instance_id==identity.instance_id],
                "semantics":"configured capability and local request slots; not provider health, monetary cost, physical GPU capacity, or execution authority"}
    return _authorized_read(connection,token,instance_id,InspectionAction.READ_METADATA,query)


def plan_current_route(connection,actor,request:RouteRequest):
    if type(request) is not RouteRequest:
        raise TypeError("expected model route request")
    snapshot=read_registry(connection,actor,request.instance_id)
    return plan_route(snapshot,request)
