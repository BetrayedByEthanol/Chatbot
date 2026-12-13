"""Reserved direct Memory owner effect transaction.

No public mutation entrypoint, no DDL, no production activation. The staged
bundle, effects, receipt and audit event share the caller's transaction.
"""
from uuid import UUID
from psycopg.pq import TransactionStatus
from psycopg.rows import dict_row
from psycopg import sql
from pydantic import ValidationError

from .admin_configuration import _authority
from .operation_contracts import require_idle
from .operator_retention import _public
from .retention_governance import _begin,_scope_args,_event,_confirm,_current_revision,_now
from .memory_restore_contracts import metadata_digest
from .memory_removal_contracts import DirectMemoryRemovalCounts,REMOVAL_SEQUENCE,_CLEAR_FIELDS
from .memory_erasure_preparation import _SURFACES
from .memory_disposition_bundle import (_validated,_assess_bundle,_stage_bundle_consumption,
    _receipt_parts_bundle,_reviews,_deadline,_bounded_rows)
from .memory_identity import historical_write_receipt
from .memory_owner_effect_contracts import MemoryOwnerEffectsReceipt
from .runtime import PermissionDenied,VersionConflict

_CHILDREN={table:(key,columns,order) for table,key,columns,order in _SURFACES
           if table!="memory_revisions"}
_PARENT="memory_id,user_id,instance_id,version,record_status,source_conversation_id,source_turn_id,created_at,updated_at"
_REVISION="memory_id,user_id,instance_id,version,action,record_status,source_conversation_id,source_turn_id,event_id,admin_approval_id,recorded_at"
_ARCHIVE="origin,candidate_id,source_turn_id,source_event_id,target_memory_id,target_version,target_revision_event_id,status,recorded_at"
_EVENT="""event_id,event_type,schema_version,stream_id,stream_sequence,trust_level,correlation_id,causation_id,
    occurred_at,recorded_at,memory_replay_state,memory_replay_target_id,memory_replay_disposition_ref,
    memory_payload_state,memory_payload_disposition_ref,payload IS NOT NULL AS payload_present,
    payload_ref IS NOT NULL AS payload_ref_present,source_event_key IS NOT NULL AS source_key_present,
    idempotency_key IS NOT NULL AS key_present"""
_DELIVERY="""delivery_id,event_id,consumer_id,status,attempt_count,max_attempts,claim_generation,
    processed_at,eligible_at,created_at,updated_at,lease_until,worker_id IS NOT NULL AS worker_present,
    last_error IS NOT NULL AS diagnostic_present,retired_from_status,retired_at,retirement_disposition_ref"""
_OUTBOX="outbox_id,event_id,created_at,dispatched_at,retired_at,retirement_disposition_ref"


def _rows(cur,query,args,check):
    return _bounded_rows(cur,query,args,check)


def _identity_rows(cur,args,check):
    return {
        "parent":_rows(cur,f"""SELECT {_PARENT},content_state FROM memory_records
            WHERE user_id=%s AND instance_id=%s AND memory_id=%s ORDER BY memory_id""",args,check),
        "revisions":_rows(cur,f"""SELECT {_REVISION},content_state FROM memory_revisions
            WHERE user_id=%s AND instance_id=%s AND memory_id=%s ORDER BY version""",args,check)}


def _journal_rows(cur,args,check):
    event_ids=[r["event_id"] for r in _rows(cur,"""SELECT event_id
        FROM memory_disposition_bundle_events(%s,%s,%s) ORDER BY event_id""",args,check)]
    return {
        "events":_rows(cur,f"""SELECT {_EVENT} FROM events WHERE user_id=%s AND instance_id=%s
            AND event_id=ANY(%s::uuid[]) ORDER BY event_id""",(*args[:2],event_ids),check),
        "deliveries":_rows(cur,f"""SELECT {_DELIVERY} FROM event_deliveries
            WHERE event_id=ANY(%s::uuid[]) ORDER BY delivery_id""",(event_ids,),check),
        "outbox":_rows(cur,f"""SELECT {_OUTBOX} FROM outbox
            WHERE event_id=ANY(%s::uuid[]) ORDER BY outbox_id""",(event_ids,),check)}


def _canonical(rows):
    return sorted(metadata_digest(_public(r)) for r in rows)


def _same(before,after,*,except_fields=()):
    def normalized(rows):
        return _canonical([{k:v for k,v in r.items() if k not in except_fields} for r in rows])
    return normalized(before)==normalized(after)


