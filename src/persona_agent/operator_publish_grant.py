"""Trusted local Procedure publishing-grant withdrawal; no application ingress."""
import hashlib
import hmac
import json
from uuid import UUID
from psycopg.rows import dict_row
from psycopg.errors import UniqueViolation,LockNotAvailable,DeadlockDetected,QueryCanceled
from .admin_configuration import _authority
from .operation_contracts import require_idle
from .procedure_state import _publish
from .lifecycle import TrustedPlatformActor
from .runtime import PermissionDenied,VersionConflict,IdempotencyConflict
from .publish_grant_contracts import WithdrawPublishGrant

def _timeouts(cur):
    cur.execute("SET LOCAL lock_timeout='2s'")
    cur.execute("SET LOCAL statement_timeout='5s'")

def _scope(cur,auth):
    cur.execute("SELECT persona_id FROM persona_instances WHERE user_id=%s AND id=%s",
                (auth.user_id,auth.instance_id))
    row=cur.fetchone()
    if row is None:
        raise PermissionDenied("publisher scope unavailable")
    return row["persona_id"]

def _base(auth,persona):
    return {"user_id":str(auth.user_id),"instance_id":str(auth.instance_id),
            "principal_id":str(auth.principal_id),"persona_id":str(persona),
            "scope":"USER_AND_SHARED_DEFINITION","execution_authorized":False,
            "selection_changed":False,"templates_changed":False}

def _validate(auth,change):
    _authority(auth)
    if type(change) is not WithdrawPublishGrant:
        raise TypeError("expected exact publishing grant withdrawal")
    return WithdrawPublishGrant.model_validate_json(change.model_dump_json())

def _digest(auth,change):
    return hashlib.sha256(json.dumps({"domain":"procedure.publish_grant.withdraw.v1",
        "user_id":str(auth.user_id),"instance_id":str(auth.instance_id),
        "principal_id":str(auth.principal_id),"change":change.model_dump(mode="json")},
        sort_keys=True,separators=(",",":"),allow_nan=False).encode()).hexdigest()

def _target(cur,auth,persona,*,lock=False):
    cur.execute("""SELECT grant_id,active,granted_at FROM procedure_publish_grants
                   WHERE user_id=%s AND persona_id=%s"""+(" FOR UPDATE" if lock else ""),
                (auth.user_id,persona))
    row=cur.fetchone()
    if row is None:
        return {"grant_id":None,"version":0,"status":"NOT_PROVISIONED","withdrawal_request_id":None}
    cur.execute("""SELECT request_id FROM procedure_publish_grant_withdrawals
                   WHERE user_id=%s AND persona_id=%s AND grant_id=%s""",
                (auth.user_id,persona,row["grant_id"]))
    withdrawal=cur.fetchone()
    active=row["active"] and withdrawal is None
    return {"grant_id":str(row["grant_id"]),"version":1 if active else 2,
            "status":"ACTIVE" if active else "WITHDRAWN" if withdrawal else "INACTIVE",
            "granted_at":row["granted_at"].isoformat(),
            "withdrawal_request_id":str(withdrawal["request_id"]) if withdrawal else None}

def _count(cur,auth,persona):
    cur.execute("SELECT count(*) AS n FROM persona_instances WHERE user_id=%s AND persona_id=%s",
                (auth.user_id,persona))
    return cur.fetchone()["n"]

def read_publish_grant(connection,authority):
    require_idle(connection)
    _authority(authority)
    with connection.transaction(),connection.cursor(row_factory=dict_row) as cur:
        cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        _timeouts(cur)
        persona=_scope(cur,authority)
        return {"type":"publish_grant",**_base(authority,persona),
                "target":_target(cur,authority,persona),"affected_instance_count":_count(cur,authority,persona)}

def preview_publish_grant(connection,authority,change):
    change=_validate(authority,change)
    value=read_publish_grant(connection,authority)
    if value["persona_id"]!=str(change.persona_id):
        raise PermissionDenied("publisher definition outside scope")
    target=value["target"]
    return {**value,"type":"publish_grant_preview","change":change.model_dump(mode="json"),
            "approval_sha256":_digest(authority,change),
            "expected_version_matches":target["version"]==change.expected_version
                and target["grant_id"]==str(change.grant_id),
            "eligible":target["status"]=="ACTIVE"}

