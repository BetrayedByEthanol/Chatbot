"""Versioned governance restoration pin including reserved bundle consumption.

The F7c3d12 governance v1 and Memory v1/v2 checkpoint domains are unchanged.
No match authorizes startup or certifies destructive effects.
"""
import hmac
from time import monotonic
from psycopg.rows import dict_row
from psycopg.errors import LockNotAvailable,DeadlockDetected,QueryCanceled
from .admin_configuration import _authority,LocalConfigurationAuthority
from .operation_contracts import require_idle
from .operator_retention import _public
from .memory_restore_contracts import metadata_digest
from .retention_governance import _begin,_scope_args,FLAGS
from .retention_governance_restore import _checkpoint
from .memory_disposition_bundle import (_receipt_parts_bundle,_reviews,_review_evidence,
    _reviews_digest,_object)
from .runtime import PermissionDenied,VersionConflict

TABLE="memory_disposition_bundle_consumptions"
GUARD="memory_bundle_consumption_activation_disabled"
_TRIGGERS=(
    (TABLE,"immutable_memory_bundle_consumption","protect_private_admin_evidence"),
    (TABLE,"exact_memory_bundle_consumption","fence_memory_bundle_consumption"),
    (TABLE,"memory_bundle_effect_commit_disabled","deny_bundle_consumption_commit"),
    ("memory_retention_governance_revisions","z_bundle_reserved_governance_request","fence_bundle_reserved_request"),
    ("memory_owner_disposition_authorizations","z_bundle_reserved_owner_request","fence_bundle_reserved_request"),
)
_FUNCTIONS=("memory_disposition_bundle_events(uuid,uuid,uuid)",
            "memory_disposition_bundle_required(uuid,uuid,uuid)")


def bundle_activation_guard(cur):
    cur.execute("""SELECT convalidated,pg_get_expr(conbin,conrelid) AS expression
        FROM pg_constraint WHERE conrelid=to_regclass(%s) AND conname=%s AND contype='c'""",(TABLE,GUARD))
    rows=cur.fetchall()
    return (len(rows)==1 and rows[0]["convalidated"] is True
            and rows[0]["expression"]=="false")


def bundle_schema_evidence(cur):
    cur.execute("""SELECT c.conname,c.contype::text AS kind,c.convalidated,
        pg_get_constraintdef(c.oid) AS definition
        FROM pg_constraint c WHERE c.conrelid=to_regclass(%s) AND c.contype IN ('c','f','p','u')
        ORDER BY c.conname LIMIT 65""",(TABLE,))
    constraints=cur.fetchall()
    if (len(constraints)>64 or not any(c["kind"]=="p" for c in constraints)
            or not any(c["kind"]=="u" and c["definition"]=="UNIQUE (user_id, instance_id, memory_id)"
                       for c in constraints)
            or any(c["convalidated"] is not True or c["definition"] is None for c in constraints)):
        raise VersionConflict("bundle consumption constraints inconsistent")
    if any(c["conname"]==GUARD for c in constraints) and not bundle_activation_guard(cur):
        raise VersionConflict("bundle consumption activation constraint inconsistent")
    cur.execute("""SELECT r.rel,r.name,r.function_name,t.tgenabled::text AS enabled,p.proname,
          t.tgdeferrable,t.tginitdeferred,pg_get_triggerdef(t.oid) AS definition,
          pg_get_functiondef(p.oid) AS function_definition
        FROM unnest(%s::text[],%s::text[],%s::text[]) AS r(rel,name,function_name)
        LEFT JOIN pg_trigger t ON t.tgrelid=to_regclass(r.rel)
            AND t.tgname=r.name AND NOT t.tgisinternal
        LEFT JOIN pg_proc p ON p.oid=t.tgfoid ORDER BY r.rel,r.name""",
        ([t[0] for t in _TRIGGERS],[t[1] for t in _TRIGGERS],[t[2] for t in _TRIGGERS]))
    rows=cur.fetchall()
    if (len(rows)!=len(_TRIGGERS) or any(r["enabled"] not in ("O","A")
            or r["proname"]!=r["function_name"] or r["definition"] is None
            or r["function_definition"] is None for r in rows)
            or any(r["name"]=="memory_bundle_effect_commit_disabled"
                   and not (r["tgdeferrable"] and r["tginitdeferred"]) for r in rows)):
        raise VersionConflict("bundle consumption triggers inconsistent")
    triggers=[{"relation":r["rel"],"name":r["name"],"enabled":r["enabled"],
               "definition_sha256":metadata_digest(r["definition"]),
               "function_sha256":metadata_digest(r["function_definition"])} for r in rows]
    cur.execute("""SELECT name,pg_get_functiondef(to_regprocedure(name)) AS definition
        FROM unnest(%s::text[]) AS names(name) ORDER BY name""",(list(_FUNCTIONS),))
    functions=cur.fetchall()
    if len(functions)!=len(_FUNCTIONS) or any(f["definition"] is None for f in functions):
        raise VersionConflict("bundle inventory functions inconsistent")
    return {"constraints":[{"name":c["conname"],"kind":c["kind"],
                            "definition_sha256":metadata_digest(c["definition"])} for c in constraints],
            "triggers":triggers,"functions":[{"name":f["name"],
            "definition_sha256":metadata_digest(f["definition"])} for f in functions]}


