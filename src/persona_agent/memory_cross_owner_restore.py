"""Governance v4 preserves the cross-owner review ledger independently of live inventory."""
import hmac
from time import monotonic
from psycopg.rows import dict_row
from psycopg.errors import LockNotAvailable,DeadlockDetected,QueryCanceled
from .admin_configuration import _authority
from .operation_contracts import require_idle
from .retention_governance import _begin,_scope_args,FLAGS
from .memory_restore_contracts import metadata_digest
from .memory_owner_effect_restore import _checkpoint_effects
from .memory_cross_owner import _RECEIPTS,_receipt
from .memory_cross_owner_inventory import _CTES,_SURFACES,_COUNTS,UNRESOLVED
from .runtime import PermissionDenied,VersionConflict

TABLE="memory_cross_owner_reviews"


def cross_owner_schema_evidence(cur):
    cur.execute("""SELECT conname,contype::text AS kind,convalidated,
        pg_get_constraintdef(oid) AS definition FROM pg_constraint
        WHERE conrelid=to_regclass(%s) AND contype IN ('c','f','p','u')
        ORDER BY conname LIMIT 65""",(TABLE,))
    constraints=cur.fetchall()
    if (len(constraints)>64 or not any(c["kind"]=="p" and
            c["definition"]=="PRIMARY KEY (user_id, instance_id, request_id)" for c in constraints)
            or sum(c["kind"]=="f" for c in constraints)!=4
            or any(c["convalidated"] is not True or c["definition"] is None for c in constraints)):
        raise VersionConflict("cross-owner review constraints inconsistent")
    cur.execute("""SELECT t.tgname,t.tgenabled::text AS enabled,p.proname,
        pg_get_triggerdef(t.oid) AS definition,pg_get_functiondef(p.oid) AS function_definition
        FROM pg_trigger t JOIN pg_proc p ON p.oid=t.tgfoid
        WHERE t.tgrelid=to_regclass(%s) AND NOT t.tgisinternal
          AND t.tgname IN ('immutable_memory_cross_owner_review','exact_memory_cross_owner_review')
        ORDER BY t.tgname""",(TABLE,))
    triggers=cur.fetchall()
    if ([(r["tgname"],r["proname"]) for r in triggers]!=[
            ("exact_memory_cross_owner_review","fence_memory_cross_owner_review"),
            ("immutable_memory_cross_owner_review","protect_private_admin_evidence")]
            or any(r["enabled"] not in ("O","A") or r["definition"] is None
                   or r["function_definition"] is None for r in triggers)):
        raise VersionConflict("cross-owner review triggers inconsistent")
    return {"constraints":[{"name":r["conname"],"kind":r["kind"],
        "definition_sha256":metadata_digest(r["definition"])} for r in constraints],
        "triggers":[{"name":r["tgname"],"enabled":r["enabled"],
        "definition_sha256":metadata_digest(r["definition"]),
        "function_sha256":metadata_digest(r["function_definition"])} for r in triggers],
        "inventory_contract_sha256":metadata_digest({"ctes":_CTES,"surfaces":_SURFACES,
            "count_only":_COUNTS,"unresolved":UNRESOLVED})}


def _checkpoint_cross_owner(cur,auth):
    deadline=monotonic()+5
    def bounded():
        if monotonic()>deadline:
            raise VersionConflict("cross-owner checkpoint time bound reached")
    prior=_checkpoint_effects(cur,auth)
    bounded()
    schema=cross_owner_schema_evidence(cur)
    cur.execute(_RECEIPTS+""" WHERE r.user_id=%s AND r.instance_id=%s
        ORDER BY r.request_id LIMIT 257""",_scope_args(auth))
    rows=cur.fetchall()
    if len(rows)>256:
        raise VersionConflict("cross-owner review checkpoint bound reached")
    evidence=[]
    for row in rows:
        bounded()
        evidence.append(_receipt(row,replayed=False))
    bounded()
    checkpoint={"contract_version":4,"user_id":str(auth.user_id),"instance_id":str(auth.instance_id),
        "governance_v3_sha256":prior["checkpoint_sha256"],"cross_owner_review_count":len(rows),
        "cross_owner_reviews_sha256":metadata_digest(evidence),
        "cross_owner_schema_sha256":metadata_digest(schema)}
    return {**checkpoint,"checkpoint_sha256":metadata_digest({"domain":"memory.governance.restore.v4",
        "checkpoint":checkpoint})}


def capture_cross_owner_checkpoint(connection,auth,*,expected_sha256=None):
    require_idle(connection)
    _authority(auth)
    if expected_sha256 is not None and (type(expected_sha256) is not str or len(expected_sha256)!=64
            or any(c not in "0123456789abcdef" for c in expected_sha256)):
        raise PermissionDenied("independently retained scoped governance v4 digest required")
    try:
        with connection.transaction(),connection.cursor(row_factory=dict_row) as cur:
            _begin(cur,auth,write=False)
            result={"type":"memory_governance_v4_checkpoint",**_checkpoint_cross_owner(cur,auth),
                    "startup_authorized":False,"restoration_complete":False,
                    "dependency_closure_complete":False,**FLAGS}
            if expected_sha256 is not None:
                result.update(type="memory_governance_v4_verification",
                    checkpoint_matches=hmac.compare_digest(result["checkpoint_sha256"],expected_sha256))
            return result
    except (LockNotAvailable,DeadlockDetected,QueryCanceled) as exc:
        raise VersionConflict("cross-owner checkpoint unavailable; reload") from exc
