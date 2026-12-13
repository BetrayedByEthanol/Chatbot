"""Exact owner disposition review. No execution, consumption, or erasure.

The approval binds one prepared Memory target and one reviewed object, not
an entire event stream or arbitrary owner. A future executor must revalidate
all applicable approvals and atomically fence the actual transitions.
"""
from time import monotonic
from uuid import UUID
from psycopg.rows import dict_row
from psycopg.errors import UniqueViolation,CheckViolation,LockNotAvailable,DeadlockDetected,QueryCanceled
from pydantic import ValidationError
from .admin_configuration import _authority,LocalConfigurationAuthority
from .operation_contracts import require_idle
from .operator_retention import _latest,_public
from .memory_restore_contracts import metadata_digest
from .memory_erasure_preparation import _assessment,MANIFEST_VERSION
from .memory_erasure_preparation_contracts import PrepareMemoryErasure
from .memory_removal import _fk_contract,_activation_guards,_audit_activation_guards
from .memory_identity import historical_write_receipt
from .memory_audit import _candidate_history
from .memory_journal import _journal_history
from .retention_governance_contracts import OwnerDispositionReview,OwnerDispositionPin
from .retention_governance import (_begin,_scope_args,_current_revision,_policy_assessment,
    _event,_confirm,_now,FLAGS)
from .runtime import PermissionDenied,VersionConflict,IdempotencyConflict


def _validated(auth,change):
    _authority(auth)
    if type(change) is not OwnerDispositionReview:
        raise TypeError("expected exact owner disposition review")
    return OwnerDispositionReview.model_validate_json(change.model_dump_json())


def _digest(auth,change,pin):
    return metadata_digest({"domain":"memory.owner.disposition.review.v1",
        "user_id":str(auth.user_id),"instance_id":str(auth.instance_id),
        "principal_id":str(auth.principal_id),"change":change.model_dump(mode="json"),
        "pin":pin.model_dump(mode="json")})


