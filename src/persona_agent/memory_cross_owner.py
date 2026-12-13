"""Read-only inventory and immutable owner attestations, no disposition execution."""
from uuid import UUID
from time import monotonic
from psycopg.rows import dict_row
from psycopg.errors import UniqueViolation,LockNotAvailable,DeadlockDetected,QueryCanceled,CheckViolation,RaiseException
from pydantic import ValidationError

from .admin_configuration import _authority,LocalConfigurationAuthority
from .operation_contracts import require_idle
from .operator_retention import _public
from .memory_restore_contracts import metadata_digest
from .memory_owner_disposition import _assess_target
from .retention_governance import (_begin,_scope_args,_current_revision,_policy_assessment,
    _now,_confirm,_event,FLAGS)
from .memory_cross_owner_contracts import (CrossOwnerInventoryRequest,CrossOwnerReview,
    CrossOwnerReconciliation,DependencyIdentity,OWNERS)
from .memory_cross_owner_inventory import inventory,UNRESOLVED
from .runtime import PermissionDenied,VersionConflict,IdempotencyConflict

EVENT="memory.cross_owner.review.recorded.v1"
BOUNDARIES={"dependency_closure_complete":False,"owner_effects_verified":False,
    "external_copies_verified":False,"activation_ready":False,**FLAGS}


def _validate(auth,request,kind):
    _authority(auth)
    if type(request) is not kind:
        raise TypeError("expected exact cross-owner command")
    return kind.model_validate_json(request.model_dump_json())


def _digest(auth,change,manifest,policy_revision):
    return metadata_digest({"domain":"memory.cross_owner.review.v1",
        "user_id":str(auth.user_id),"instance_id":str(auth.instance_id),
        "principal_id":str(auth.principal_id),"change":change.model_dump(mode="json"),
        "manifest_sha256":manifest,"policy_revision":policy_revision})


def _snapshot(cur,auth,request,*,write=False,exclusive_history=False):
    deadline=monotonic()+5
    prep,assessment,blockers=_assess_target(cur,auth,request.target,write=write,
        exclusive_history=exclusive_history)
    epoch=_current_revision(cur,auth)
    if epoch!=request.expected_governance_revision:
        blockers.append("GOVERNANCE_REVISION_CHANGED")
    cur.execute("""SELECT 1 FROM memory_disposition_bundle_consumptions
        WHERE user_id=%s AND instance_id=%s AND memory_id=%s""",
        (*_scope_args(auth),request.target.memory_id))
    if cur.fetchone() is not None:
        blockers.append("DIRECT_BUNDLE_ALREADY_CONSUMED")
    if monotonic()>deadline:
        raise VersionConflict("cross-owner inventory time bound reached")
    grouped,uncertainties,sha=inventory(cur,auth,request.target)
    if monotonic()>deadline:
        raise VersionConflict("cross-owner inventory time bound reached")
    return prep,assessment,epoch,grouped,uncertainties,sha,blockers


def _keys(entries):
    return {DependencyIdentity.model_validate(e["identity"]).key() for e in entries}


def _coverage(change,entries):
    expected=_keys(entries)
    reviewed={d.identity.key() for d in change.decisions}
    missing=[e["identity"] for e in entries if DependencyIdentity.model_validate(e["identity"]).key() not in reviewed]
    unexpected=[d.identity.model_dump(mode="json") for d in change.decisions if d.identity.key() not in expected]
    return missing,unexpected


def _base(auth,request,snapshot):
    _,assessment,epoch,grouped,uncertainties,sha,blockers=snapshot
    return {"user_id":str(auth.user_id),"instance_id":str(auth.instance_id),
        "principal_id":str(auth.principal_id),"target":request.target.model_dump(mode="json"),
        "current_governance_revision":epoch,"manifest_sha256":assessment["manifest_sha256"],
        "inventory_sha256":sha,"blockers":sorted(set(blockers)),
        "owners":[{"owner":owner,"count":len(grouped[owner]),"required":grouped[owner],
            "unresolved":UNRESOLVED[owner]} for owner in OWNERS],
        "count_only_uncertainties":uncertainties,**BOUNDARIES}


