"""Exact direct disposition coverage, no production consumption or execution.

Only the preview and historical read are public owner entrypoints.
The private staging primitive is reserved for a future atomic executor and
rollback-only tests; migration 0149 prevents every production insert.
"""
from time import monotonic
from uuid import UUID
from psycopg.pq import TransactionStatus
from psycopg.rows import dict_row
from psycopg.errors import LockNotAvailable,DeadlockDetected,QueryCanceled
from pydantic import ValidationError

from .admin_configuration import _authority,LocalConfigurationAuthority
from .operation_contracts import require_idle
from .operator_retention import _public
from .memory_restore_contracts import metadata_digest
from .retention_governance import (_begin,_scope_args,_current_revision,_policy_assessment,
    _now,_confirm,_event,FLAGS)
from .memory_owner_disposition import _assess_target,_object_evidence,_object_pin,_receipt_parts
from .memory_disposition_bundle_contracts import (DispositionBundleRequest,DispositionBundlePin,
    DispositionObject,BUNDLE_LIMIT)
from .runtime import PermissionDenied,VersionConflict


def _validated(auth,request):
    _authority(auth)
    if type(request) is not DispositionBundleRequest:
        raise TypeError("expected exact disposition bundle request")
    return DispositionBundleRequest.model_validate_json(request.model_dump_json())


def _digest(auth,request,pin):
    return metadata_digest({"domain":"memory.owner.bundle.v1",
        "user_id":str(auth.user_id),"instance_id":str(auth.instance_id),
        "principal_id":str(auth.principal_id),"request":request.model_dump(mode="json"),
        "pin":pin.model_dump(mode="json")})


def _key(row):
    return row["kind"],str(row["object_id"]),row.get("candidate_origin") or ""


def _object(change):
    return DispositionObject(kind=change.kind,object_id=change.object_id,
                             candidate_origin=change.candidate_origin)


def _deadline():
    end=monotonic()+5
    def check():
        if monotonic()>end:
            raise VersionConflict("disposition bundle time bound reached")
    return check


def _bounded_rows(cur,sql,args,check):
    check()
    cur.execute(sql+" LIMIT %s",(*args,BUNDLE_LIMIT+1))
    rows=cur.fetchall()
    if len(rows)>BUNDLE_LIMIT:
        raise VersionConflict("disposition bundle inventory bound reached")
    check()
    return rows


