"""Exact confirmed, non-destructive owner remediation from cross-owner reviews."""
from uuid import UUID
from psycopg.rows import dict_row
from psycopg.errors import UniqueViolation,LockNotAvailable,DeadlockDetected,QueryCanceled,CheckViolation,RaiseException
from pydantic import ValidationError

from .admin_configuration import _authority,LocalConfigurationAuthority
from .operation_contracts import require_idle
from .operator_retention import _public
from .memory_restore_contracts import metadata_digest
from .memory_cross_owner import _snapshot,_coverage,_prior as _review_prior,_parts as _review_parts,BOUNDARIES
from .memory_owner_remediation_contracts import OwnerRemediationRequest
from .retention_governance import _begin,_scope_args,_policy_assessment,_confirm,_event,_now
from .runtime import PermissionDenied,VersionConflict,IdempotencyConflict
from .conversation_contracts import StaleHistoricalContext
from .conversation_retention import exclusion_surface,exclusion_plan,EXCLUSION_TARGETS,EXCLUSION_OUTCOMES,EXCLUSION_OWNERS,EXCLUSION_SCOPE_COLUMNS

EVENT="memory.owner.remediation.recorded.v1"
# Only these owner-specific actions are admitted. No caller-supplied SQL.
_SURFACES={"EMOTION":("emotion_state","REAPPRAISE_OR_REBUILD_REQUIRED"),
    "RELATIONSHIP":("relationship_state","REAPPRAISE_OR_REBUILD_REQUIRED"),
    "RUNTIME":("operation","CANCEL_OR_REVALIDATE_REQUIRED"),
    "COGNITION":("reflection","REAPPRAISE_OR_REBUILD_REQUIRED")}
_TABLES={"EMOTION":"persona_emotion_state","RELATIONSHIP":"relationship_state","RUNTIME":"operations",
    "COGNITION":"cognitive_reflections"}


def _validate(auth,change):
    _authority(auth)
    if type(change) is not OwnerRemediationRequest:
        raise TypeError("expected exact owner remediation request")
    return OwnerRemediationRequest.model_validate_json(change.model_dump_json())


def _decision(auth,change,review):
    if change.owner in EXCLUSION_OWNERS:
        return exclusion_surface(change,review)
    surface,disposition=_SURFACES[change.owner]
    if review.owner!=change.owner or (change.owner in ("EMOTION","RELATIONSHIP") and change.object_id!=auth.instance_id):
        raise PermissionDenied("exact owner remediation target required")
    if not any(d.identity.surface==surface and d.identity.object_id==change.object_id
               and d.disposition==disposition for d in review.decisions):
        raise PermissionDenied("exact required remediation decision unavailable")


def _digest(auth,change,review_digest,plan):
    # The owner event is not known at preview. Everything else is exact;
    # neither actual mood/rapport nor content enters this digest.
    return metadata_digest({"domain":"memory.owner.remediation.v1",
        "user_id":str(auth.user_id),"instance_id":str(auth.instance_id),
        "principal_id":str(auth.principal_id),"change":change.model_dump(mode="json"),
        "review_approval_sha256":review_digest,
        "plan":_public({k:v for k,v in plan.items() if k!="owner_event_id"})})


def _owner_plan(cur,auth,change,review,*,apply=False):
    if change.owner in EXCLUSION_OWNERS:
        return exclusion_plan(cur,auth,change,review,apply=apply)
    if change.owner=="COGNITION":
        from .cognitive_lineage import _reject_withdrawn_reflection
        return _reject_withdrawn_reflection(cur,*_scope_args(auth),change.object_id,
            review.target.memory_id,change.expected_version,apply=apply)
    if change.owner=="EMOTION":
        from .emotion_state import _reappraise_retention_projection
        return _reappraise_retention_projection(cur,*_scope_args(auth),change.expected_version,apply=apply)
    if change.owner=="RELATIONSHIP":
        from .relationship_state import _reappraise_retention_projection
        return _reappraise_retention_projection(cur,*_scope_args(auth),change.expected_version,apply=apply)
    from .lifecycle import TrustedPlatformActor
    from .operation_control import _invalidate_withdrawn_operation
    actor=TrustedPlatformActor(user_id=auth.user_id,source_id="retention.owner-remediation")
    return _invalidate_withdrawn_operation(cur,actor,auth.instance_id,change.object_id,
        review.target.memory_id,change.expected_version,apply=apply)