def _object_evidence(cur,auth,change,assessment):
    uid,iid=_scope_args(auth)
    mid,oid=change.target.memory_id,change.object_id
    args=(uid,iid,oid)
    kind=change.kind
    blockers=[]
    if kind=="DIRECT_MEMORY_REMOVE":
        return {"memory_id":str(mid),"manifest_sha256":assessment["manifest_sha256"],
                "owner_counts":assessment["owner_counts"]},blockers
    if kind=="CANDIDATE_ARCHIVE":
        history=_candidate_history(cur,uid,iid,mid,change.candidate_origin,oid)
        cur.execute("""SELECT EXISTS(SELECT 1 FROM memory_candidate_identities
            WHERE origin=%s AND candidate_id=%s AND user_id=%s AND instance_id=%s) AS reserved,
            source_not_withdrawn(%s,%s,%s) AS source_live""",
            (change.candidate_origin,oid,uid,iid,uid,iid,history.decision.source_turn_id))
        row=cur.fetchone()
        if not row["reserved"] or row["source_live"] or history.storage_state!="LIVE_PROJECTION":
            blockers.append("CANDIDATE_ARCHIVE_PREREQUISITES_CHANGED")
        return {"history":history.model_dump(mode="json"),**row},blockers
    if kind=="RECEIPT_RETIRE":
        history=historical_write_receipt(cur,uid,iid,mid,oid)
        cur.execute("""SELECT command_type,request_fingerprint IS NOT NULL AS fingerprint_present,
                   idempotency_key IS NOT NULL AS key_present,
                   result_version IS NOT NULL AS result_version_present,
                   result_label IS NOT NULL AS result_label_present
                   FROM command_receipts WHERE user_id=%s AND instance_id=%s AND receipt_id=%s""",args)
        row=cur.fetchone()
        if row is None:
            raise PermissionDenied("exact receipt unavailable")
        if (history.replay_state!="LIVE" or not row["fingerprint_present"]
                or row["result_version_present"] or row["result_label_present"]):
            blockers.append("RECEIPT_RETIREMENT_PREREQUISITES_CHANGED")
        return {"history":history.model_dump(mode="json"),**row},blockers
    if kind in ("EVENT_RETIRE","EVENT_CLEAR_PAYLOAD"):
        history=_journal_history(cur,uid,iid,mid,oid)
        if history.replay_state!="LIVE" or history.deliveries.claimed or history.deliveries.truncated:
            blockers.append("JOURNAL_EVENT_NOT_QUIESCED")
        if kind=="EVENT_CLEAR_PAYLOAD" and (history.payload_state!="PRESENT" or not history.payload_shape_matches):
            blockers.append("JOURNAL_PAYLOAD_SCHEMA_NOT_REVIEWED")
        return history.model_dump(mode="json"),blockers
    # Fixed exact delivery/outbox identities and parent event lineage.
    if kind=="DELIVERY_RETIRE":
        cur.execute("""SELECT d.delivery_id,d.event_id,d.consumer_id,d.status,d.attempt_count,
            d.max_attempts,d.claim_generation,d.processed_at,d.eligible_at,d.created_at,d.updated_at,
            d.lease_until,d.worker_id IS NOT NULL AS worker_present,
            d.last_error IS NOT NULL AS diagnostic_present
            FROM event_deliveries d JOIN events e ON e.event_id=d.event_id
            WHERE e.user_id=%s AND e.instance_id=%s AND d.delivery_id=%s""",args)
    elif kind=="OUTBOX_RETIRE":
        cur.execute("""SELECT o.outbox_id,o.event_id,o.created_at,o.dispatched_at,o.retired_at,
            o.retirement_disposition_ref FROM outbox o JOIN events e ON e.event_id=o.event_id
            WHERE e.user_id=%s AND e.instance_id=%s AND o.outbox_id=%s""",args)
    else:
        raise ValueError("unsupported owner disposition")
    row=cur.fetchone()
    if row is None:
        raise PermissionDenied("exact journal owner object unavailable")
    history=_journal_history(cur,uid,iid,mid,row["event_id"])
    if history.replay_state!="LIVE" or history.deliveries.claimed or history.deliveries.truncated:
        blockers.append("JOURNAL_EVENT_NOT_QUIESCED")
    if kind=="DELIVERY_RETIRE":
        if (row["status"] not in ("PENDING","RETRY_PENDING","DEFERRED","FAILED")
                or row["processed_at"] is not None or row["lease_until"] is not None
                or row["worker_present"]):
            blockers.append("DELIVERY_NOT_ELIGIBLE_FOR_TERMINAL_REVIEW")
    elif row["dispatched_at"] is not None or row["retired_at"] is not None:
        blockers.append("OUTBOX_NOT_ELIGIBLE_FOR_TERMINAL_REVIEW")
    # consumer_id is only included inside the digest, never returned as text.
    return {"object":_public(row),"event":history.model_dump(mode="json")},blockers