def _inventory(cur,auth,target,check,*,lock=False):
    uid,iid=_scope_args(auth)
    mid=target.memory_id
    args=(uid,iid,mid)
    event_ids=[r["event_id"] for r in _bounded_rows(cur,"""SELECT event_id
        FROM memory_disposition_bundle_events(%s,%s,%s) ORDER BY event_id""",args,check)]
    if not event_ids or any(e is None for e in event_ids):
        raise VersionConflict("direct journal event lineage unavailable")
    if lock:
        # Parent row locks conflict with the SHARE fence used by all delivery
        # and outbox writers. Existing child writers may already hold a row;
        # NOWAIT fails the whole attempt instead of waiting in reversed order.
        cur.execute("""SELECT event_id FROM events WHERE user_id=%s AND instance_id=%s
            AND event_id=ANY(%s::uuid[]) ORDER BY event_id FOR UPDATE NOWAIT""",
            (uid,iid,event_ids))
        if [r["event_id"] for r in cur.fetchall()]!=event_ids:
            raise VersionConflict("direct journal event changed")
        for table,key in (("event_deliveries","delivery_id"),("outbox","outbox_id")):
            check()
            cur.execute(f"""SELECT {key} FROM {table} WHERE event_id=ANY(%s::uuid[])
                ORDER BY {key} LIMIT %s FOR UPDATE NOWAIT""",(event_ids,BUNDLE_LIMIT+1))
            if len(cur.fetchall())>BUNDLE_LIMIT:
                raise VersionConflict("disposition bundle lock bound reached")
        # A prepared retracted Memory cannot acquire another owner write
        # receipt via its normal admission/amendment paths. Lock the exact
        # parent and all existing typed receipts, never a global table.
        cur.execute("""SELECT memory_id FROM memory_records WHERE user_id=%s AND instance_id=%s
            AND memory_id=%s FOR UPDATE NOWAIT""",args)
        if cur.fetchone() is None:
            raise VersionConflict("prepared Memory identity unavailable")
        cur.execute("""SELECT receipt_id FROM command_receipts WHERE user_id=%s AND instance_id=%s
            AND result_json->>'memory_id'=%s::text AND command_type IN
                ('memory.admit.v1','memory.amend.v1','memory.admin.amend.v1')
            ORDER BY receipt_id LIMIT %s FOR UPDATE NOWAIT""",(*args,BUNDLE_LIMIT+1))
        if len(cur.fetchall())>BUNDLE_LIMIT:
            raise VersionConflict("disposition bundle receipt lock bound reached")

    required=_bounded_rows(cur,"""SELECT kind,object_id,candidate_origin
        FROM memory_disposition_bundle_required(%s,%s,%s)
        ORDER BY kind,object_id,candidate_origin""",args,check)
    objects=[DispositionObject(kind=r["kind"],object_id=r["object_id"],
                              candidate_origin=r["candidate_origin"] or None) for r in required]
    keys={o.key() for o in objects}
    if len(keys)!=len(objects):
        raise VersionConflict("duplicate direct disposition identity")

    events=_bounded_rows(cur,"""SELECT event_id,event_type,schema_version,stream_id,stream_sequence,
        memory_replay_state,memory_payload_state,payload_ref IS NOT NULL AS external_payload_ref_present,
        memory_direct_journal_event(user_id,instance_id,%s,event_id) AS lineage_valid,
        memory_journal_payload_shape_matches(user_id,instance_id,%s,event_id) AS shape_matches
        FROM events WHERE user_id=%s AND instance_id=%s AND event_id=ANY(%s::uuid[]) ORDER BY event_id""",
        (mid,mid,uid,iid,event_ids),check)
    deliveries=_bounded_rows(cur,"""SELECT delivery_id,event_id,consumer_id,status,attempt_count,
        max_attempts,claim_generation,processed_at,eligible_at,created_at,updated_at,lease_until,
        worker_id IS NOT NULL AS worker_present,last_error IS NOT NULL AS diagnostic_present
        FROM event_deliveries WHERE event_id=ANY(%s::uuid[]) ORDER BY delivery_id""",(event_ids,),check)
    outboxes=_bounded_rows(cur,"""SELECT outbox_id,event_id,created_at,dispatched_at,
        retired_at,retirement_disposition_ref FROM outbox
        WHERE event_id=ANY(%s::uuid[]) ORDER BY outbox_id""",(event_ids,),check)
    blockers=[]
    if [r["event_id"] for r in events]!=event_ids or any(
        not e["lineage_valid"] or not e["shape_matches"] or e["memory_replay_state"]!="LIVE"
        or e["memory_payload_state"]!="PRESENT" for e in events):
        blockers.append("DIRECT_JOURNAL_LINEAGE_OR_PAYLOAD_UNREVIEWED")
    if {r["event_id"] for r in outboxes}!=set(event_ids) or len(outboxes)!=len(event_ids):
        blockers.append("DIRECT_OUTBOX_INVENTORY_INCOMPLETE")
    if any(o["retired_at"] is not None or o["retirement_disposition_ref"] is not None for o in outboxes):
        blockers.append("DIRECT_OUTBOX_STATE_CHANGED")
    if any(d["status"] not in ("PENDING","RETRY_PENDING","DEFERRED","FAILED","PROCESSED")
           or (d["status"]=="PROCESSED")!=(d["processed_at"] is not None)
           or d["worker_present"] or d["lease_until"] is not None for d in deliveries):
        blockers.append("DIRECT_DELIVERY_NOT_QUIESCED")
    # Include exact identities/status/consumer bindings of preserved rows
    # too. No raw consumer labels, source labels, fingerprints, payload or
    # diagnostic values escape this projection or enter the returned result.
    inventory=metadata_digest({"domain":"memory.owner.bundle.inventory.v1",
        "required":[o.model_dump(mode="json") for o in objects],
        "events":[_public(e) for e in events],
        "deliveries":[_public(d) for d in deliveries],"outboxes":[_public(o) for o in outboxes]})
    counts={"events":len(events),"deliveries":len(deliveries),"outbox":len(outboxes),
        "processed_deliveries":sum(d["status"]=="PROCESSED" for d in deliveries),
        "dispatched_outbox":sum(o["dispatched_at"] is not None for o in outboxes),
        "external_payload_refs":sum(e["external_payload_ref_present"] for e in events)}
    return objects,inventory,counts,blockers