def _assess(cur,auth,change,*,write=False):
    row=_review_prior(cur,auth,change.review_id)
    if row is None:
        raise PermissionDenied("exact cross-owner review unavailable")
    review=_review_parts(row)
    surface=_decision(auth,change,review)
    # Owner row before historical lock, as in ordinary owner commit. No
    # waiting on a conflicting worker while holding governance scope.
    if write:
        user_col,instance_col="user_id","instance_id"
        if change.owner in EXCLUSION_OWNERS:
            table,key=EXCLUSION_TARGETS[surface]
            user_col,instance_col=EXCLUSION_SCOPE_COLUMNS.get(surface,(user_col,instance_col))
            version="0"
        else:
            table=_TABLES[change.owner]
            version="review_version" if change.owner=="COGNITION" else "version"
            key={"RUNTIME":"operation_id","COGNITION":"reflection_id"}.get(change.owner)
        cur.execute(f"""SELECT {version} AS version FROM {table} WHERE {user_col}=%s AND {instance_col}=%s"""
            +(f" AND {key}=%s" if key else "")+" FOR UPDATE NOWAIT",
            (*_scope_args(auth),change.object_id) if key else _scope_args(auth))
        locked=cur.fetchone()
        if locked is None or locked["version"]!=change.expected_version:
            raise VersionConflict("owner remediation target version changed")
    cur.execute("""SELECT 1 FROM memory_owner_remediation_receipts WHERE user_id=%s AND instance_id=%s
        AND review_id=%s""",(*_scope_args(auth),change.review_id))
    if cur.fetchone() is not None:
        raise VersionConflict("owner review already used for remediation")
    cur.execute("""SELECT count(*) AS n FROM (SELECT 1 FROM memory_owner_remediation_receipts
        WHERE user_id=%s AND instance_id=%s LIMIT 256) bounded""",_scope_args(auth))
    if cur.fetchone()["n"]>=256:
        raise VersionConflict("owner remediation receipt bound reached")
    prep,assessment,epoch,grouped,uncertainties,sha,blockers=_snapshot(cur,auth,review,write=write,
        exclusive_history=change.owner=="COGNITION" or change.owner in EXCLUSION_OWNERS)
    _,policy_revision,policy_blockers=_policy_assessment(cur,auth,review.target.memory_id,
        policy_ref=prep["policy_ref"],request_recorded_at=prep["request_recorded_at"],expires_at=review.expires_at)
    blockers.extend(policy_blockers)
    missing,unexpected=_coverage(review,grouped[review.owner])
    if (missing or unexpected or sha!=row["inventory_sha256"] or epoch!=row["governance_revision"]
            or policy_revision!=row["policy_revision"] or assessment["manifest_sha256"]!=row["manifest_sha256"]):
        blockers.append("CROSS_OWNER_REVIEW_STALE")
    plan=None
    if not blockers:
        try:
            plan=_owner_plan(cur,auth,change,review)
        except VersionConflict:
            blockers.append("OWNER_REMEDIATION_NOT_ELIGIBLE")
    if plan is not None and plan["historical_revision"]!=review.target.expected_historical_revision:
        blockers.append("HISTORICAL_REVISION_CHANGED")
    digest=None if blockers else _digest(auth,change,row["approval_sha256"],plan)
    return review,row,plan,{"type":"memory_owner_remediation_preview","change":change.model_dump(mode="json"),
        "user_id":str(auth.user_id),"instance_id":str(auth.instance_id),"principal_id":str(auth.principal_id),
        "review_approval_sha256":row["approval_sha256"],"plan":None if plan is None else _public(plan),
        "approval_sha256":digest,"remediation_allowed":digest is not None,"blockers":sorted(set(blockers)),
        "remediation_committed":False,"operation_stop_confirmed":False,**BOUNDARIES}