def _assess_target(cur,auth,request,*,write,exclusive_history=False):
    uid,iid=_scope_args(auth)
    args=(uid,iid,request.memory_id,request.erasure_request_id,request.requested_version,
          request.preparation_request_id)
    cur.execute("""SELECT p.*,e.status AS erasure_status,e.recorded_at AS request_recorded_at
        FROM memory_erasure_preparations p JOIN memory_erasure_requests e
          ON e.user_id=p.user_id AND e.instance_id=p.instance_id AND e.memory_id=p.memory_id
          AND e.request_id=p.erasure_request_id AND e.requested_version=p.requested_version
        WHERE p.user_id=%s AND p.instance_id=%s AND p.memory_id=%s
          AND p.erasure_request_id=%s AND p.requested_version=%s AND p.request_id=%s"""
        +(" FOR UPDATE OF e" if write else ""),args)
    prep=cur.fetchone()
    if prep is None or prep["erasure_status"]!="PENDING_RETENTION_REVIEW":
        raise PermissionDenied("exact prepared Memory request unavailable")
    # Lock order: governance scope, request, historical fence. Existing
    # owner writers already serialize against the historical watermark.
    cur.execute("""SELECT revision FROM historical_recall_revisions
        WHERE user_id=%s AND instance_id=%s"""+(
            " FOR UPDATE" if write and exclusive_history else " FOR SHARE" if write else ""),args[:2])
    row=cur.fetchone()
    if row is None:
        raise VersionConflict("historical revision unavailable")
    revision=row["revision"]
    cur.execute("""SELECT version,record_status,source_turn_id,content_state FROM memory_records
                   WHERE user_id=%s AND instance_id=%s AND memory_id=%s""",args[:3])
    target=cur.fetchone()
    if target is None:
        raise PermissionDenied("Memory target unavailable")
    review=_latest(cur,auth,request.memory_id)
    prepared=PrepareMemoryErasure(request_id=prep["request_id"],memory_id=request.memory_id,
        erasure_request_id=request.erasure_request_id,requested_version=request.requested_version,
        expected_review_revision=prep["review_revision"],
        expected_historical_revision=request.expected_historical_revision,
        policy_ref=prep["policy_ref"],inventory_ref=prep["inventory_ref"],authorization_ref=prep["authorization_ref"],
        action="PREPARE_MEMORY_ERASURE",identity_disposition="RESERVE_EXISTING_IDENTITY")
    assessment=_assessment(cur,auth,prepared,target,revision,review)
    blockers=[b for b in assessment["blockers"] if b!="IDENTITY_ALREADY_PREPARED"]
    if (request.expected_review_revision!=review["review_revision"] or revision<prep["fence_revision"]):
        blockers.append("PREPARED_REVIEW_OR_FENCE_CHANGED")
    if (prep["manifest_version"]!=MANIFEST_VERSION or prep["manifest_sha256"]!=assessment["manifest_sha256"]
            or prep["owner_counts"]!=assessment["owner_counts"] or prep["source_count"]!=assessment["source_count"]
            or not assessment["identity_already_prepared"] or assessment["truncated_surfaces"]):
        blockers.append("PREPARED_OWNER_MANIFEST_CHANGED")
    cur.execute("""SELECT EXISTS(SELECT 1 FROM memory_revisions
         WHERE user_id=%s AND instance_id=%s AND memory_id=%s AND content_state<>'PRESENT') AS changed""",args[:3])
    if cur.fetchone()["changed"]:
        blockers.append("REVISION_CONTENT_STATE_CHANGED")
    if not _fk_contract(cur)["matches"]:
        blockers.append("INCOMING_FOREIGN_KEY_CONTRACT_CHANGED")
    if not (_activation_guards(cur) and _audit_activation_guards(cur)):
        blockers.append("EXPECTED_ACTIVATION_GUARDS_NOT_VERIFIED")
    return prep,assessment,blockers


def _object_pin(change,assessment,epoch,policy_revision,evidence):
    return OwnerDispositionPin(governance_revision=epoch,policy_revision=policy_revision,
        manifest_sha256=assessment["manifest_sha256"],
        object_sha256=metadata_digest({"domain":"memory.owner.object.v1","kind":change.kind,"evidence":evidence}))


def _assess(cur,auth,change,*,write):
    deadline=monotonic()+5
    request=change.target
    prep,assessment,blockers=_assess_target(cur,auth,request,write=write)
    cur.execute("""SELECT 1 FROM memory_disposition_bundle_consumptions
        WHERE user_id=%s AND instance_id=%s AND (memory_id=%s OR request_id=%s) LIMIT 1""",
        (*_scope_args(auth),request.memory_id,change.request_id))
    if cur.fetchone() is not None:
        blockers.append("BUNDLE_CONSUMPTION_IDENTITY_RESERVED")
    epoch,policy_revision,policy_blockers=_policy_assessment(cur,auth,request.memory_id,
        policy_ref=prep["policy_ref"],request_recorded_at=prep["request_recorded_at"],expires_at=change.expires_at)
    blockers.extend(policy_blockers)
    if epoch!=change.expected_governance_revision:
        blockers.append("GOVERNANCE_REVISION_CHANGED")
    if monotonic()>deadline:
        raise VersionConflict("owner disposition review time bound reached")
    evidence,object_blockers=_object_evidence(cur,auth,change,assessment)
    blockers.extend(object_blockers)
    if monotonic()>deadline:
        raise VersionConflict("owner disposition review time bound reached")
    pin=None
    if not blockers:
        pin=_object_pin(change,assessment,epoch,policy_revision,evidence)
    return pin,sorted(set(blockers)),epoch