def _reviews(cur,auth,request):
    cur.execute("""SELECT a.*,e.event_type,e.trust_level,e.correlation_id,
           (e.payload=jsonb_build_object('kind',a.kind,'governance_revision',a.governance_revision,
            'approval_sha256',a.approval_sha256,'execution_authorized',false)) AS event_matches
        FROM memory_owner_disposition_authorizations a LEFT JOIN events e
          ON e.user_id=a.user_id AND e.instance_id=a.instance_id AND e.event_id=a.event_id
        WHERE a.user_id=%s AND a.instance_id=%s AND a.principal_id=%s
          AND a.memory_id=%s AND a.request_id=ANY(%s::uuid[]) ORDER BY a.request_id""",
        (*_scope_args(auth),auth.principal_id,request.target.memory_id,list(request.review_ids)))
    rows=cur.fetchall()
    if [r["request_id"] for r in rows]!=list(request.review_ids):
        raise PermissionDenied("exact scoped owner review unavailable")
    result=[]
    for row in rows:
        change,pin=_receipt_parts(row)
        if (row["event_type"]!="memory.owner.disposition.reviewed.v1" or row["trust_level"]!="TRUSTED_PLATFORM"
                or row["correlation_id"]!=row["request_id"] or row["event_matches"] is not True):
            raise VersionConflict("owner review event evidence inconsistent")
        result.append((row,change,pin))
    return result


def _review_evidence(row,change,pin):
    return {"review_id":str(row["request_id"]),"approval_sha256":row["approval_sha256"],
            "pin":pin.model_dump(mode="json"),"object":_object(change).model_dump(mode="json")}


def _reviews_digest(evidence):
    return metadata_digest({"domain":"memory.owner.bundle.reviews.v1","reviews":evidence})


