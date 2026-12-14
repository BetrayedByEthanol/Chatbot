"""Exact source withdrawal, distinct from Memory deletion.

The existing historical revision orders source withdrawal against late
owner commits and delivery. Whole-turn exclusion is separately authorized;
opaque references attest to authorization and disposition, not their proof.
"""
import hashlib
import hmac
import json
from uuid import UUID,uuid4,uuid5,NAMESPACE_URL
from psycopg.rows import dict_row
from psycopg.errors import LockNotAvailable,DeadlockDetected,QueryCanceled,UniqueViolation
from .admin_configuration import _authority
from .model_registry import _scope
from .operation_contracts import require_idle
from .operator_retention import _public,_timeouts
from .runtime import PermissionDenied,VersionConflict,IdempotencyConflict
from .conversation_contracts import StaleHistoricalContext
from .source_withdrawal_contracts import WithdrawMemorySource

_FLAGS={"erasure_confirmed":False,"propagation_complete":False,"execution_authorized":False,
        "selection_changed":False,"policy_enforced":False,"external_references_verified":False,
        "source_text_deleted":False}

def _base(auth):
    return {"user_id":str(auth.user_id),"instance_id":str(auth.instance_id),
            "principal_id":str(auth.principal_id),**_FLAGS}

def require_turn_not_withdrawn(cur,uid,iid,turn_id,*,lock=False):
    if lock:
        cur.execute("""SELECT revision FROM historical_recall_revisions
                       WHERE user_id=%s AND instance_id=%s FOR SHARE""",(uid,iid))
        if cur.fetchone() is None:
            raise StaleHistoricalContext("source scope unavailable")
    cur.execute("SELECT source_not_withdrawn(%s,%s,%s) AS current",(uid,iid,turn_id))
    if not cur.fetchone()["current"]:
        raise StaleHistoricalContext("source explicitly withdrawn")

def require_response_source_not_withdrawn(cur,uid,iid,rid):
    cur.execute("""SELECT turn_id FROM conversation_responses WHERE user_id=%s
                   AND instance_id=%s AND response_id=%s""",(uid,iid,rid))
    row=cur.fetchone()
    if row is None:
        raise StaleHistoricalContext("response source unavailable")
    require_turn_not_withdrawn(cur,uid,iid,row["turn_id"],lock=True)
    cur.execute("SELECT conversation_retention_excluded(%s,%s,%s,\x27response\x27) AS excluded",(uid,iid,rid))
    if cur.fetchone()["excluded"]:
        raise StaleHistoricalContext("response explicitly excluded from reuse")

def _validate(auth,change):
    _authority(auth)
    if type(change) is not WithdrawMemorySource:
        raise TypeError("expected exact source withdrawal")
    return WithdrawMemorySource.model_validate_json(change.model_dump_json())

def _digest(auth,change):
    return hashlib.sha256(json.dumps({"domain":"memory.source.withdrawal.v1",
        "user_id":str(auth.user_id),"instance_id":str(auth.instance_id),
        "principal_id":str(auth.principal_id),"change":change.model_dump(mode="json")},
        sort_keys=True,separators=(",",":"),allow_nan=False).encode()).hexdigest()

def _target(cur,auth,change,*,lock=False):
    uid,iid=auth.user_id,auth.instance_id
    _scope(cur,uid,iid)
    cur.execute("""SELECT m.version,m.record_status FROM memory_erasure_requests e
                   JOIN memory_records m ON m.memory_id=e.memory_id AND m.user_id=e.user_id AND m.instance_id=e.instance_id
                   WHERE e.user_id=%s AND e.instance_id=%s AND e.memory_id=%s
                     AND e.request_id=%s AND e.requested_version=%s"""+
                (" FOR SHARE OF m" if lock else ""),
                (uid,iid,change.memory_id,change.erasure_request_id,change.requested_version))
    row=cur.fetchone()
    if row is None:
        raise PermissionDenied("exact pending Memory erasure request unavailable")
    return dict(row)

def _revision(cur,auth,*,lock=False):
    cur.execute("""SELECT revision FROM historical_recall_revisions WHERE user_id=%s AND instance_id=%s"""+
                (" FOR UPDATE" if lock else ""),(auth.user_id,auth.instance_id))
    row=cur.fetchone()
    if row is None:
        raise VersionConflict("historical revision unavailable")
    return row["revision"]

