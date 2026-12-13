"""Governance v3 pins reserved effect receipts and exact verified postconditions."""
import hmac
from time import monotonic
from psycopg.rows import dict_row
from psycopg.errors import LockNotAvailable,DeadlockDetected,QueryCanceled
from .admin_configuration import _authority,LocalConfigurationAuthority
from .operation_contracts import require_idle
from .retention_governance import _begin,_scope_args,FLAGS
from .memory_restore_contracts import metadata_digest
from .memory_disposition_bundle_restore import _checkpoint_bundle
from .memory_owner_effects import _effect_history
from .runtime import PermissionDenied,VersionConflict

TABLE="memory_owner_removal_effect_receipts"
GUARD="memory_owner_effect_receipt_activation_disabled"
_TRIGGERS=(
    (TABLE,"immutable_memory_owner_effect_receipt","protect_private_admin_evidence"),
    (TABLE,"memory_owner_effect_receipt_postconditions","verify_memory_owner_effect_receipt"),
    ("memory_disposition_bundle_consumptions","stamp_memory_bundle_transaction","stamp_memory_bundle_transaction"),
    ("memory_records","fence_pending_memory_erasure_revision","fence_pending_memory_erasure_revision"),
)
_FUNCTIONS=("memory_bundle_staged_here(uuid,uuid,uuid)",
    "memory_owner_effects_match(uuid,uuid,uuid)","fence_prepared_memory_copy()")


def effect_activation_guard(cur):
    cur.execute("""SELECT convalidated,pg_get_expr(conbin,conrelid) AS expression
        FROM pg_constraint WHERE conrelid=to_regclass(%s) AND conname=%s AND contype='c'""",(TABLE,GUARD))
    rows=cur.fetchall()
    return len(rows)==1 and rows[0]["convalidated"] is True and rows[0]["expression"]=="false"


def effect_schema_evidence(cur):
    cur.execute("""SELECT c.conname,c.contype::text AS kind,c.convalidated,
        pg_get_constraintdef(c.oid) AS definition FROM pg_constraint c
        WHERE c.conrelid=to_regclass(%s) AND c.contype IN ('c','f','p','u')
        ORDER BY c.conname LIMIT 65""",(TABLE,))
    constraints=cur.fetchall()
    if (len(constraints)>64 or not any(c["kind"]=="p" for c in constraints)
            or not any(c["kind"]=="u" and c["definition"]=="UNIQUE (user_id, instance_id, memory_id)"
                       for c in constraints)
            or any(c["convalidated"] is not True or c["definition"] is None for c in constraints)):
        raise VersionConflict("owner effect receipt constraints inconsistent")
    if any(c["conname"]==GUARD for c in constraints) and not effect_activation_guard(cur):
        raise VersionConflict("owner effect activation constraint inconsistent")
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
            or any(r["name"]=="memory_owner_effect_receipt_postconditions"
                   and not (r["tgdeferrable"] and r["tginitdeferred"]) for r in rows)):
        raise VersionConflict("owner effect receipt triggers inconsistent")
    cur.execute("""SELECT name,pg_get_functiondef(to_regprocedure(name)) AS definition
        FROM unnest(%s::text[]) AS names(name) ORDER BY name""",(list(_FUNCTIONS),))
    functions=cur.fetchall()
    if len(functions)!=len(_FUNCTIONS) or any(f["definition"] is None for f in functions):
        raise VersionConflict("owner effect functions inconsistent")
    cur.execute("""SELECT a.attnotnull,format_type(a.atttypid,a.atttypmod) AS type
        FROM pg_attribute a WHERE a.attrelid=to_regclass('memory_disposition_bundle_consumptions')
            AND a.attname='staging_transaction_id' AND NOT a.attisdropped""")
    stamp=cur.fetchone()
    if stamp!={"attnotnull":True,"type":"text"}:
        raise VersionConflict("bundle transaction stamp unavailable")
    return {"constraints":[{"name":c["conname"],"kind":c["kind"],
                            "definition_sha256":metadata_digest(c["definition"])} for c in constraints],
            "triggers":[{"relation":r["rel"],"name":r["name"],"enabled":r["enabled"],
                "definition_sha256":metadata_digest(r["definition"]),
                "function_sha256":metadata_digest(r["function_definition"])} for r in rows],
            "functions":[{"name":f["name"],"definition_sha256":metadata_digest(f["definition"])} for f in functions],
            "transaction_stamp":stamp}


def _checkpoint_effects(cur,auth):
    deadline=monotonic()+5
    def bounded():
        if monotonic()>deadline:
            raise VersionConflict("owner effect checkpoint time bound reached")
    prior=_checkpoint_bundle(cur,auth)
    bounded()
    schema=effect_schema_evidence(cur)
    cur.execute("""SELECT b.request_id,b.principal_id,r.bundle_request_id,r.recorded_at
        FROM memory_disposition_bundle_consumptions b
        LEFT JOIN memory_owner_removal_effect_receipts r ON r.user_id=b.user_id AND r.instance_id=b.instance_id
            AND r.bundle_request_id=b.request_id
        WHERE b.user_id=%s AND b.instance_id=%s ORDER BY b.request_id LIMIT 257""",_scope_args(auth))
    rows=cur.fetchall()
    if len(rows)>256:
        raise VersionConflict("owner effect receipt checkpoint bound reached")
    if rows and effect_activation_guard(cur):
        raise VersionConflict("owner effects contradict disabled activation")
    evidence=[]
    for row in rows:
        bounded()
        if row["bundle_request_id"] is None:
            raise VersionConflict("bundle consumption has no verified owner effect receipt")
        owner=LocalConfigurationAuthority(auth.user_id,auth.instance_id,row["principal_id"])
        history=_effect_history(cur,owner,row["request_id"])
        evidence.append({"receipt":history["receipt"],"recorded_at":row["recorded_at"].isoformat()})
    bounded()
    checkpoint={"contract_version":3,"user_id":str(auth.user_id),"instance_id":str(auth.instance_id),
        "governance_v2_sha256":prior["checkpoint_sha256"],"effect_receipt_count":len(rows),
        "effects_sha256":metadata_digest(evidence),"effect_schema_sha256":metadata_digest(schema)}
    return {**checkpoint,"checkpoint_sha256":metadata_digest({"domain":"memory.governance.restore.v3",
        "checkpoint":checkpoint})}


def capture_owner_effect_checkpoint(connection,auth,*,expected_sha256=None):
    require_idle(connection)
    _authority(auth)
    if expected_sha256 is not None and (type(expected_sha256) is not str or len(expected_sha256)!=64
            or any(c not in "0123456789abcdef" for c in expected_sha256)):
        raise PermissionDenied("independently retained scoped governance v3 digest required")
    try:
        with connection.transaction(),connection.cursor(row_factory=dict_row) as cur:
            _begin(cur,auth,write=False)
            result={"type":"memory_governance_v3_checkpoint",**_checkpoint_effects(cur,auth),
                    "startup_authorized":False,"restoration_complete":False,**FLAGS}
            if expected_sha256 is not None:
                result.update(type="memory_governance_v3_verification",
                    checkpoint_matches=hmac.compare_digest(result["checkpoint_sha256"],expected_sha256))
            return result
    except (LockNotAvailable,DeadlockDetected,QueryCanceled) as exc:
        raise VersionConflict("owner effect checkpoint unavailable; reload") from exc
