"""Independent governance restoration pin; v1/v2 Memory pins stay unchanged."""
import hmac
from time import monotonic
from psycopg.rows import dict_row
from psycopg.errors import LockNotAvailable,DeadlockDetected,QueryCanceled
from .admin_configuration import _authority
from .operation_contracts import require_idle
from .operator_retention import _public
from .memory_restore_contracts import metadata_digest
from .retention_governance import _begin,_scope_args,_command,FLAGS
from .memory_owner_disposition import _receipt_parts
from .runtime import PermissionDenied,VersionConflict

TABLES=("memory_retention_governance_scopes","memory_retention_governance_revisions",
        "memory_owner_disposition_authorizations")
_TRIGGERS=(
    (TABLES[0],"immutable_retention_governance_scope","protect_private_admin_evidence"),
    (TABLES[1],"immutable_retention_governance_revision","protect_private_admin_evidence"),
    (TABLES[1],"exact_retention_governance_append","fence_retention_governance_append"),
    (TABLES[2],"immutable_memory_owner_disposition","protect_private_admin_evidence"),
    (TABLES[2],"exact_memory_owner_disposition_append","fence_owner_disposition_append"),
)


def governance_schema_evidence(cur):
    # Fixed catalog projection; do not infer trusted schema from names alone
    # when comparing a restore to an independently protected digest.
    cur.execute("""SELECT name,to_regclass(name) IS NOT NULL AS present
        FROM unnest(%s::text[]) AS names(name) ORDER BY name""",(list(TABLES),))
    rows=cur.fetchall()
    if len(rows)!=len(TABLES) or not all(r["present"] for r in rows):
        raise VersionConflict("retention governance schema unavailable")
    cur.execute("""SELECT r.rel,r.name,r.function_name,t.tgenabled::text AS enabled,p.proname,
                pg_get_triggerdef(t.oid) AS definition,pg_get_functiondef(p.oid) AS function_definition
        FROM unnest(%s::text[],%s::text[],%s::text[]) AS r(rel,name,function_name)
        LEFT JOIN pg_trigger t ON t.tgrelid=to_regclass(r.rel)
            AND t.tgname=r.name AND NOT t.tgisinternal
        LEFT JOIN pg_proc p ON p.oid=t.tgfoid ORDER BY r.rel,r.name""",
        ([t[0] for t in _TRIGGERS],[t[1] for t in _TRIGGERS],[t[2] for t in _TRIGGERS]))
    rows=cur.fetchall()
    if (len(rows)!=len(_TRIGGERS) or any(r["enabled"] not in ("O","A")
            or r["proname"]!=r["function_name"] or r["definition"] is None
            or r["function_definition"] is None for r in rows)):
        raise VersionConflict("retention governance triggers inconsistent")
    triggers=[{"relation":r["rel"],"name":r["name"],"enabled":r["enabled"],
               "definition_sha256":metadata_digest(r["definition"]),
               "function_sha256":metadata_digest(r["function_definition"])} for r in rows]
    cur.execute("""SELECT r.rel,c.conname,c.contype::text AS kind,c.convalidated,
                          pg_get_constraintdef(c.oid) AS definition
        FROM unnest(%s::text[]) AS r(rel)
        JOIN pg_constraint c ON c.conrelid=to_regclass(r.rel)
        ORDER BY r.rel,c.conname LIMIT 129""",(list(TABLES),))
    rows=cur.fetchall()
    if (len(rows)>128 or any(r["convalidated"] is not True or r["definition"] is None for r in rows)
            or {r["rel"] for r in rows if r["kind"]=="p"}!=set(TABLES)):
        raise VersionConflict("retention governance constraints inconsistent")
    constraints=[{"relation":r["rel"],"name":r["conname"],"kind":r["kind"],
                  "definition_sha256":metadata_digest(r["definition"])} for r in rows]
    return {"triggers":triggers,"constraints":constraints}


