"""Freeze a bounded direct Memory owner manifest, never delete content.

The preparation receipt reserves the pending identity, not an erased identity.
The digest binds metadata of exact linked rows, not their content or external
copies. It cannot be used as approval of a future erasure command.
"""
import hashlib
import hmac
import json
from uuid import UUID,uuid4,uuid5,NAMESPACE_URL
from psycopg.rows import dict_row
from psycopg.errors import UniqueViolation,LockNotAvailable,DeadlockDetected,QueryCanceled
from .admin_configuration import _authority
from .model_registry import _scope
from .operation_contracts import require_idle
from .operator_retention import _latest,_public,_timeouts
from .runtime import PermissionDenied,VersionConflict,IdempotencyConflict
from .memory_erasure_preparation_contracts import PrepareMemoryErasure

MANIFEST_VERSION=1
ROW_LIMIT=256
SOURCE_LIMIT=128
# Each projection is metadata only. In particular concept_key, slot keys,
# quotes, values and fingerprints of private content are never selected.
_SURFACES=(
    ("memory_revisions","memory_id","version,action,record_status,source_turn_id,event_id","version"),
    ("memory_claim_support","memory_id","version,source_turn_id","version,source_turn_id"),
    ("memory_meaning_components","memory_id","version,position","version,position"),
    ("memory_meaning_associations","memory_id","version,position","version,position"),
    ("memory_extraction_candidates","target_memory_id","candidate_id,target_version,status,source_turn_id","candidate_id"),
    ("memory_model_candidates","approved_memory_id","candidate_id,approved_version,status,source_turn_id","candidate_id"),
    ("memory_entity_evidence_links","memory_id","link_id,memory_version,source_turn_id,event_id","link_id"),
)
_FLAGS={"erasure_authorized":False,"erasure_confirmed":False,"propagation_complete":False,
        "execution_authorized":False,"selection_changed":False,"policy_enforced":False,
        "external_references_verified":False,"content_deleted":False,"identity_erased":False,
        "inventory_complete":False}

def _base(auth):
    return {"user_id":str(auth.user_id),"instance_id":str(auth.instance_id),
            "principal_id":str(auth.principal_id),**_FLAGS}

def _sha(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(",",":"),allow_nan=False).encode()).hexdigest()

def _validate(auth,change):
    _authority(auth)
    if type(change) is not PrepareMemoryErasure:
        raise TypeError("expected exact Memory erasure preparation command")
    return PrepareMemoryErasure.model_validate_json(change.model_dump_json())

def _approval(auth,change,manifest_sha):
    return _sha({"domain":"memory.erasure.prepare.v1","user_id":str(auth.user_id),
        "instance_id":str(auth.instance_id),"principal_id":str(auth.principal_id),
        "change":change.model_dump(mode="json"),"manifest_sha256":manifest_sha})

def _target(cur,auth,change,*,lock=False):
    uid,iid=auth.user_id,auth.instance_id
    _scope(cur,uid,iid)
    args=(uid,iid,change.memory_id,change.erasure_request_id,change.requested_version)
    # Retention review serializes on the request. The source withdrawal
    # owner locks the Memory row before the historical revision.
    cur.execute("""SELECT status FROM memory_erasure_requests WHERE user_id=%s AND instance_id=%s
                   AND memory_id=%s AND request_id=%s AND requested_version=%s"""+
                (" FOR UPDATE" if lock else ""),args)
    req=cur.fetchone()
    if req is None or req["status"]!="PENDING_RETENTION_REVIEW":
        raise PermissionDenied("exact pending Memory erasure request unavailable")
    cur.execute("""SELECT version,record_status,source_turn_id,content_state FROM memory_records
                   WHERE user_id=%s AND instance_id=%s AND memory_id=%s"""+
                (" FOR SHARE" if lock else ""),args[:3])
    target=cur.fetchone()
    if target is None:
        raise PermissionDenied("Memory target unavailable")
    cur.execute("""SELECT revision FROM historical_recall_revisions WHERE user_id=%s AND instance_id=%s"""+
                (" FOR UPDATE" if lock else ""),args[:2])
    rev=cur.fetchone()
    if rev is None:
        raise VersionConflict("historical revision unavailable")
    return target,rev["revision"],_latest(cur,auth,change.memory_id)