def preview_owner_remediation(connection,auth,change):
    require_idle(connection)
    change=_validate(auth,change)
    try:
        with connection.transaction(),connection.cursor(row_factory=dict_row) as cur:
            _begin(cur,auth,write=False)
            return _assess(cur,auth,change)[-1]
    except (LockNotAvailable,DeadlockDetected,QueryCanceled) as exc:
        raise VersionConflict("owner remediation unavailable; reload") from exc


# Validate content-free event metadata independently of mutable owner state.
# Historical evidence is not proof that a later projection is still current.
_RECEIPTS="""SELECT r.*,e.event_type,e.schema_version,e.trust_level,e.correlation_id,
    (e.payload=jsonb_build_object('review_id',r.review_id,'owner',r.owner,'object_id',r.object_id,
        'approval_sha256',r.approval_sha256,'previous_version',r.previous_version,
        'final_version',r.final_version,'historical_revision',r.historical_revision,
        'outcome',r.outcome,'owner_event_id',r.owner_event_id,'execution_authorized',false)) AS event_matches,
    EXISTS(SELECT 1 FROM outbox o WHERE o.event_id=r.event_id) AS outbox_present,
    (CASE WHEN r.owner='RUNTIME' THEN EXISTS(SELECT 1 FROM events oe JOIN outbox oo ON oo.event_id=oe.event_id
        WHERE oe.user_id=r.user_id AND oe.instance_id=r.instance_id AND oe.event_id=r.owner_event_id
          AND oe.event_type=CASE r.outcome WHEN 'CANCELLED' THEN 'operation.cancelled.v1'
                ELSE 'operation.cancel_requested.v1' END
          AND oe.schema_version=1 AND oe.trust_level='TRUSTED_PLATFORM'
          AND oe.payload->>'operation_id'=r.object_id::text)
        ELSE r.owner_event_id IS NULL END) AS owner_event_matches
    FROM memory_owner_remediation_receipts r LEFT JOIN events e
        ON e.user_id=r.user_id AND e.instance_id=r.instance_id AND e.event_id=r.event_id"""


def _parts(cur,row):
    try:
        auth=LocalConfigurationAuthority(row["user_id"],row["instance_id"],row["principal_id"])
        change=OwnerRemediationRequest.model_validate(row["command_json"])
        review_row=_review_prior(cur,auth,change.review_id)
        if review_row is None:
            raise ValueError("missing review")
        review=_review_parts(review_row)
        surface=_decision(auth,change,review)
        if change.owner in EXCLUSION_OWNERS and row["outcome"]!=EXCLUSION_OUTCOMES[surface]:
            raise ValueError("invalid exclusion surface outcome")
        plan={k:row[k] for k in ("previous_version","final_version","historical_revision","next_expiry","outcome","owner_event_id")}
        if (row["request_id"]!=change.request_id or row["review_id"]!=change.review_id
                or row["owner"]!=change.owner or row["object_id"]!=change.object_id
                or row["previous_version"]!=change.expected_version or row["final_version"]!=change.expected_version+1
                or row["historical_revision"]!=review.target.expected_historical_revision
                or not review_row["recorded_at"]<=row["recorded_at"]<review.expires_at
                or (row["next_expiry"] is not None and row["next_expiry"]<=row["recorded_at"])
                or row["approval_sha256"]!=_digest(auth,change,review_row["approval_sha256"],plan)
                or row["event_type"]!=EVENT or row["schema_version"]!=1
                or row["trust_level"]!="TRUSTED_PLATFORM" or row["correlation_id"]!=row["request_id"]
                or not all(row[k] is True for k in ("event_matches","outbox_present","owner_event_matches"))):
            raise ValueError("remediation receipt metadata mismatch")
        if change.owner=="RUNTIME" and row["outcome"] not in ("CANCELLED","CANCEL_REQUESTED"):
            raise ValueError("invalid P0 outcome")
        if change.owner=="COGNITION" and row["outcome"]!="EVIDENCE_REJECTED":
            raise ValueError("invalid evidence rejection outcome")
        if change.owner in ("EMOTION","RELATIONSHIP") and row["outcome"]!="REAPPRAISED":
            raise ValueError("invalid projection outcome")
        return change
    except (ValidationError,ValueError,TypeError,PermissionDenied) as exc:
        raise VersionConflict("owner remediation evidence inconsistent") from exc