def _prior(cur,auth,request_id):
    cur.execute("SELECT * FROM procedure_publish_grant_withdrawals WHERE user_id=%s AND request_id=%s",
                (auth.user_id,request_id))
    row=cur.fetchone()
    if row is not None and (row["audit_instance_id"],row["principal_id"])!=(auth.instance_id,auth.principal_id):
        raise PermissionDenied("publishing withdrawal receipt unavailable")
    return row

def _receipt(row,auth,*,replayed):
    return {"type":"publish_grant_receipt",**_base(auth,row["persona_id"]),
            "request_id":str(row["request_id"]),"grant_id":str(row["grant_id"]),
            "approval_sha256":row["approval_sha256"],"event_id":str(row["event_id"]),
            "result_version":2,"result_status":"WITHDRAWN","replayed":replayed}

def read_publish_grant_receipt(connection,authority,request_id):
    require_idle(connection)
    _authority(authority)
    if type(request_id) is not UUID:
        raise ValueError("invalid withdrawal request")
    with connection.transaction(),connection.cursor(row_factory=dict_row) as cur:
        _timeouts(cur)
        persona=_scope(cur,authority)
        row=_prior(cur,authority,request_id)
        if row is None or row["persona_id"]!=persona:
            raise PermissionDenied("publishing withdrawal receipt unavailable")
        return _receipt(row,authority,replayed=False)

def apply_publish_grant_withdrawal(connection,authority,change,*,confirmed_sha256):
    require_idle(connection)
    change=_validate(authority,change)
    digest=_digest(authority,change)
    if type(confirmed_sha256) is not str or len(confirmed_sha256)!=64 or not confirmed_sha256.isascii() or not hmac.compare_digest(digest,confirmed_sha256):
        raise PermissionDenied("exact publishing withdrawal confirmation required")
    try:
        with connection.transaction(),connection.cursor(row_factory=dict_row) as cur:
            _timeouts(cur)
            persona=_scope(cur,authority)
            if persona!=change.persona_id:
                raise PermissionDenied("publisher definition outside scope")
            # Same row locked SHARE by publication. No selection/template lock
            # after this grant lock; publication and withdrawal serialize.
            target=_target(cur,authority,persona,lock=True)
            prior=_prior(cur,authority,change.request_id)
            if prior is not None:
                if prior["approval_sha256"]!=digest:
                    raise IdempotencyConflict("publishing withdrawal request reused")
                return _receipt(prior,authority,replayed=True)
            if (target["status"]!="ACTIVE" or target["version"]!=change.expected_version
                    or target["grant_id"]!=str(change.grant_id)):
                raise VersionConflict("publishing grant changed or inactive")
            cur.execute("""UPDATE procedure_publish_grants SET active=false
                           WHERE user_id=%s AND persona_id=%s AND grant_id=%s AND active""",
                        (authority.user_id,persona,change.grant_id))
            if cur.rowcount!=1:
                raise VersionConflict("publishing grant changed")
            event=_publish(cur,TrustedPlatformActor(user_id=authority.user_id,
                source_id="publish-grant.operator:"+str(authority.principal_id)),
                authority.instance_id,"procedure.publish_grant.withdrawn.v1",
                {"persona_id":str(persona),"grant_id":str(change.grant_id),
                 "request_id":str(change.request_id),"principal_id":str(authority.principal_id),
                 "approval_sha256":digest,"previous_version":1,"result_version":2,
                 "execution_authorized":False},change.request_id,trust_level="TRUSTED_PLATFORM")
            cur.execute("""INSERT INTO procedure_publish_grant_withdrawals(user_id,persona_id,grant_id,
                           audit_instance_id,principal_id,request_id,approval_sha256,event_id)
                           VALUES(%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *""",
                        (authority.user_id,persona,change.grant_id,authority.instance_id,
                         authority.principal_id,change.request_id,digest,event))
            return _receipt(cur.fetchone(),authority,replayed=False)
    except UniqueViolation as exc:
        raise IdempotencyConflict("publishing withdrawal request already committed") from exc
    except (LockNotAvailable,DeadlockDetected,QueryCanceled) as exc:
        raise VersionConflict("publishing withdrawal contention; reload") from exc