def preview_cross_owner_inventory(connection,auth,request):
    require_idle(connection)
    request=_validate(auth,request,CrossOwnerInventoryRequest)
    try:
        with connection.transaction(),connection.cursor(row_factory=dict_row) as cur:
            _begin(cur,auth,write=False)
            snapshot=_snapshot(cur,auth,request)
            return {"type":"memory_cross_owner_inventory",**_base(auth,request,snapshot)}
    except (LockNotAvailable,DeadlockDetected,QueryCanceled) as exc:
        raise VersionConflict("cross-owner inventory unavailable; reload") from exc


def _assess_review(cur,auth,change,*,write=False):
    snapshot=_snapshot(cur,auth,change,write=write)
    prep,assessment,epoch,grouped,uncertainties,sha,blockers=snapshot
    _,policy_revision,policy_blockers=_policy_assessment(cur,auth,change.target.memory_id,
        policy_ref=prep["policy_ref"],request_recorded_at=prep["request_recorded_at"],expires_at=change.expires_at)
    blockers.extend(policy_blockers)
    cur.execute("""SELECT count(*) AS n FROM (SELECT 1 FROM memory_cross_owner_reviews
        WHERE user_id=%s AND instance_id=%s LIMIT 256) bounded""",_scope_args(auth))
    if cur.fetchone()["n"]>=256:
        blockers.append("CROSS_OWNER_REVIEW_LEDGER_BOUND_REACHED")
    if sha!=change.expected_inventory_sha256:
        blockers.append("CROSS_OWNER_INVENTORY_CHANGED")
    missing,unexpected=_coverage(change,grouped[change.owner])
    if missing:
        blockers.append("OWNER_DEPENDENCY_DECISIONS_MISSING")
    if unexpected:
        blockers.append("OWNER_DEPENDENCY_DECISIONS_UNEXPECTED")
    digest=None
    if not blockers:
        digest=_digest(auth,change,assessment["manifest_sha256"],policy_revision)
    return {"type":"memory_cross_owner_review_preview",
        "user_id":str(auth.user_id),"instance_id":str(auth.instance_id),"principal_id":str(auth.principal_id),
        "change":change.model_dump(mode="json"),"current_governance_revision":epoch,
        "policy_revision":policy_revision,"manifest_sha256":assessment["manifest_sha256"],
        "inventory_sha256":sha,"missing":missing,"unexpected":unexpected,
        "required":grouped[change.owner],"unresolved":UNRESOLVED[change.owner],
        "count_only_uncertainties":[u for u in uncertainties if u["owner"]==change.owner],
        "review_recordable":digest is not None,"approval_sha256":digest,"blockers":sorted(set(blockers)),
        **BOUNDARIES}


def preview_cross_owner_review(connection,auth,change):
    require_idle(connection)
    change=_validate(auth,change,CrossOwnerReview)
    try:
        with connection.transaction(),connection.cursor(row_factory=dict_row) as cur:
            _begin(cur,auth,write=False)
            return _assess_review(cur,auth,change)
    except (LockNotAvailable,DeadlockDetected,QueryCanceled) as exc:
        raise VersionConflict("cross-owner review unavailable; reload") from exc


# Fixed event metadata check; no event payload is returned or hashed.
_RECEIPTS="""SELECT r.*,e.event_type,e.schema_version,e.trust_level,e.correlation_id,
    (e.payload=jsonb_build_object('owner',r.owner,'governance_revision',r.governance_revision,
        'inventory_sha256',r.inventory_sha256,'approval_sha256',r.approval_sha256,
        'decision_count',r.decision_count,'execution_authorized',false)) AS event_matches,
    EXISTS(SELECT 1 FROM outbox o WHERE o.event_id=r.event_id) AS outbox_present
    FROM memory_cross_owner_reviews r LEFT JOIN events e
        ON e.user_id=r.user_id AND e.instance_id=r.instance_id AND e.event_id=r.event_id"""