def _assessment(cur,auth,change,target,revision):
    params=dict(uid=auth.user_id,iid=auth.instance_id,mid=change.memory_id,cid=change.conversation_id,sid=change.source_turn_id)
    cur.execute("""SELECT t.status,
        EXISTS(SELECT 1 FROM memory_revisions r WHERE r.user_id=t.user_id AND r.instance_id=t.instance_id
            AND r.memory_id=%(mid)s AND r.source_conversation_id=t.conversation_id AND r.source_turn_id=t.turn_id)
        OR EXISTS(SELECT 1 FROM memory_claim_support r WHERE r.user_id=t.user_id AND r.instance_id=t.instance_id
            AND r.memory_id=%(mid)s AND r.conversation_id=t.conversation_id AND r.source_turn_id=t.turn_id) AS direct_link,
        source_not_withdrawn(t.user_id,t.instance_id,t.turn_id) AS not_withdrawn
        FROM conversation_turns t WHERE t.user_id=%(uid)s AND t.instance_id=%(iid)s
          AND t.conversation_id=%(cid)s AND t.turn_id=%(sid)s""",params)
    row=cur.fetchone()
    if row is None or not row["direct_link"]:
        raise PermissionDenied("source is not exact revision or support evidence of requested Memory")
    # Other identities with exact current or support links must not be
    # withdrawn implicitly. This detects known sharing, not semantic overlap.
    cur.execute("""SELECT EXISTS(SELECT 1 FROM memory_records m
        WHERE m.user_id=%(uid)s AND m.instance_id=%(iid)s AND m.memory_id<>%(mid)s
          AND m.record_status='ACTIVE' AND (
            m.source_turn_id=%(sid)s OR EXISTS(SELECT 1 FROM memory_claim_support s
                WHERE s.user_id=m.user_id AND s.instance_id=m.instance_id AND s.memory_id=m.memory_id
                  AND s.version=m.version AND s.source_turn_id=%(sid)s))) AS shared_active""",params)
    shared=cur.fetchone()["shared_active"]
    blocker=("REQUEST_TARGET_CHANGED" if target["version"]!=change.requested_version or target["record_status"]!="RETRACTED"
             else "HISTORICAL_REVISION_CHANGED" if revision!=change.expected_historical_revision
             else "SOURCE_ALREADY_WITHDRAWN" if not row["not_withdrawn"]
             else "SHARED_ACTIVE_MEMORY_REQUIRES_SEPARATE_RESOLUTION" if shared
             else None)
    return {"eligible":blocker is None,"blocker":blocker,"current_historical_revision":revision,
            "source_status":row["status"],"shared_active_memory_detected":shared,
            "whole_turn_exclusion":True,"shared_evidence_review_required":True,
            "complete_dependency_inventory":False}

def preview_source_withdrawal(connection,authority,change):
    require_idle(connection)
    change=_validate(authority,change)
    with connection.transaction(),connection.cursor(row_factory=dict_row) as cur:
        cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        _timeouts(cur)
        target=_target(cur,authority,change)
        revision=_revision(cur,authority)
        return {"type":"memory_source_withdrawal_preview",**_base(authority),
                "change":change.model_dump(mode="json"),"approval_sha256":_digest(authority,change),
                **_assessment(cur,authority,change,target,revision)}

def _prior(cur,auth,rid):
    cur.execute("""SELECT * FROM memory_source_withdrawals
                   WHERE user_id=%s AND instance_id=%s AND request_id=%s""",
                (auth.user_id,auth.instance_id,rid))
    row=cur.fetchone()
    if row is not None and row["principal_id"]!=auth.principal_id:
        raise PermissionDenied("source withdrawal receipt unavailable")
    return row

def _receipt(auth,row,*,replayed):
    return {"type":"memory_source_withdrawal_receipt",**_base(auth),**_public(row),
            "source_withdrawn":True,"whole_turn_exclusion":True,"replayed":replayed,
            "complete_dependency_inventory":False,"erasure_status":"PENDING_RETENTION_REVIEW"}

def read_source_withdrawal_receipt(connection,authority,request_id):
    require_idle(connection)
    _authority(authority)
    if type(request_id) is not UUID:
        raise ValueError("invalid withdrawal request")
    with connection.transaction(),connection.cursor(row_factory=dict_row) as cur:
        cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        _timeouts(cur)
        _scope(cur,authority.user_id,authority.instance_id)
        row=_prior(cur,authority,request_id)
        if row is None:
            raise PermissionDenied("source withdrawal receipt unavailable")
        return _receipt(authority,row,replayed=False)