def _require(condition,reason):
    if not condition:
        raise VersionConflict("Memory owner effects: "+reason)


def _one(cur,query,args):
    cur.execute(query,args)
    _require(cur.rowcount==1,"exact affected row changed")


def _staged(cur,auth,request):
    cur.execute("""SELECT * FROM memory_disposition_bundle_consumptions
        WHERE user_id=%s AND instance_id=%s AND principal_id=%s AND request_id=%s
          AND memory_id=%s AND staging_transaction_id=pg_current_xact_id()::text FOR SHARE""",
        (*_scope_args(auth),auth.principal_id,request.request_id,request.target.memory_id))
    row=cur.fetchone()
    if row is None:
        raise PermissionDenied("exact same-transaction bundle required")
    saved,pin=_receipt_parts_bundle(row)
    if saved!=request:
        raise PermissionDenied("staged bundle request changed")
    return row,pin


def _receipt_rows(cur,auth,mid,check):
    uid,iid=_scope_args(auth)
    rows=_rows(cur,"""SELECT receipt_id,command_type,event_id,memory_replay_state,
        request_fingerprint IS NOT NULL AS fingerprint_present,idempotency_key IS NOT NULL AS key_present,
        result_version IS NOT NULL AS result_version_present,result_label IS NOT NULL AS result_label_present
        FROM command_receipts WHERE user_id=%s AND instance_id=%s AND result_json->>'memory_id'=%s::text
          AND command_type IN ('memory.admit.v1','memory.amend.v1','memory.admin.amend.v1')
        ORDER BY receipt_id""",(uid,iid,mid),check)
    for row in rows:
        check()
        history=historical_write_receipt(cur,uid,iid,mid,row["receipt_id"])
        row["result"]=history.result.model_dump(mode="json")
    return rows


def _postcondition_evidence(cur,auth,request,check):
    args=(*_scope_args(auth),request.target.memory_id)
    identity=_identity_rows(cur,args,check)
    journal=_journal_rows(cur,args,check)
    receipts=_receipt_rows(cur,auth,request.target.memory_id,check)
    archives=_rows(cur,f"""SELECT {_ARCHIVE} FROM memory_candidate_audit
        WHERE user_id=%s AND instance_id=%s AND target_memory_id=%s ORDER BY origin,candidate_id""",args,check)
    sources=_rows(cur,"""SELECT source_turn_id,conversation_id,request_id
        FROM memory_source_withdrawals WHERE user_id=%s AND instance_id=%s AND memory_id=%s
        ORDER BY source_turn_id""",args,check)
    remaining={}
    for table,(key,_,_) in _CHILDREN.items():
        check()
        cur.execute(f"""SELECT EXISTS(SELECT 1 FROM {table}
            WHERE user_id=%s AND instance_id=%s AND {key}=%s) AS present""",args)
        remaining[table]=cur.fetchone()["present"]
    return {**identity,**journal,"receipts":receipts,"archives":archives,"sources":sources,
            "remaining_linked_rows":remaining}


def _postcondition_digest(evidence):
    return metadata_digest({"domain":"memory.owner.effects.postconditions.v1",
        "evidence":{k:[_public(r) for r in v] if isinstance(v,list) else v for k,v in evidence.items()}})


def _flush_owner_constraints(cur):
    # Flush only direct-owner deferred fences and historical bump triggers;
    # never SET ALL IMMEDIATE (the unconditional bundle commit denial stays).
    cur.execute("""SELECT DISTINCT t.tgname AS name FROM pg_trigger t
        WHERE t.tgrelid IN (SELECT to_regclass(n) FROM unnest(%s::text[]) AS names(n))
          AND t.tgdeferrable AND t.tgfoid IN
          (to_regprocedure('fence_prepared_memory_copy()'),to_regprocedure('bump_historical_recall_revision()'),
           to_regprocedure('fence_withdrawn_memory_source_write()'))
        ORDER BY t.tgname LIMIT 65""",(list(_CHILDREN)+["memory_records","memory_revisions"],))
    names=[r["name"] for r in cur.fetchall()]
    _require(0<len(names)<=64,"owner constraint inventory unavailable")
    cur.execute(sql.SQL("SET CONSTRAINTS {} IMMEDIATE").format(
        sql.SQL(",").join(sql.Identifier(n) for n in names)))