def _parts(row):
    try:
        change=CrossOwnerReview.model_validate(row["command_json"])
        auth=LocalConfigurationAuthority(row["user_id"],row["instance_id"],row["principal_id"])
        if (row["request_id"]!=change.request_id or row["owner"]!=change.owner
                or row["memory_id"]!=change.target.memory_id or row["expires_at"]!=change.expires_at
                or row["governance_revision"]!=change.expected_governance_revision
                or row["inventory_sha256"]!=change.expected_inventory_sha256
                or row["decision_count"]!=len(change.decisions)
                or row["approval_sha256"]!=_digest(auth,change,row["manifest_sha256"],row["policy_revision"])
                or row["event_type"]!=EVENT or row["schema_version"]!=1
                or row["trust_level"]!="TRUSTED_PLATFORM" or row["correlation_id"]!=row["request_id"]
                or row["event_matches"] is not True or row["outbox_present"] is not True
                or not row["recorded_at"]<row["expires_at"]):
            raise ValueError("cross-owner receipt metadata mismatch")
        return change
    except (ValidationError,ValueError,TypeError) as exc:
        raise VersionConflict("cross-owner review evidence inconsistent") from exc


def _prior(cur,auth,request_id):
    cur.execute(_RECEIPTS+" WHERE r.user_id=%s AND r.instance_id=%s AND r.request_id=%s",
                (*_scope_args(auth),request_id))
    row=cur.fetchone()
    if row is not None and row["principal_id"]!=auth.principal_id:
        raise PermissionDenied("exact cross-owner review unavailable")
    return row


def _receipt(row,*,replayed):
    change=_parts(row)
    return {"type":"memory_cross_owner_review_receipt",
        **_public({k:v for k,v in row.items() if k not in ("command_json","event_matches","outbox_present")}),
        "change":change.model_dump(mode="json"),"historical_only":True,
        "review_recorded":True,"replayed":replayed,**BOUNDARIES}


def apply_cross_owner_review(connection,auth,change,*,confirmed_sha256):
    require_idle(connection)
    change=_validate(auth,change,CrossOwnerReview)
    try:
        with connection.transaction(),connection.cursor(row_factory=dict_row) as cur:
            _begin(cur,auth,write=True)
            prior=_prior(cur,auth,change.request_id)
            if prior is not None:
                if _parts(prior)!=change:
                    raise IdempotencyConflict("cross-owner review request identity reused")
                _confirm(prior["approval_sha256"],confirmed_sha256)
                return _receipt(prior,replayed=True)
            draft=_assess_review(cur,auth,change,write=True)
            if not draft["review_recordable"]:
                raise VersionConflict("cross-owner review blocked: "+",".join(draft["blockers"]))
            digest=draft["approval_sha256"]
            _confirm(digest,confirmed_sha256)
            event=_event(cur,auth,EVENT,change.request_id,
                {"owner":change.owner,"governance_revision":change.expected_governance_revision,
                 "inventory_sha256":change.expected_inventory_sha256,"approval_sha256":digest,
                 "decision_count":len(change.decisions)})
            cur.execute("""INSERT INTO memory_cross_owner_reviews
                (user_id,instance_id,request_id,principal_id,memory_id,owner,governance_revision,
                 policy_revision,manifest_sha256,inventory_sha256,approval_sha256,decision_count,command_json,
                 expires_at,event_id)
                VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s,%s)""",
                (*_scope_args(auth),change.request_id,auth.principal_id,change.target.memory_id,
                 change.owner,change.expected_governance_revision,draft["policy_revision"],
                 draft["manifest_sha256"],change.expected_inventory_sha256,digest,len(change.decisions),
                 change.model_dump_json(),change.expires_at,event))
            return _receipt(_prior(cur,auth,change.request_id),replayed=False)
    except UniqueViolation as exc:
        raise IdempotencyConflict("cross-owner review request already recorded") from exc
    except (LockNotAvailable,DeadlockDetected,QueryCanceled,CheckViolation,RaiseException) as exc:
        raise VersionConflict("cross-owner review unavailable; reload") from exc