def _checkpoint_bundle(cur,auth):
    deadline=monotonic()+5
    def bounded():
        if monotonic()>deadline:
            raise VersionConflict("bundle checkpoint time bound reached")
    legacy=_checkpoint(cur,auth)
    bounded()
    schema=bundle_schema_evidence(cur)
    cur.execute("""SELECT c.*,e.event_type,e.trust_level,e.correlation_id,
           (e.payload=jsonb_build_object('governance_revision',c.governance_revision,
             'approval_sha256',c.approval_sha256,'review_count',cardinality(c.review_ids),
             'execution_authorized',false)) AS event_matches
        FROM memory_disposition_bundle_consumptions c LEFT JOIN events e
          ON e.user_id=c.user_id AND e.instance_id=c.instance_id AND e.event_id=c.event_id
        WHERE c.user_id=%s AND c.instance_id=%s ORDER BY c.request_id LIMIT 257""",_scope_args(auth))
    rows=cur.fetchall()
    if len(rows)>256:
        raise VersionConflict("bundle consumption checkpoint row bound reached")
    if rows and bundle_activation_guard(cur):
        raise VersionConflict("bundle rows contradict the disabled activation guard")
    seen=set()
    targets=set()
    evidence=[]
    for row in rows:
        bounded()
        request,pin=_receipt_parts_bundle(row)
        if (request.target.memory_id in targets or seen.intersection(request.review_ids)
                or row["event_type"]!="memory.owner.bundle.consumption.staged.v1"
                or row["trust_level"]!="TRUSTED_PLATFORM" or row["correlation_id"]!=row["request_id"]
                or row["event_matches"] is not True):
            raise VersionConflict("bundle consumption historical identity inconsistent")
        cur.execute("""SELECT 1 FROM memory_retention_governance_revisions
            WHERE user_id=%s AND instance_id=%s AND request_id=%s
            UNION ALL SELECT 1 FROM memory_owner_disposition_authorizations
            WHERE user_id=%s AND instance_id=%s AND request_id=%s LIMIT 1""",
            (*_scope_args(auth),request.request_id,*_scope_args(auth),request.request_id))
        if cur.fetchone() is not None:
            raise VersionConflict("bundle consumption request identity reused")
        owner=LocalConfigurationAuthority(auth.user_id,auth.instance_id,row["principal_id"])
        reviews=_reviews(cur,owner,request)
        keys=set()
        members=[]
        for review,change,review_pin in reviews:
            bounded()
            key=_object(change).key()
            if (key in keys or change.target!=request.target
                    or review_pin.governance_revision!=pin.governance_revision
                    or review_pin.policy_revision!=pin.policy_revision
                    or review_pin.manifest_sha256!=pin.manifest_sha256
                    or not review["recorded_at"]<=row["recorded_at"]<change.expires_at):
                raise VersionConflict("bundle consumption historical review mismatch")
            keys.add(key)
            members.append(_review_evidence(review,change,review_pin))
        if _reviews_digest(members)!=pin.reviews_sha256:
            raise VersionConflict("bundle consumption review digest mismatch")
        seen.update(request.review_ids)
        targets.add(request.target.memory_id)
        evidence.append({**_public({k:v for k,v in row.items() if k not in ("command_json","review_ids")}),
                         "request":request.model_dump(mode="json")})
    bounded()
    checkpoint={"contract_version":2,"user_id":str(auth.user_id),"instance_id":str(auth.instance_id),
        "governance_v1_sha256":legacy["checkpoint_sha256"],"bundle_count":len(rows),
        "bundle_sha256":metadata_digest(evidence),"bundle_schema_sha256":metadata_digest(schema)}
    return {**checkpoint,"checkpoint_sha256":metadata_digest({"domain":"memory.governance.restore.v2",
                                                              "checkpoint":checkpoint})}


def capture_bundle_governance_checkpoint(connection,auth,*,expected_sha256=None):
    require_idle(connection)
    _authority(auth)
    if expected_sha256 is not None and (type(expected_sha256) is not str or len(expected_sha256)!=64
            or any(c not in "0123456789abcdef" for c in expected_sha256)):
        raise PermissionDenied("independently retained scoped governance v2 digest required")
    try:
        with connection.transaction(),connection.cursor(row_factory=dict_row) as cur:
            _begin(cur,auth,write=False)
            result={"type":"memory_governance_v2_checkpoint",**_checkpoint_bundle(cur,auth),
                    "startup_authorized":False,"restoration_complete":False,**FLAGS}
            if expected_sha256 is not None:
                result.update(type="memory_governance_v2_verification",
                    checkpoint_matches=hmac.compare_digest(result["checkpoint_sha256"],expected_sha256))
            return result
    except (LockNotAvailable,DeadlockDetected,QueryCanceled) as exc:
        raise VersionConflict("bundle governance checkpoint unavailable; reload") from exc