def _prior(cur,auth,rid):
    cur.execute("""SELECT * FROM memory_erasure_preparations WHERE user_id=%s AND instance_id=%s
                   AND request_id=%s""",(auth.user_id,auth.instance_id,rid))
    row=cur.fetchone()
    if row is not None and row["principal_id"]!=auth.principal_id:
        raise PermissionDenied("preparation receipt unavailable")
    return row

def _assessment(cur,auth,change,target,revision,review):
    args=(auth.user_id,auth.instance_id,change.memory_id)
    cur.execute("""SELECT 1 FROM memory_erasure_preparations WHERE user_id=%s AND instance_id=%s
                   AND memory_id=%s""",args)
    already=cur.fetchone() is not None
    counts={"memory_records":1}
    sources={target["source_turn_id"]}
    rows_by_table={}
    truncated=[]
    for table,key,columns,order in _SURFACES:
        # Fixed internal identifiers; no caller-generated table or predicate.
        cur.execute(f"""SELECT {columns} FROM {table} WHERE user_id=%s AND instance_id=%s
                        AND {key}=%s ORDER BY {order} LIMIT %s""",(*args,ROW_LIMIT+1))
        rows=cur.fetchall()
        counts[table]=len(rows)
        if len(rows)>ROW_LIMIT:
            truncated.append(table)
        for row in rows[:ROW_LIMIT]:
            if "source_turn_id" in row:
                sources.add(row["source_turn_id"])
        rows_by_table[table]=[_public(r) for r in rows[:ROW_LIMIT]]
    if len(sources)>SOURCE_LIMIT:
        truncated.append("direct_sources")
    selected=sorted(sources)[:SOURCE_LIMIT]
    cur.execute("""SELECT source_turn_id FROM memory_source_withdrawals WHERE user_id=%s
                   AND instance_id=%s AND source_turn_id=ANY(%s::uuid[])""",
                (*args[:2],selected))
    withdrawn={r["source_turn_id"] for r in cur.fetchall()}
    source_states=[{"source_turn_id":str(s),"withdrawn":s in withdrawn} for s in selected]
    # The exact linked revision chain must still be contiguous. A truncated
    # chain never passes. All direct source turns, including retraction
    # evidence, require independent whole-turn withdrawal before freeze.
    chain=[r["version"] for r in rows_by_table["memory_revisions"]]
    chain_current=(len(chain)==change.requested_version and
                   all(v==i for i,v in enumerate(chain,1)) and
                   bool(chain) and rows_by_table["memory_revisions"][-1]["record_status"]=="RETRACTED"
                   and rows_by_table["memory_revisions"][-1]["source_turn_id"]==str(target["source_turn_id"]))
    blockers=[]
    if target["content_state"]!="PRESENT":
        blockers.append("CONTENT_FREE_IDENTITY_NOT_PREPARABLE")
    if target["version"]!=change.requested_version or target["record_status"]!="RETRACTED" or not chain_current:
        blockers.append("REQUEST_TARGET_OR_REVISION_CHAIN_CHANGED")
    if revision!=change.expected_historical_revision:
        blockers.append("HISTORICAL_REVISION_CHANGED")
    if (review["review_revision"]!=change.expected_review_revision or
        review["blocker"]!="OWNER_ERASURE_CONTRACT_MISSING" or
        review["policy_ref"]!=str(change.policy_ref) or review["inventory_ref"]!=str(change.inventory_ref)):
        blockers.append("EXACT_RETENTION_REVIEW_REFERENCES_REQUIRED")
    if already:
        blockers.append("IDENTITY_ALREADY_PREPARED")
    if truncated:
        blockers.append("OWNER_MANIFEST_BOUNDS_REACHED")
    if withdrawn!=sources:
        blockers.append("DIRECT_SOURCE_WITHDRAWALS_INCOMPLETE")
    # Preserve manifest v1 metadata and existing historical receipts.
    manifest_sha=_sha({"version":MANIFEST_VERSION,"target":_public({
        k:v for k,v in target.items() if k!="content_state"}),
        "owner_counts":counts,"rows":rows_by_table,"sources":source_states,"truncated":truncated})
    return {"eligible":not blockers,"blockers":blockers,"manifest_version":MANIFEST_VERSION,
        "manifest_sha256":manifest_sha,"owner_counts":counts,"source_count":len(sources),
        "direct_sources":source_states,"truncated_surfaces":truncated,
        "current_historical_revision":revision,"current_review_revision":review["review_revision"],
        "identity_already_prepared":already,"revision_chain_current":chain_current,
        "future_erasure_blockers":["DEPLOYMENT_POLICY_AND_HOLDS_NOT_VERIFIED",
            "UNLINKED_AND_TRANSITIVE_COPIES_UNRESOLVED","OWNER_ERASURE_ACTIVATION_MISSING",
            "AUDIT_REPLAY_AND_RESTORE_CONTRACTS_MISSING","FRESH_DESTRUCTIVE_AUTHORIZATION_REQUIRED"]}