def _prior(cur,auth,request_id):
    cur.execute(_RECEIPTS+" WHERE r.user_id=%s AND r.instance_id=%s AND r.request_id=%s",
                (*_scope_args(auth),request_id))
    row=cur.fetchone()
    if row is not None and row["principal_id"]!=auth.principal_id:
        raise PermissionDenied("exact owner remediation receipt unavailable")
    return row


def _receipt(cur,row,*,replayed):
    change=_parts(cur,row)
    return {"type":"memory_owner_remediation_receipt",
        **_public({k:v for k,v in row.items() if k not in ("command_json","event_matches","outbox_present","owner_event_matches")}),
        "change":change.model_dump(mode="json"),"replayed":replayed,"historical_only":True,
        "remediation_committed":True,"operation_stop_confirmed":row["outcome"]=="CANCELLED",
        "current_projection_verified":False,**BOUNDARIES}


def apply_owner_remediation(connection,auth,change,*,confirmed_sha256):
    require_idle(connection)
    change=_validate(auth,change)
    try:
        with connection.transaction(),connection.cursor(row_factory=dict_row) as cur:
            _begin(cur,auth,write=True)
            prior=_prior(cur,auth,change.request_id)
            if prior is not None:
                if _parts(cur,prior)!=change:
                    raise IdempotencyConflict("owner remediation identity reused")
                _confirm(prior["approval_sha256"],confirmed_sha256)
                return _receipt(cur,prior,replayed=True)
            review,row,plan,draft=_assess(cur,auth,change,write=True)
            if not draft["remediation_allowed"]:
                raise VersionConflict("owner remediation blocked: "+",".join(draft["blockers"]))
            digest=draft["approval_sha256"]
            _confirm(digest,confirmed_sha256)
            actual=_owner_plan(cur,auth,change,review,apply=True)
            if _digest(auth,change,row["approval_sha256"],actual)!=digest:
                raise VersionConflict("owner remediation postcondition changed")
            if review.expires_at<=_now(cur):
                raise VersionConflict("owner remediation review expired")
            event=_event(cur,auth,EVENT,change.request_id,
                {"review_id":str(change.review_id),"owner":change.owner,"object_id":str(change.object_id),
                 "approval_sha256":digest,"previous_version":actual["previous_version"],
                 "final_version":actual["final_version"],"historical_revision":actual["historical_revision"],
                 "outcome":actual["outcome"],"owner_event_id":str(actual["owner_event_id"]) if actual["owner_event_id"] else None})
            cur.execute("""INSERT INTO memory_owner_remediation_receipts
                (user_id,instance_id,request_id,principal_id,review_id,owner,object_id,approval_sha256,
                 previous_version,final_version,historical_revision,next_expiry,outcome,owner_event_id,command_json,event_id)
                VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s)""",
                (*_scope_args(auth),change.request_id,auth.principal_id,change.review_id,change.owner,change.object_id,
                 digest,actual["previous_version"],actual["final_version"],actual["historical_revision"],
                 actual["next_expiry"],actual["outcome"],actual["owner_event_id"],change.model_dump_json(),event))
            return _receipt(cur,_prior(cur,auth,change.request_id),replayed=False)
    except UniqueViolation as exc:
        raise IdempotencyConflict("owner remediation already recorded") from exc
    except (LockNotAvailable,DeadlockDetected,QueryCanceled,CheckViolation,RaiseException,StaleHistoricalContext) as exc:
        raise VersionConflict("owner remediation unavailable; reload") from exc


def read_owner_remediation_receipt(connection,auth,request_id):
    require_idle(connection)
    _authority(auth)
    if type(request_id) is not UUID:
        raise ValueError("exact remediation identity required")
    with connection.transaction(),connection.cursor(row_factory=dict_row) as cur:
        _begin(cur,auth,write=False)
        row=_prior(cur,auth,request_id)
        if row is None:
            raise PermissionDenied("exact owner remediation receipt unavailable")
        return _receipt(cur,row,replayed=False)