def read_cross_owner_review(connection,auth,request_id):
    require_idle(connection)
    _authority(auth)
    if type(request_id) is not UUID:
        raise ValueError("exact cross-owner review identity required")
    with connection.transaction(),connection.cursor(row_factory=dict_row) as cur:
        _begin(cur,auth,write=False)
        row=_prior(cur,auth,request_id)
        if row is None:
            raise PermissionDenied("exact cross-owner review unavailable")
        return _receipt(row,replayed=False)


def reconcile_cross_owner_reviews(connection,auth,request):
    require_idle(connection)
    request=_validate(auth,request,CrossOwnerReconciliation)
    try:
        with connection.transaction(),connection.cursor(row_factory=dict_row) as cur:
            _begin(cur,auth,write=False)
            snapshot=_snapshot(cur,auth,request)
            prep,assessment,epoch,grouped,uncertainties,sha,blockers=snapshot
            cur.execute(_RECEIPTS+""" WHERE r.user_id=%s AND r.instance_id=%s AND r.principal_id=%s
                AND r.memory_id=%s AND r.request_id=ANY(%s::uuid[]) ORDER BY r.request_id""",
                (*_scope_args(auth),auth.principal_id,request.target.memory_id,list(request.review_ids)))
            rows=cur.fetchall()
            if [r["request_id"] for r in rows]!=list(request.review_ids):
                raise PermissionDenied("exact scoped cross-owner reviews unavailable")
            changes=[_parts(row) for row in rows]
            policy_revision=None
            if changes:
                _,policy_revision,policy_blockers=_policy_assessment(cur,auth,request.target.memory_id,
                    policy_ref=prep["policy_ref"],request_recorded_at=prep["request_recorded_at"],
                    expires_at=max(c.expires_at for c in changes))
                blockers.extend(policy_blockers)
            now=_now(cur)
            reviewed={}
            duplicate=[]
            stale=[]
            for row,change in zip(rows,changes):
                if change.owner in reviewed:
                    duplicate.append(change.owner)
                reviewed[change.owner]=str(change.request_id)
                missing,unexpected=_coverage(change,grouped[change.owner])
                if (change.target!=request.target or change.expected_governance_revision!=epoch
                        or row["policy_revision"]!=policy_revision
                        or row["manifest_sha256"]!=assessment["manifest_sha256"]
                        or change.expected_inventory_sha256!=sha or change.expires_at<=now or missing or unexpected):
                    stale.append(change.owner)
            missing=[owner for owner in OWNERS if owner not in reviewed]
            if missing:
                blockers.append("CROSS_OWNER_REVIEWS_MISSING")
            if duplicate:
                blockers.append("CROSS_OWNER_DUPLICATE_OWNER_REVIEW")
            if stale:
                blockers.append("CROSS_OWNER_REVIEW_STALE")
            return {"type":"memory_cross_owner_reconciliation",**_base(auth,request,snapshot),
                "review_ids":reviewed,"missing_owners":missing,"duplicate_owners":sorted(set(duplicate)),
                "stale_owners":sorted(set(stale)),"review_coverage_matches":not blockers,
                "blockers":sorted(set(blockers)),
                "remaining_activation_blockers":["DEPENDENCY_CLOSURE_INCOMPLETE",
                    "INDEPENDENT_OWNER_AND_EXTERNAL_AUTHORITY_UNVERIFIED",
                    "OWNER_REMEDIATION_AND_LATE_WRITE_FENCES_UNVERIFIED",
                    "PRODUCTION_DESTRUCTIVE_ACTIVATION_DISABLED"]}
    except (LockNotAvailable,DeadlockDetected,QueryCanceled) as exc:
        raise VersionConflict("cross-owner reconciliation unavailable; reload") from exc