def _checkpoint(cur,auth):
    deadline=monotonic()+5
    def bounded():
        if monotonic()>deadline:
            raise VersionConflict("retention governance checkpoint time bound reached")
    args=_scope_args(auth)
    cur.execute("""SELECT EXISTS(SELECT 1 FROM memory_retention_governance_scopes
                   WHERE user_id=%s AND instance_id=%s) AS present""",args)
    scope_present=cur.fetchone()["present"]
    cur.execute("""SELECT g.*,e.event_type,e.trust_level,e.correlation_id,
           (e.payload=jsonb_build_object('revision',g.revision,'action',g.action,
            'approval_sha256',g.approval_sha256,'execution_authorized',false)) AS event_matches
        FROM memory_retention_governance_revisions g LEFT JOIN events e
          ON e.user_id=g.user_id AND e.instance_id=g.instance_id AND e.event_id=g.event_id
        WHERE g.user_id=%s AND g.instance_id=%s ORDER BY g.revision LIMIT 257""",args)
    ledger=cur.fetchall()
    if len(ledger)>256:
        raise VersionConflict("retention governance checkpoint row bound reached")
    if scope_present!=bool(ledger):
        raise VersionConflict("retention governance scope and ledger inconsistent")
    policy_at={}
    policies={}
    hold_at={}
    hold_revisions={}
    hold_changes_at={}
    current_policy=None
    holds={}
    ledger_evidence=[]
    for revision,row in enumerate(ledger,1):
        bounded()
        change=_command(row)
        if (row["revision"]!=revision or row["event_type"]!="memory.retention.governance.recorded.v1"
                or row["trust_level"]!="TRUSTED_PLATFORM" or row["correlation_id"]!=row["request_id"]
                or row["event_matches"] is not True):
            raise VersionConflict("retention governance event or revision inconsistent")
        if change.action=="SET_POLICY":
            if change.valid_until<=row["recorded_at"]:
                raise VersionConflict("retention policy was expired at recording")
            current_policy=revision
            policies[revision]=change
        elif change.action=="PLACE_HOLD":
            if change.hold_id in holds:
                raise VersionConflict("retention hold identity reused")
            holds[change.hold_id]=(change.memory_id,True)
        elif change.action=="RELEASE_HOLD":
            if holds.get(change.hold_id)!=(change.memory_id,True):
                raise VersionConflict("retention hold history inconsistent")
            holds[change.hold_id]=(change.memory_id,False)
        if change.action in ("PLACE_HOLD","RELEASE_HOLD"):
            hold_revisions[change.memory_id]=revision
        policy_at[revision]=current_policy
        hold_at[revision]=frozenset(mid for mid,active in holds.values() if active)
        hold_changes_at[revision]=dict(hold_revisions)
        ledger_evidence.append({**_public({k:v for k,v in row.items() if k!="command_json"}),
                                "change":change.model_dump(mode="json")})
    bounded()
    cur.execute("""SELECT a.*,e.event_type,e.trust_level,e.correlation_id,
           (e.payload=jsonb_build_object('kind',a.kind,'governance_revision',a.governance_revision,
            'approval_sha256',a.approval_sha256,'execution_authorized',false)) AS event_matches
        FROM memory_owner_disposition_authorizations a LEFT JOIN events e
          ON e.user_id=a.user_id AND e.instance_id=a.instance_id AND e.event_id=a.event_id
        WHERE a.user_id=%s AND a.instance_id=%s ORDER BY a.request_id LIMIT 257""",args)
    authorizations=cur.fetchall()
    if len(authorizations)>256:
        raise VersionConflict("owner disposition checkpoint row bound reached")
    owner_evidence=[]
    requests={row["request_id"] for row in ledger}
    for row in authorizations:
        bounded()
        change,pin=_receipt_parts(row)
        active=hold_at.get(pin.governance_revision)
        policy=policies.get(pin.policy_revision)
        changes=hold_changes_at.get(pin.governance_revision,{})
        if (row["request_id"] in requests or active is None or None in active
                or change.target.memory_id in active
                or policy_at[pin.governance_revision]!=pin.policy_revision or policy is None
                or policy.mode!="ALLOW_EXACT_OWNER_REVIEW" or not policy.hold_inventory_reviewed
                or not policy.residual_metadata.permits_review()
                or changes.get(None,0)>pin.policy_revision
                or changes.get(change.target.memory_id,0)>pin.policy_revision
                or not row["recorded_at"]<change.expires_at<=policy.valid_until
                or row["event_type"]!="memory.owner.disposition.reviewed.v1"
                or row["trust_level"]!="TRUSTED_PLATFORM" or row["correlation_id"]!=row["request_id"]
                or row["event_matches"] is not True):
            raise VersionConflict("owner disposition historical governance inconsistent")
        owner_evidence.append({**_public({k:v for k,v in row.items() if k!="command_json"}),
                                "change":change.model_dump(mode="json")})
    bounded()
    schema=governance_schema_evidence(cur)
    bounded()
    checkpoint={"contract_version":1,"user_id":str(auth.user_id),"instance_id":str(auth.instance_id),
        "governance_revision":len(ledger),"scope_present":scope_present,
        "governance_count":len(ledger),"governance_sha256":metadata_digest(ledger_evidence),
        "owner_review_count":len(authorizations),"owner_review_sha256":metadata_digest(owner_evidence),
        "schema_sha256":metadata_digest(schema)}
    return {**checkpoint,"checkpoint_sha256":metadata_digest({"domain":"memory.governance.restore.v1",
                                                           "checkpoint":checkpoint})}


def capture_governance_checkpoint(connection,auth,*,expected_sha256=None):
    require_idle(connection)
    _authority(auth)
    if expected_sha256 is not None and (type(expected_sha256) is not str or len(expected_sha256)!=64
            or any(c not in "0123456789abcdef" for c in expected_sha256)):
        raise PermissionDenied("independently retained scoped governance digest required")
    try:
        with connection.transaction(),connection.cursor(row_factory=dict_row) as cur:
            _begin(cur,auth,write=False)
            result={"type":"memory_governance_checkpoint",**_checkpoint(cur,auth),
                    "startup_authorized":False,"restoration_complete":False,**FLAGS}
            if expected_sha256 is not None:
                result.update(type="memory_governance_verification",
                    checkpoint_matches=hmac.compare_digest(result["checkpoint_sha256"],expected_sha256))
            return result
    except (LockNotAvailable,DeadlockDetected,QueryCanceled) as exc:
        raise VersionConflict("governance checkpoint unavailable; reload") from exc