def preview_memory_erasure_preparation(connection,authority,change):
    require_idle(connection)
    change=_validate(authority,change)
    try:
        with connection.transaction(),connection.cursor(row_factory=dict_row) as cur:
            cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            _timeouts(cur)
            target,revision,review=_target(cur,authority,change)
            assessment=_assessment(cur,authority,change,target,revision,review)
            return {"type":"memory_erasure_preparation_preview",**_base(authority),
                    "change":change.model_dump(mode="json"),**assessment,
                    "approval_sha256":_approval(authority,change,assessment["manifest_sha256"]),
                    "semantics":"PREPARE_ONLY; freeze exact linked owner copies; no deletion authorization"}
    except (LockNotAvailable,DeadlockDetected,QueryCanceled) as exc:
        raise VersionConflict("Memory preparation unavailable; reload") from exc

def _receipt(auth,row,*,replayed):
    return {"type":"memory_erasure_preparation_receipt",**_base(auth),**_public(row),
            "state":"PREPARED_NOT_ERASED","identity_reserved":True,"linked_owner_copies_frozen":True,
            "erasure_status":"PENDING_RETENTION_REVIEW","replayed":replayed,
            "semantics":"HISTORICAL_PREPARATION_ONLY; not proof of current deletion readiness"}

def read_memory_erasure_preparation_receipt(connection,authority,request_id):
    require_idle(connection)
    _authority(authority)
    if type(request_id) is not UUID:
        raise ValueError("invalid preparation request")
    with connection.transaction(),connection.cursor(row_factory=dict_row) as cur:
        cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        _timeouts(cur)
        _scope(cur,authority.user_id,authority.instance_id)
        row=_prior(cur,authority,request_id)
        if row is None:
            raise PermissionDenied("preparation receipt unavailable")
        return _receipt(authority,row,replayed=False)