def _prior(cur,auth,request_id):
    cur.execute("""SELECT * FROM memory_owner_disposition_authorizations
                   WHERE user_id=%s AND instance_id=%s AND request_id=%s""",
                (*_scope_args(auth),request_id))
    row=cur.fetchone()
    if row is not None and row["principal_id"]!=auth.principal_id:
        raise PermissionDenied("owner disposition receipt unavailable")
    return row


def _receipt_parts(row):
    try:
        change=OwnerDispositionReview.model_validate(row["command_json"])
        pin=OwnerDispositionPin(governance_revision=row["governance_revision"],
            policy_revision=row["policy_revision"],manifest_sha256=row["manifest_sha256"],
            object_sha256=row["object_sha256"])
        auth=LocalConfigurationAuthority(row["user_id"],row["instance_id"],row["principal_id"])
        if (row["request_id"]!=change.request_id or row["memory_id"]!=change.target.memory_id
                or row["kind"]!=change.kind or row["object_id"]!=change.object_id
                or row["expires_at"]!=change.expires_at
                or pin.governance_revision!=change.expected_governance_revision
                or row["approval_sha256"]!=_digest(auth,change,pin)):
            raise ValueError("owner disposition metadata mismatch")
        return change,pin
    except (ValidationError,ValueError,TypeError) as exc:
        raise VersionConflict("owner disposition evidence inconsistent") from exc


def _receipt(cur,row,epoch,*,replayed):
    change,pin=_receipt_parts(row)
    cur.execute("""SELECT request_id FROM memory_disposition_bundle_consumptions
        WHERE user_id=%s AND instance_id=%s AND memory_id=%s AND %s=ANY(review_ids)""",
        (row["user_id"],row["instance_id"],row["memory_id"],row["request_id"]))
    consumption=cur.fetchone()
    return {"type":"memory_owner_disposition_receipt",
        **_public({k:v for k,v in row.items() if k!="command_json"}),
        "change":change.model_dump(mode="json"),"pin":pin.model_dump(mode="json"),
        "current_governance_revision":epoch,"historical_only":True,"replayed":replayed,
        "review_recorded":True,"consumed":consumption is not None,
        "consumption_bundle_id":str(consumption["request_id"]) if consumption else None,**FLAGS}


def preview_owner_disposition(connection,auth,change):
    require_idle(connection)
    change=_validated(auth,change)
    try:
        with connection.transaction(),connection.cursor(row_factory=dict_row) as cur:
            _begin(cur,auth,write=False)
            pin,blockers,epoch=_assess(cur,auth,change,write=False)
            return {"type":"memory_owner_disposition_preview","user_id":str(auth.user_id),
                "instance_id":str(auth.instance_id),"principal_id":str(auth.principal_id),
                "change":change.model_dump(mode="json"),"current_governance_revision":epoch,
                "pin":pin.model_dump(mode="json") if pin else None,
                "approval_sha256":_digest(auth,change,pin) if pin else None,
                "review_recordable":pin is not None,"blockers":blockers,**FLAGS}
    except (LockNotAvailable,DeadlockDetected,QueryCanceled) as exc:
        raise VersionConflict("owner disposition review unavailable; reload") from exc