def _apply_effects(cur,auth,request,confirmed_sha256):
    check=_deadline()
    bundle,pin=_staged(cur,auth,request)
    _confirm(bundle["approval_sha256"],confirmed_sha256)
    cur.execute("""SELECT 1 FROM memory_owner_removal_effect_receipts
        WHERE user_id=%s AND instance_id=%s AND bundle_request_id=%s""",
        (*_scope_args(auth),request.request_id))
    _require(cur.fetchone() is None,"bundle effects already staged")
    fresh=_assess_bundle(cur,auth,request,write=True,staged=True)
    _require(fresh["direct_bundle_matches"] and fresh["approval_sha256"]==confirmed_sha256,
             "staged authorization or exact object evidence changed")
    uid,iid=_scope_args(auth)
    mid=request.target.memory_id
    args=(uid,iid,mid)
    reviews=_reviews(cur,auth,request)
    refs={(c.kind,c.object_id,c.candidate_origin):r["request_id"] for r,c,_ in reviews}
    _require(len(refs)==len(reviews)==pin.required_count,"exact review identity mismatch")
    cur.execute("""SELECT owner_counts FROM memory_erasure_preparations
        WHERE user_id=%s AND instance_id=%s AND memory_id=%s""",args)
    expected=DirectMemoryRemovalCounts.model_validate(cur.fetchone()["owner_counts"])
    before=_postcondition_evidence(cur,auth,request,check)
    _require(not before["archives"],"unexpected preexisting candidate archive")
    child_rows={}
    for table,(key,columns,order) in _CHILDREN.items():
        check()
        cur.execute(f"""SELECT ctid::text AS row_locator,{columns} FROM {table} WHERE user_id=%s AND instance_id=%s AND {key}=%s
            ORDER BY {order} LIMIT 257 FOR UPDATE NOWAIT""",args)
        rows=cur.fetchall()
        _require(len(rows)==getattr(expected,table),"linked owner count changed")
        child_rows[table]=rows

    # Archive from authoritative live candidate/revision, not caller JSON.
    for table,origin,key,version in (
        ("memory_extraction_candidates","EXPLICIT_EXTRACTION","target_memory_id","target_version"),
        ("memory_model_candidates","REVIEWED_MODEL","approved_memory_id","approved_version")):
        for row in child_rows[table]:
            check()
            _require(("CANDIDATE_ARCHIVE",row["candidate_id"],origin) in refs,"candidate review missing")
            _one(cur,f"""INSERT INTO memory_candidate_audit(user_id,instance_id,origin,candidate_id,
                source_turn_id,source_event_id,target_memory_id,target_version,target_revision_event_id,status)
                SELECT c.user_id,c.instance_id,%s,c.candidate_id,c.source_turn_id,c.source_event_id,
                    c.{key},c.{version},v.event_id,c.status FROM {table} c JOIN memory_revisions v
                    ON v.user_id=c.user_id AND v.instance_id=c.instance_id AND v.memory_id=c.{key}
                    AND v.version=c.{version}
                WHERE c.user_id=%s AND c.instance_id=%s AND c.{key}=%s AND c.candidate_id=%s""",
                (origin,*args,row["candidate_id"]))

    # Retire executable replay keys without releasing their scoped uniqueness.
    for row in before["receipts"]:
        check()
        oid=row["receipt_id"]
        _require(("RECEIPT_RETIRE",oid,None) in refs,"receipt review missing")
        _one(cur,"""UPDATE command_receipts SET memory_replay_state='RETIRED',request_fingerprint=NULL
            WHERE user_id=%s AND instance_id=%s AND receipt_id=%s AND result_json->>'memory_id'=%s::text
              AND memory_replay_state='LIVE'""",(uid,iid,oid,mid))
    # Retirement precedes payload clearing and terminal nonprocessing. The
    # established transition triggers verify exact lineage/unchanged fields.
    for row in before["events"]:
        check()
        oid=row["event_id"]
        _one(cur,"""UPDATE events SET memory_replay_state='RETIRED',memory_replay_target_id=%s,
            memory_replay_disposition_ref=%s WHERE user_id=%s AND instance_id=%s AND event_id=%s
              AND memory_replay_state='LIVE'""",(mid,refs["EVENT_RETIRE",oid,None],uid,iid,oid))
        _one(cur,"""UPDATE events SET memory_payload_state='CLEARED',memory_payload_disposition_ref=%s,
            payload=NULL,payload_ref=NULL WHERE user_id=%s AND instance_id=%s AND event_id=%s
              AND memory_replay_state='RETIRED' AND memory_payload_state='PRESENT'""",
            (refs["EVENT_CLEAR_PAYLOAD",oid,None],uid,iid,oid))
    for row in before["deliveries"]:
        check()
        if row["status"]!="PROCESSED":
            oid=row["delivery_id"]
            _one(cur,"""UPDATE event_deliveries SET retired_from_status=status,status='RETIRED',
                retirement_disposition_ref=%s WHERE delivery_id=%s AND event_id=%s AND status=%s""",
                (refs["DELIVERY_RETIRE",oid,None],oid,row["event_id"],row["status"]))
    for row in before["outbox"]:
        check()
        if row["dispatched_at"] is None:
            oid=row["outbox_id"]
            _one(cur,"""UPDATE outbox SET retirement_disposition_ref=%s
                WHERE outbox_id=%s AND event_id=%s AND dispatched_at IS NULL""",
                (refs["OUTBOX_RETIRE",oid,None],oid,row["event_id"]))

    # Exact leaf-first removal, comparing identities returned by SQL, not
    # only aggregate counts. No cascade or caller-supplied SQL identifiers.
    affected={}
    for table,_ in REMOVAL_SEQUENCE:
        check()
        if table in _CHILDREN:
            key,columns,_=_CHILDREN[table]
            cur.execute(f"""DELETE FROM {table} WHERE user_id=%s AND instance_id=%s AND {key}=%s
                RETURNING ctid::text AS row_locator,{columns}""",args)
            removed=cur.fetchall()
            _require(_same(child_rows[table],removed),"linked affected identity mismatch")
            affected[table]=len(removed)
        else:
            fields=",".join(f"{name}=NULL" for name in _CLEAR_FIELDS[table])
            columns=_REVISION if table=="memory_revisions" else _PARENT
            old=before["revisions" if table=="memory_revisions" else "parent"]
            cur.execute(f"""UPDATE {table} SET {fields},content_state='TOMBSTONE'
                WHERE user_id=%s AND instance_id=%s AND memory_id=%s AND content_state='PRESENT'
                RETURNING {columns},content_state""",args)
            cleared=cur.fetchall()
            _require(_same(old,cleared,except_fields=("content_state",)),"cleared identity or revision changed")
            affected[table]=len(cleared)
    counts=DirectMemoryRemovalCounts.model_validate(affected)
    _require(counts==expected,"affected counts do not match preparation")

    _flush_owner_constraints(cur)
    check()
    cur.execute("""SELECT revision FROM historical_recall_revisions
        WHERE user_id=%s AND instance_id=%s""",args[:2])
    final_revision=cur.fetchone()["revision"]
    _require(final_revision>request.target.expected_historical_revision,"historical fence did not advance")
    after=_postcondition_evidence(cur,auth,request,check)
    _require(not any(after["remaining_linked_rows"].values()),"direct linked content remains")
    _require(_same(before["parent"],after["parent"],except_fields=("content_state",))
        and _same(before["revisions"],after["revisions"],except_fields=("content_state",))
        and _same(before["sources"],after["sources"]),"preserved source or identity lineage changed")
    _require(_same(before["receipts"],after["receipts"],except_fields=("memory_replay_state","fingerprint_present")),
             "receipt metadata changed")
    _require(_same(before["events"],after["events"],except_fields=("memory_replay_state","memory_replay_target_id",
        "memory_replay_disposition_ref","memory_payload_state","memory_payload_disposition_ref",
        "payload_present","payload_ref_present")),"journal envelope changed")
    _require(_same([d for d in before["deliveries"] if d["status"]=="PROCESSED"],
                   [d for d in after["deliveries"] if d["status"]=="PROCESSED"]),"processed delivery changed")
    _require(_same([o for o in before["outbox"] if o["dispatched_at"] is not None],
                   [o for o in after["outbox"] if o["dispatched_at"] is not None]),"dispatched outbox changed")
    _require(_same(before["deliveries"],after["deliveries"],except_fields=(
        "status","retired_from_status","retired_at","retirement_disposition_ref","updated_at"))
        and _same(before["outbox"],after["outbox"],except_fields=("retired_at","retirement_disposition_ref")),
        "journal child identities or preserved metadata changed")
    _require({(a["origin"],a["candidate_id"]) for a in after["archives"]}==
        {(c.candidate_origin,c.object_id) for _,c,_ in reviews if c.kind=="CANDIDATE_ARCHIVE"},
        "candidate archive coverage changed")
    now=_now(cur)
    _require(_current_revision(cur,auth)==pin.governance_revision and
             all(c.expires_at>now for _,c,_ in reviews),"governance or review expiry changed during effects")
    post_sha=_postcondition_digest(after)
    event=_event(cur,auth,"memory.owner.removal.effects.staged.v1",request.request_id,
        {"postcondition_sha256":post_sha,"bundle_approval_sha256":confirmed_sha256,
         "final_historical_revision":final_revision})
    receipt=MemoryOwnerEffectsReceipt(user_id=uid,instance_id=iid,principal_id=auth.principal_id,
        bundle=request,manifest_sha256=pin.manifest_sha256,bundle_approval_sha256=confirmed_sha256,
        affected_counts=counts,disposition_count=pin.required_count,
        previous_historical_revision=request.target.expected_historical_revision,
        final_historical_revision=final_revision,postcondition_sha256=post_sha,event_id=event)
    cur.execute("""INSERT INTO memory_owner_removal_effect_receipts
        (user_id,instance_id,bundle_request_id,principal_id,memory_id,manifest_sha256,bundle_approval_sha256,
         affected_counts,disposition_count,previous_historical_revision,final_historical_revision,
         postcondition_sha256,event_id) VALUES(%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s,%s,%s,%s,%s)""",
        (uid,iid,request.request_id,auth.principal_id,mid,pin.manifest_sha256,confirmed_sha256,
         counts.model_dump_json(),pin.required_count,receipt.previous_historical_revision,final_revision,post_sha,event))
    cur.execute("SET CONSTRAINTS memory_owner_effect_receipt_postconditions IMMEDIATE")
    check()
    return receipt