def _event(cur,auth,change,manifest_sha,digest):
    uid,iid=auth.user_id,auth.instance_id
    stream=uuid5(NAMESPACE_URL,f"persona-agent/memory-erasure-preparation/{iid}")
    event=uuid4()
    cur.execute("""INSERT INTO event_streams(stream_id,user_id,instance_id,domain)
                   VALUES(%s,%s,%s,'memory_erasure_preparation') ON CONFLICT(stream_id) DO NOTHING""",(stream,uid,iid))
    cur.execute("""UPDATE event_streams SET last_sequence=last_sequence+1
                   WHERE stream_id=%s AND user_id=%s AND instance_id=%s RETURNING last_sequence""",(stream,uid,iid))
    seq=cur.fetchone()
    if seq is None:
        raise PermissionDenied("preparation event scope unavailable")
    payload={"memory_id":str(change.memory_id),"erasure_request_id":str(change.erasure_request_id),
             "requested_version":change.requested_version,"request_id":str(change.request_id),
             "principal_id":str(auth.principal_id),"manifest_sha256":manifest_sha,"approval_sha256":digest,
             "state":"PREPARED_NOT_ERASED","historical_revision":change.expected_historical_revision,
             "fence_revision":change.expected_historical_revision+1,"erasure_confirmed":False,"propagation_complete":False}
    cur.execute("""INSERT INTO events(event_id,event_type,schema_version,user_id,instance_id,stream_id,
                   stream_sequence,source_id,trust_level,correlation_id,payload)
                   VALUES(%s,'memory.erasure.prepared.v1',1,%s,%s,%s,%s,%s,'TRUSTED_PLATFORM',%s,%s::jsonb)""",
                (event,uid,iid,stream,seq["last_sequence"],"memory-preparation.operator:"+str(auth.principal_id),
                 change.request_id,json.dumps(payload)))
    cur.execute("INSERT INTO outbox(outbox_id,event_id) VALUES(%s,%s)",(uuid4(),event))
    return event

def apply_memory_erasure_preparation(connection,authority,change,*,confirmed_sha256):
    require_idle(connection)
    change=_validate(authority,change)
    if type(confirmed_sha256) is not str or len(confirmed_sha256)!=64 or not confirmed_sha256.isascii():
        raise PermissionDenied("exact preparation approval required")
    uid,iid=authority.user_id,authority.instance_id
    try:
        with connection.transaction(),connection.cursor(row_factory=dict_row) as cur:
            _timeouts(cur)
            target,revision,review=_target(cur,authority,change,lock=True)
            prior=_prior(cur,authority,change.request_id)
            if prior is not None:
                if _approval(authority,change,prior["manifest_sha256"])!=prior["approval_sha256"]:
                    raise IdempotencyConflict("preparation request reused")
                if not hmac.compare_digest(prior["approval_sha256"],confirmed_sha256):
                    raise PermissionDenied("exact preparation approval required")
                return _receipt(authority,prior,replayed=True)
            assessment=_assessment(cur,authority,change,target,revision,review)
            digest=_approval(authority,change,assessment["manifest_sha256"])
            if not hmac.compare_digest(digest,confirmed_sha256):
                raise VersionConflict("preparation approval or manifest changed; reload")
            if not assessment["eligible"]:
                raise VersionConflict("Memory preparation blocked: "+",".join(assessment["blockers"]))
            event=_event(cur,authority,change,assessment["manifest_sha256"],digest)
            cur.execute("""INSERT INTO memory_erasure_preparations(user_id,instance_id,memory_id,
                           erasure_request_id,requested_version,request_id,principal_id,review_revision,
                           historical_revision,fence_revision,policy_ref,inventory_ref,authorization_ref,manifest_version,
                           manifest_sha256,approval_sha256,owner_counts,source_count,event_id)
                           VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s,%s) RETURNING *""",
                        (uid,iid,change.memory_id,change.erasure_request_id,change.requested_version,
                         change.request_id,authority.principal_id,review["review_revision"],revision,revision+1,
                         change.policy_ref,change.inventory_ref,change.authorization_ref,MANIFEST_VERSION,
                         assessment["manifest_sha256"],digest,json.dumps(assessment["owner_counts"]),
                         assessment["source_count"],event))
            row=cur.fetchone()
            # Mutate the shared fence row, not just lock it: an older
            # REPEATABLE READ writer must serialize-fail rather than use a
            # snapshot in which the immutable marker does not yet exist.
            cur.execute("""UPDATE historical_recall_revisions SET revision=revision+1
                           WHERE user_id=%s AND instance_id=%s AND revision=%s""",(uid,iid,revision))
            if cur.rowcount!=1:
                raise VersionConflict("Memory preparation fence changed")
            return _receipt(authority,row,replayed=False)
    except UniqueViolation as exc:
        raise IdempotencyConflict("Memory identity already prepared") from exc
    except (LockNotAvailable,DeadlockDetected,QueryCanceled) as exc:
        raise VersionConflict("Memory preparation contention; reload") from exc