def apply_owner_disposition(connection,auth,change,*,confirmed_sha256):
    require_idle(connection)
    change=_validated(auth,change)
    try:
        with connection.transaction(),connection.cursor(row_factory=dict_row) as cur:
            _begin(cur,auth,write=True)
            prior=_prior(cur,auth,change.request_id)
            if prior is not None:
                saved,_=_receipt_parts(prior)
                if saved!=change:
                    raise IdempotencyConflict("owner review request identity reused")
                _confirm(prior["approval_sha256"],confirmed_sha256)
                # A replay returns historical evidence even after hold,
                # expiry or revocation; it is never new authorization.
                return _receipt(cur,prior,_current_revision(cur,auth),replayed=True)
            cur.execute("""SELECT 1 FROM memory_retention_governance_revisions
                           WHERE user_id=%s AND instance_id=%s AND request_id=%s""",
                        (*_scope_args(auth),change.request_id))
            if cur.fetchone() is not None:
                raise IdempotencyConflict("owner review request identity reused")
            pin,blockers,epoch=_assess(cur,auth,change,write=True)
            if pin is None:
                raise VersionConflict("owner disposition blocked: "+",".join(blockers))
            digest=_digest(auth,change,pin)
            _confirm(digest,confirmed_sha256)
            event=_event(cur,auth,"memory.owner.disposition.reviewed.v1",change.request_id,
                         {"kind":change.kind,"governance_revision":epoch,"approval_sha256":digest})
            # Clock must still permit recording after blocking locks.
            if _now(cur)>=change.expires_at:
                raise VersionConflict("owner disposition review expired")
            cur.execute("""INSERT INTO memory_owner_disposition_authorizations
                (user_id,instance_id,request_id,principal_id,memory_id,governance_revision,
                 policy_revision,kind,object_id,command_json,manifest_sha256,object_sha256,
                 approval_sha256,expires_at,event_id)
                VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s,%s,%s,%s,%s) RETURNING *""",
                (*_scope_args(auth),change.request_id,auth.principal_id,change.target.memory_id,
                 epoch,pin.policy_revision,change.kind,change.object_id,change.model_dump_json(),
                 pin.manifest_sha256,pin.object_sha256,digest,change.expires_at,event))
            return _receipt(cur,cur.fetchone(),epoch,replayed=False)
    except UniqueViolation as exc:
        raise IdempotencyConflict("owner disposition request already committed") from exc
    except (CheckViolation,LockNotAvailable,DeadlockDetected,QueryCanceled) as exc:
        raise VersionConflict("owner disposition review unavailable; reload") from exc


def read_owner_disposition(connection,auth,request_id,*,check_current=False):
    require_idle(connection)
    _authority(auth)
    if type(request_id) is not UUID:
        raise ValueError("exact owner disposition request identity required")
    try:
        with connection.transaction(),connection.cursor(row_factory=dict_row) as cur:
            _begin(cur,auth,write=False)
            row=_prior(cur,auth,request_id)
            if row is None:
                raise PermissionDenied("owner disposition receipt unavailable")
            result=_receipt(cur,row,_current_revision(cur,auth),replayed=False)
            if check_current:
                change,saved_pin=_receipt_parts(row)
                if result["consumed"]:
                    blockers=["OWNER_REVIEW_ALREADY_CONSUMED"]
                    matches=False
                elif result["current_governance_revision"]!=saved_pin.governance_revision:
                    blockers=["GOVERNANCE_REVISION_CHANGED"]
                    matches=False
                elif _now(cur)>=change.expires_at:
                    blockers=["OWNER_REVIEW_EXPIRED"]
                    matches=False
                else:
                    try:
                        pin,blockers,_=_assess(cur,auth,change,write=False)
                        matches=pin is not None and pin==saved_pin
                        if pin is not None and not matches:
                            blockers=["OWNER_OBJECT_OR_MANIFEST_CHANGED"]
                    except (PermissionDenied,VersionConflict):
                        blockers=["OWNER_TARGET_OR_EVIDENCE_UNAVAILABLE"]
                        matches=False
                result.update(review_matches_current=matches,blockers=blockers,
                              semantics="snapshot comparison only; no authorization consumption")
            return result
    except (LockNotAvailable,DeadlockDetected,QueryCanceled) as exc:
        raise VersionConflict("owner disposition receipt unavailable; reload") from exc