def _event(cur,auth,change,digest,revision):
    uid,iid=auth.user_id,auth.instance_id
    stream=uuid5(NAMESPACE_URL,f"persona-agent/memory-source-withdrawal/{iid}")
    event=uuid4()
    cur.execute("""INSERT INTO event_streams(stream_id,user_id,instance_id,domain)
                   VALUES(%s,%s,%s,'memory_source_withdrawal') ON CONFLICT(stream_id) DO NOTHING""",(stream,uid,iid))
    cur.execute("""UPDATE event_streams SET last_sequence=last_sequence+1
                   WHERE stream_id=%s AND user_id=%s AND instance_id=%s RETURNING last_sequence""",(stream,uid,iid))
    seq=cur.fetchone()
    if seq is None:
        raise PermissionDenied("source withdrawal event scope unavailable")
    detail=dict(memory_id=str(change.memory_id),source_turn_id=str(change.source_turn_id),
                erasure_request_id=str(change.erasure_request_id),historical_revision=revision,
                principal_id=str(auth.principal_id),approval_sha256=digest,erasure_confirmed=False,
                propagation_complete=False)
    cur.execute("""INSERT INTO events(event_id,event_type,schema_version,user_id,instance_id,stream_id,
                   stream_sequence,source_id,trust_level,correlation_id,payload)
                   VALUES(%s,'memory.source.withdrawn.v1',1,%s,%s,%s,%s,%s,'TRUSTED_PLATFORM',%s,%s::jsonb)""",
                (event,uid,iid,stream,seq["last_sequence"],"source-withdrawal.operator:"+str(auth.principal_id),
                 change.request_id,json.dumps(detail)))
    cur.execute("INSERT INTO outbox(outbox_id,event_id) VALUES(%s,%s)",(uuid4(),event))
    return event

def apply_source_withdrawal(connection,authority,change,*,confirmed_sha256):
    require_idle(connection)
    change=_validate(authority,change)
    digest=_digest(authority,change)
    if (type(confirmed_sha256) is not str or len(confirmed_sha256)!=64 or not confirmed_sha256.isascii()
            or not hmac.compare_digest(digest,confirmed_sha256)):
        raise PermissionDenied("exact source withdrawal approval required")
    uid,iid=authority.user_id,authority.instance_id
    try:
        with connection.transaction(),connection.cursor(row_factory=dict_row) as cur:
            _timeouts(cur)
            target=_target(cur,authority,change,lock=True)
            revision=_revision(cur,authority,lock=True)
            prior=_prior(cur,authority,change.request_id)
            if prior is not None:
                if prior["approval_sha256"]!=digest:
                    raise IdempotencyConflict("source withdrawal request reused")
                return _receipt(authority,prior,replayed=True)
            assessment=_assessment(cur,authority,change,target,revision)
            if not assessment["eligible"]:
                raise VersionConflict("source withdrawal blocked: "+assessment["blocker"])
            new_revision=revision+1
            event=_event(cur,authority,change,digest,new_revision)
            cur.execute("""INSERT INTO memory_source_withdrawals(user_id,instance_id,conversation_id,source_turn_id,
                           memory_id,erasure_request_id,requested_version,request_id,principal_id,
                           authorization_ref,disposition_ref,expected_historical_revision,historical_revision,
                           approval_sha256,event_id) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                           RETURNING *""",(uid,iid,change.conversation_id,change.source_turn_id,change.memory_id,
                           change.erasure_request_id,change.requested_version,change.request_id,authority.principal_id,
                           change.authorization_ref,change.disposition_ref,revision,new_revision,digest,event))
            row=cur.fetchone()
            cur.execute("""UPDATE historical_recall_revisions SET revision=%s
                           WHERE user_id=%s AND instance_id=%s AND revision=%s""",(new_revision,uid,iid,revision))
            if cur.rowcount!=1:
                raise VersionConflict("source withdrawal revision changed")
            return _receipt(authority,row,replayed=False)
    except UniqueViolation as exc:
        raise IdempotencyConflict("source withdrawal already recorded") from exc
    except (LockNotAvailable,DeadlockDetected,QueryCanceled) as exc:
        raise VersionConflict("source withdrawal contention; reload") from exc