def _assess_bundle(cur,auth,request,*,write=False,staged=False):
    check=_deadline()
    if staged:
        # Only the exact bundle already staged in this write transaction
        # can enter the reserved effect path. Never a public override.
        if not write:
            raise ValueError("staged assessment requires write transaction")
        cur.execute("""SELECT 1 FROM memory_disposition_bundle_consumptions
            WHERE user_id=%s AND instance_id=%s AND principal_id=%s AND request_id=%s
              AND memory_id=%s AND staging_transaction_id=pg_current_xact_id()::text
              AND command_json=%s::jsonb""",
            (*_scope_args(auth),auth.principal_id,request.request_id,request.target.memory_id,
             request.model_dump_json()))
        if cur.fetchone() is None:
            raise PermissionDenied("exact bundle not staged in this transaction")
    prep,assessment,blockers=_assess_target(cur,auth,request.target,write=write,exclusive_history=write)
    if staged:
        # The reserved test path may relax the row activation CHECKs only
        # after staging. The original preview/stage path still requires them.
        blockers=[b for b in blockers if b!="EXPECTED_ACTIVATION_GUARDS_NOT_VERIFIED"]
    check()
    required,inventory,counts,inventory_blockers=_inventory(cur,auth,request.target,check,lock=write)
    blockers.extend(inventory_blockers)
    epoch=_current_revision(cur,auth)
    if epoch!=request.expected_governance_revision:
        blockers.append("GOVERNANCE_REVISION_CHANGED")
    cur.execute("""SELECT request_id FROM memory_disposition_bundle_consumptions
        WHERE user_id=%s AND instance_id=%s
          AND (memory_id=%s OR request_id=%s OR review_ids && %s::uuid[])
          AND (%s::uuid IS NULL OR request_id<>%s::uuid) LIMIT 1""",
        (*_scope_args(auth),request.target.memory_id,request.request_id,list(request.review_ids),
         request.request_id if staged else None,request.request_id if staged else None))
    if cur.fetchone() is not None:
        blockers.append("BUNDLE_OR_OWNER_REVIEW_ALREADY_CONSUMED")
    cur.execute("""SELECT 1 FROM memory_retention_governance_revisions
        WHERE user_id=%s AND instance_id=%s AND request_id=%s
        UNION ALL SELECT 1 FROM memory_owner_disposition_authorizations
        WHERE user_id=%s AND instance_id=%s AND request_id=%s LIMIT 1""",
        (*_scope_args(auth),request.request_id,*_scope_args(auth),request.request_id))
    if cur.fetchone() is not None:
        blockers.append("BUNDLE_REQUEST_IDENTITY_RESERVED")
    reviewed=_reviews(cur,auth,request)
    required_keys={o.key() for o in required}
    actual={}
    duplicates=[]
    for row,change,pin in reviewed:
        obj=_object(change)
        if obj.key() in actual:
            duplicates.append(obj)
        actual[obj.key()]=obj
        if change.target!=request.target or pin.governance_revision!=request.expected_governance_revision:
            blockers.append("OWNER_REVIEW_TARGET_OR_EPOCH_CHANGED")
    missing=[o for o in required if o.key() not in actual]
    extra=[o for k,o in actual.items() if k not in required_keys]
    if missing:
        blockers.append("BUNDLE_REQUIRED_REVIEWS_MISSING")
    if extra:
        blockers.append("BUNDLE_UNEXPECTED_REVIEWS")
    if duplicates:
        blockers.append("BUNDLE_DUPLICATE_OBJECT_REVIEWS")
    policy_revision=None
    evidence=[]
    if reviewed:
        epoch,policy_revision,policy_blockers=_policy_assessment(cur,auth,request.target.memory_id,
            policy_ref=prep["policy_ref"],request_recorded_at=prep["request_recorded_at"],
            expires_at=max(change.expires_at for _,change,_ in reviewed))
        blockers.extend(policy_blockers)
        now=_now(cur)
        if any(change.expires_at<=now for _,change,_ in reviewed):
            blockers.append("OWNER_REVIEW_EXPIRED")
    # Revalidate the exact pins only for structurally complete bundles.
    # No partial-success digest; one stale member denies the entire bundle.
    if not blockers:
        for row,change,pin in reviewed:
            check()
            if pin.policy_revision!=policy_revision:
                blockers.append("OWNER_REVIEW_POLICY_CHANGED")
                continue
            obj_evidence,obj_blockers=_object_evidence(cur,auth,change,assessment)
            blockers.extend(obj_blockers)
            if _object_pin(change,assessment,epoch,policy_revision,obj_evidence)!=pin:
                blockers.append("OWNER_REVIEW_OBJECT_OR_MANIFEST_CHANGED")
            evidence.append(_review_evidence(row,change,pin))
    check()
    pin=None
    if not blockers:
        now=_now(cur)
        if any(change.expires_at<=now for _,change,_ in reviewed):
            blockers.append("OWNER_REVIEW_EXPIRED")
        else:
            pin=DispositionBundlePin(governance_revision=epoch,policy_revision=policy_revision,
                manifest_sha256=assessment["manifest_sha256"],inventory_sha256=inventory,
                reviews_sha256=_reviews_digest(evidence),
                required_count=len(required))
    return {"type":"memory_disposition_bundle_preview","user_id":str(auth.user_id),
        "instance_id":str(auth.instance_id),"principal_id":str(auth.principal_id),
        "request":request.model_dump(mode="json"),"current_governance_revision":epoch,
        "required":[o.model_dump(mode="json") for o in required],
        "missing":[o.model_dump(mode="json") for o in missing],
        "unexpected":[o.model_dump(mode="json") for o in extra],
        "duplicate_objects":[o.model_dump(mode="json") for o in duplicates],
        "inventory_counts":counts,"pin":pin.model_dump(mode="json") if pin else None,
        "approval_sha256":_digest(auth,request,pin) if pin else None,
        "direct_bundle_matches":pin is not None,"blockers":sorted(set(blockers)),
        "remaining_activation_blockers":["DESTRUCTIVE_ACTIVATION_DISABLED",
            "CROSS_OWNER_AND_EXTERNAL_COPY_RECONCILIATION_REQUIRED",
            "FRESH_EXECUTION_AUTHORIZATION_AND_ATOMIC_EFFECT_REQUIRED",
            "POST_ACTIVATION_STARTUP_RELEASE_NOT_AUTHORIZED"],
        "consumed":False,"inventory_complete":False,**FLAGS}


def preview_disposition_bundle(connection,auth,request):
    require_idle(connection)
    request=_validated(auth,request)
    try:
        with connection.transaction(),connection.cursor(row_factory=dict_row) as cur:
            _begin(cur,auth,write=False)
            return _assess_bundle(cur,auth,request)
    except (LockNotAvailable,DeadlockDetected,QueryCanceled) as exc:
        raise VersionConflict("disposition bundle unavailable; reload") from exc


def _stage_bundle_consumption(cur,auth,request,*,confirmed_sha256):
    """Reserved transaction participant, NOT a standalone commit or grant.

    Caller must own a READ COMMITTED transaction and roll it back on any
    failure. Production CHECK(false) rejects every insert. A future executor
    must replace that barrier only alongside atomic effect/postcondition
    enforcement and consume the returned identity in the very same tx.
    """
    request=_validated(auth,request)
    if cur.connection.info.transaction_status!=TransactionStatus.INTRANS:
        raise ValueError("explicit existing owner transaction required")
    # The savepoint rolls back even Python failures after an event/receipt
    # write, if an outer caller catches them. It does not commit the bundle.
    with cur.connection.transaction():
        return _stage_locked(cur,auth,request,confirmed_sha256=confirmed_sha256)