def _apply_staged_owner_effects(cur,auth,request,*,confirmed_sha256):
    """Private reserved path; called only inside the same staged transaction."""
    request=_validated(auth,request)
    if cur.connection.info.transaction_status!=TransactionStatus.INTRANS:
        raise ValueError("explicit existing owner transaction required")
    with cur.connection.transaction():
        return _apply_effects(cur,auth,request,confirmed_sha256)


def _stage_atomic_memory_removal(cur,auth,request,*,confirmed_sha256):
    """Full atomic participant; production staging CHECK rejects before effects.

    Outer savepoint ensures consumption and every effect roll back together
    even if a future caller catches an exception. No independent commit.
    """
    if cur.connection.info.transaction_status!=TransactionStatus.INTRANS:
        raise ValueError("explicit existing owner transaction required")
    with cur.connection.transaction():
        _stage_bundle_consumption(cur,auth,request,confirmed_sha256=confirmed_sha256)
        return _apply_staged_owner_effects(cur,auth,request,confirmed_sha256=confirmed_sha256)


def _effect_history(cur,auth,request_id):
    cur.execute("""SELECT r.*,b.command_json FROM memory_owner_removal_effect_receipts r
        JOIN memory_disposition_bundle_consumptions b ON b.user_id=r.user_id AND b.instance_id=r.instance_id
            AND b.request_id=r.bundle_request_id
        WHERE r.user_id=%s AND r.instance_id=%s AND r.principal_id=%s AND r.bundle_request_id=%s""",
        (*_scope_args(auth),auth.principal_id,request_id))
    row=cur.fetchone()
    if row is None:
        raise PermissionDenied("exact owner effect receipt unavailable")
    from .memory_disposition_bundle_contracts import DispositionBundleRequest
    try:
        request=DispositionBundleRequest.model_validate(row["command_json"])
        receipt=MemoryOwnerEffectsReceipt(bundle=request,**{k:v for k,v in row.items()
            if k not in ("command_json","memory_id","bundle_request_id","recorded_at")})
    except (ValidationError,ValueError,TypeError) as exc:
        raise VersionConflict("owner effect receipt evidence inconsistent") from exc
    cur.execute("SELECT memory_owner_effects_match(%s,%s,%s) AS matches",
                (*_scope_args(auth),request_id))
    if (not cur.fetchone()["matches"] or
            _postcondition_digest(_postcondition_evidence(cur,auth,request,_deadline()))!=receipt.postcondition_sha256):
        raise VersionConflict("owner effect receipt postconditions changed")
    return {"type":"memory_owner_removal_effect_history","receipt":receipt.model_dump(mode="json"),
            "historical_only":True,"postconditions_match":True,"execution_authorized":False,
            "startup_authorized":False}


def read_owner_effect_history(connection,auth,request_id):
    require_idle(connection)
    _authority(auth)
    if type(request_id) is not UUID:
        raise ValueError("exact bundle identity required")
    with connection.transaction(),connection.cursor(row_factory=dict_row) as cur:
        _begin(cur,auth,write=False)
        return _effect_history(cur,auth,request_id)