def _stage_locked(cur,auth,request,*,confirmed_sha256):
    cur.execute("""SELECT current_setting('transaction_isolation') AS isolation,
                          current_setting('transaction_read_only') AS read_only""")
    mode=cur.fetchone()
    if mode!={"isolation":"read committed","read_only":"off"}:
        raise VersionConflict("bundle consumption requires read committed write transaction")
    cur.execute("SET LOCAL lock_timeout='2s'")
    cur.execute("SET LOCAL statement_timeout='5s'")
    cur.execute("SET LOCAL TIME ZONE 'UTC'")
    cur.execute("""SELECT 1 FROM memory_retention_governance_scopes
        WHERE user_id=%s AND instance_id=%s FOR UPDATE""",_scope_args(auth))
    if cur.fetchone() is None:
        raise PermissionDenied("bundle governance scope unavailable")
    result=_assess_bundle(cur,auth,request,write=True)
    if not result["direct_bundle_matches"]:
        raise VersionConflict("bundle consumption blocked: "+",".join(result["blockers"]))
    digest=result["approval_sha256"]
    _confirm(digest,confirmed_sha256)
    pin=DispositionBundlePin.model_validate(result["pin"])
    event=_event(cur,auth,"memory.owner.bundle.consumption.staged.v1",request.request_id,
        {"governance_revision":pin.governance_revision,"approval_sha256":digest,"review_count":pin.required_count})
    cur.execute("""INSERT INTO memory_disposition_bundle_consumptions
        (user_id,instance_id,request_id,principal_id,memory_id,governance_revision,policy_revision,
         review_ids,command_json,manifest_sha256,inventory_sha256,reviews_sha256,approval_sha256,event_id)
        VALUES(%s,%s,%s,%s,%s,%s,%s,%s::uuid[],%s::jsonb,%s,%s,%s,%s,%s) RETURNING *""",
        (*_scope_args(auth),request.request_id,auth.principal_id,request.target.memory_id,
         pin.governance_revision,pin.policy_revision,list(request.review_ids),request.model_dump_json(),
         pin.manifest_sha256,pin.inventory_sha256,pin.reviews_sha256,digest,event))
    receipt=_historical_receipt(cur.fetchone())
    return {**receipt,"type":"memory_disposition_bundle_consumption_staged",
            "transaction_commit_authorized":False}


def _receipt_parts_bundle(row):
    try:
        request=DispositionBundleRequest.model_validate(row["command_json"])
        pin=DispositionBundlePin(governance_revision=row["governance_revision"],
            policy_revision=row["policy_revision"],manifest_sha256=row["manifest_sha256"],
            inventory_sha256=row["inventory_sha256"],reviews_sha256=row["reviews_sha256"],
            required_count=len(row["review_ids"]))
        auth=LocalConfigurationAuthority(row["user_id"],row["instance_id"],row["principal_id"])
        if (request.request_id!=row["request_id"] or request.target.memory_id!=row["memory_id"]
                or request.expected_governance_revision!=pin.governance_revision
                or list(request.review_ids)!=row["review_ids"]
                or _digest(auth,request,pin)!=row["approval_sha256"]):
            raise ValueError("bundle receipt mismatch")
        return request,pin
    except (ValidationError,ValueError,TypeError) as exc:
        raise VersionConflict("bundle consumption evidence inconsistent") from exc


def _historical_receipt(row):
    request,pin=_receipt_parts_bundle(row)
    return {"type":"memory_disposition_bundle_consumption_history",
        **_public({k:v for k,v in row.items() if k not in ("command_json","review_ids")}),
        "request":request.model_dump(mode="json"),"pin":pin.model_dump(mode="json"),
        "historical_only":True,"consumed":True,"logical_owner_removal_committed":False,**FLAGS}


def read_bundle_consumption(connection,auth,request_id):
    require_idle(connection)
    _authority(auth)
    if type(request_id) is not UUID:
        raise ValueError("exact bundle request identity required")
    with connection.transaction(),connection.cursor(row_factory=dict_row) as cur:
        _begin(cur,auth,write=False)
        cur.execute("""SELECT * FROM memory_disposition_bundle_consumptions
            WHERE user_id=%s AND instance_id=%s AND principal_id=%s AND request_id=%s""",
            (*_scope_args(auth),auth.principal_id,request_id))
        row=cur.fetchone()
        if row is None:
            raise PermissionDenied("exact bundle consumption history unavailable")
        return _historical_receipt(row)
