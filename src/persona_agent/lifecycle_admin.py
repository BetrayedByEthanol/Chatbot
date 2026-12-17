"""Authenticated lifecycle approval boundary. Selection remains Lifecycle-owned.

An inactive source bearer may read its exact receipt (or replay an already
committed approval), never list personas, act, or recover the successor secret.
"""
import hashlib
import hmac
import json
from uuid import uuid4

from psycopg.rows import dict_row
from psycopg.errors import LockNotAvailable,DeadlockDetected,QueryCanceled

from .application_auth import ApplicationIdentity,_digest,check_application_actor,_issue_selection_successor
from .lifecycle import _apply_application_transition,InvalidLifecycleTransition,StalePresence
from .lifecycle_admin_contracts import REQUEST,LifecycleChange
from .operation_contracts import require_idle
from .runtime import PermissionDenied,StaleSelection,VersionConflict,IdempotencyConflict


def _fingerprint(identity,request_id,change):
    value={"domain":"application.lifecycle.v1","session_id":str(identity.session_id),
           "user_id":str(identity.user_id),"instance_id":str(identity.instance_id),
           "conversation_id":str(identity.conversation_id),"generation":identity.generation,
           "request_id":str(request_id),"change":change.model_dump(mode="json")}
    return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(",",":")).encode()).hexdigest()


def _identity(cur,token):
    cur.execute("""SELECT session_id,user_id,instance_id,conversation_id,selection_generation,lifecycle_only
                   FROM application_sessions WHERE token_sha256=%s""",(_digest(token),))
    row=cur.fetchone()
    if row is None:
        raise PermissionDenied("invalid application credential")
    return ApplicationIdentity(row["session_id"],row["user_id"],row["instance_id"],
                               row["conversation_id"],row["selection_generation"],row["lifecycle_only"])


def _selection(cur,identity,*,write=False):
    lock="UPDATE" if write else "SHARE"
    cur.execute(f"""SELECT instance_id,generation,mode,presence_revision,background_epoch
                    FROM persona_selection WHERE user_id=%s AND instance_id=%s
                    AND generation=%s FOR {lock}""",(identity.user_id,identity.instance_id,identity.generation))
    return cur.fetchone()


def _live(cur,identity):
    check_application_actor(cur,identity.actor,identity.instance_id,identity.generation,
                            identity.conversation_id,allow_lifecycle_only=True)


def _selected(identity,current):
    if (current is None or current["instance_id"]!=identity.instance_id or
            current["generation"]!=identity.generation or current["mode"] not in ("FOREGROUND","BACKGROUND")):
        raise StaleSelection("lifecycle requires the selected session generation")


def authenticate_lifecycle_session(connection,token):
    """Check selected scope and live lifecycle authority without a running IPC server."""
    require_idle(connection)
    with connection.transaction():
        with connection.cursor(row_factory=dict_row) as cur:
            identity=_identity(cur,token)
            current=_selection(cur,identity)
            _live(cur,identity)
            _selected(identity,current)
            return identity


def _validate(cur,identity,current,change):
    _selected(identity,current)
    if identity.lifecycle_only and change.action=="SWITCH":
        raise PermissionDenied("lifecycle recovery cannot switch persona")
    if (change.expected_generation!=identity.generation or
            change.expected_presence_revision!=current["presence_revision"] or
            change.expected_mode!=current["mode"]):
        raise VersionConflict("lifecycle state changed")
    cur.execute("SELECT label FROM persona_instances WHERE user_id=%s AND id=%s",
                (identity.user_id,change.target_instance_id))
    target=cur.fetchone()
    if target is None:
        raise PermissionDenied("lifecycle target unavailable")
    if (change.action=="SWITCH")!=(change.target_instance_id!=identity.instance_id):
        raise VersionConflict("invalid lifecycle target")
    if change.target_conversation_id is not None:
        cur.execute("""SELECT 1 FROM conversations WHERE conversation_id=%s
                       AND user_id=%s AND instance_id=%s""",(change.target_conversation_id,
                        identity.user_id,change.target_instance_id))
        if cur.fetchone() is None:
            raise PermissionDenied("target conversation unavailable")
    return target["label"]


def _list(cur,identity,current,request):
    _selected(identity,current)
    cur.execute("""SELECT id,label FROM persona_instances WHERE user_id=%s
                   AND (NOT %s OR id=%s)
                   AND (%s::uuid IS NULL OR id>%s) ORDER BY id LIMIT %s""",
                (identity.user_id,identity.lifecycle_only,identity.instance_id,
                 request.after_instance,request.after_instance,request.limit+1))
    rows=cur.fetchall()
    return {"type":"lifecycle_list","instance_id":str(identity.instance_id),
        "generation":identity.generation,"mode":current["mode"],
        "presence_revision":current["presence_revision"],"background_epoch":current["background_epoch"],
        "records":[{"instance_id":str(row["id"]),"label":row["label"],
                     "mode":current["mode"] if row["id"]==identity.instance_id else "INACTIVE"}
                   for row in rows[:request.limit]],
        "next_after_instance":str(rows[request.limit-1]["id"]) if len(rows)>request.limit else None,
        "execution_authorized":False}


def _pending(cur,identity,rid,*,lock=False):
    cur.execute("""SELECT * FROM application_lifecycle_approvals
                   WHERE session_id=%s AND user_id=%s AND instance_id=%s AND request_id=%s"""+
                   (" FOR UPDATE" if lock else ""),
                (identity.session_id,identity.user_id,identity.instance_id,rid))
    row=cur.fetchone()
    if row is None:
        raise PermissionDenied("lifecycle approval unavailable")
    return row


def _change(row):
    return LifecycleChange(action=row["action"],target_instance_id=row["target_instance_id"],
        target_conversation_id=row["target_conversation_id"],expected_generation=row["selection_generation"],
        expected_presence_revision=row["expected_presence_revision"],expected_mode=row["expected_mode"])


def _receipt(row,*,replayed=False):
    """Historical outcome only: do not disclose the current selected scope."""
    value={"type":"lifecycle_receipt","request_id":str(row["request_id"]),
           "change":_change(row).model_dump(mode="json"),
           "source_instance_id":str(row["instance_id"]),"source_generation":row["selection_generation"],
           "status":"COMMITTED" if row["approved_at"] is not None else "PENDING",
           "expires_at":row["expires_at"].isoformat(),"execution_authorized":False,
           "replayed":replayed}
    if row["approved_at"] is not None:
        value.update(event_id=str(row["event_id"]),approved_at=row["approved_at"].isoformat(),
            instance_id=str(row["target_instance_id"]),generation=row["result_generation"],
            mode=row["result_mode"],presence_revision=row["result_presence_revision"],
            background_epoch=row["result_background_epoch"],
            reconnect_required=row["action"]=="SWITCH")
        if row["successor_session_id"] is not None:
            value.update(successor_session_id=str(row["successor_session_id"]),
                successor_conversation_id=str(row["successor_conversation_id"]),
                successor_expires_at=row["successor_expires_at"].isoformat(),
                credential_delivery="ISSUED_ONCE_NOT_RETRIEVABLE")
    return value


def _preview(cur,identity,current,request):
    label=_validate(cur,identity,current,request.change)
    change=request.change
    digest=_fingerprint(identity,request.request_id,change)
    cur.execute("""WITH stamp AS (SELECT clock_timestamp() AS ts)
                   INSERT INTO application_lifecycle_approvals(session_id,request_id,user_id,instance_id,
                       conversation_id,selection_generation,action,target_instance_id,target_conversation_id,
                       expected_presence_revision,expected_mode,approval_sha256,created_at,expires_at)
                   SELECT %s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,ts,least(ts+interval '15 minutes',s.expires_at)
                   FROM stamp CROSS JOIN application_sessions s
                   WHERE s.session_id=%s AND s.expires_at>ts
                   ON CONFLICT(session_id,request_id) DO NOTHING""",
                (identity.session_id,request.request_id,identity.user_id,identity.instance_id,
                 identity.conversation_id,identity.generation,change.action,change.target_instance_id,
                 change.target_conversation_id,change.expected_presence_revision,change.expected_mode,
                 digest,identity.session_id))
    row=_pending(cur,identity,request.request_id,lock=True)
    if not hmac.compare_digest(row["approval_sha256"],digest):
        raise IdempotencyConflict("lifecycle request reused")
    if row["approved_at"] is not None:
        return _receipt(row,replayed=True)
    cur.execute("SELECT clock_timestamp() AS now")
    if row["expires_at"]<=cur.fetchone()["now"]:
        raise PermissionDenied("lifecycle preview expired")
    _live(cur,identity)
    return {"type":"lifecycle_preview","status":"PENDING","request_id":str(request.request_id),
            "instance_id":str(identity.instance_id),"generation":identity.generation,
            "change":change.model_dump(mode="json"),"target_label":label,
            "approval_sha256":digest,"expires_at":row["expires_at"].isoformat(),
            "owner_validation":"PENDING_APPROVAL","execution_authorized":False,
            "credential_delivery":"NEW_BEARER_ONCE" if change.action=="SWITCH" else "UNCHANGED"}


def _checked_change(identity,row,request):
    if not hmac.compare_digest(row["approval_sha256"],request.approval_sha256):
        raise PermissionDenied("exact lifecycle approval required")
    change=_change(row)
    if not hmac.compare_digest(row["approval_sha256"],_fingerprint(identity,request.request_id,change)):
        raise PermissionDenied("lifecycle approval content mismatch")
    return change


def _approve(cur,identity,current,request):
    row=_pending(cur,identity,request.request_id,lock=True)
    change=_checked_change(identity,row,request)
    if row["approved_at"] is not None:
        return _receipt(row,replayed=True)
    _validate(cur,identity,current,change)
    cur.execute("SELECT clock_timestamp() AS now")
    if row["expires_at"]<=cur.fetchone()["now"]:
        raise PermissionDenied("lifecycle preview expired")
    result=_apply_application_transition(cur,identity,change,request.request_id,row["approval_sha256"])
    successor=None
    if change.action=="SWITCH":
        successor=_issue_selection_successor(cur,identity,result,change.target_conversation_id)
    _live(cur,identity)
    cur.execute("""UPDATE application_lifecycle_approvals SET approved_at=clock_timestamp(),
                   event_id=%s,result_generation=%s,result_mode=%s,result_presence_revision=%s,
                   result_background_epoch=%s,successor_session_id=%s,successor_conversation_id=%s,
                   successor_expires_at=%s WHERE session_id=%s AND request_id=%s
                   AND approved_at IS NULL AND expires_at>clock_timestamp() RETURNING *""",
                (result.event_id,result.generation,result.mode.value,result.presence_revision,
                 result.background_epoch,successor.session_id if successor else None,
                 successor.conversation_id if successor else None,successor.expires_at if successor else None,
                 identity.session_id,request.request_id))
    row=cur.fetchone()
    if row is None:
        raise PermissionDenied("lifecycle approval expired")
    receipt=_receipt(row)
    if successor is not None:
        # Returned only by the transaction which created the credential.
        # Receipt/replay never returns or reconstructs the raw bearer.
        receipt["successor_credential"]={"token":successor.token,"session_id":str(successor.session_id),
            "conversation_id":str(successor.conversation_id),"expires_at":successor.expires_at.isoformat()}
    return receipt


def _audit_denial(connection,identity,request,reason):
    # Best-effort attribution, never mask the original rejection, and no
    # diagnostic exception text, approval digest, target content or bearer.
    try:
        with connection.transaction():
            with connection.cursor() as cur:
                cur.execute("SET LOCAL lock_timeout='500ms'")
                cur.execute("SET LOCAL statement_timeout='1000ms'")
                cur.execute("""INSERT INTO application_lifecycle_denials(denial_id,session_id,user_id,
                               instance_id,conversation_id,selection_generation,action,request_id,reason)
                               VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                            (uuid4(),identity.session_id,identity.user_id,identity.instance_id,
                             identity.conversation_id,identity.generation,request.action,
                             getattr(request,"request_id",None),reason))
    except Exception:
        pass


def handle_lifecycle(connection,token,request):
    require_idle(connection)
    request=REQUEST.validate_json(request.model_dump_json())
    identity=None
    verified=False
    try:
        with connection.transaction():
            with connection.cursor(row_factory=dict_row) as cur:
                cur.execute("SET LOCAL lock_timeout='2s'")
                cur.execute("SET LOCAL statement_timeout='5s'")
                identity=_identity(cur,token)
                # A nonlocking historical read can distinguish a committed
                # replay from a new mutation. Committed replays never lock
                # the user's current selection (which may be another persona).
                if request.action=="lifecycle_approve":
                    cur.execute("""SELECT * FROM application_lifecycle_approvals
                                   WHERE session_id=%s AND user_id=%s AND instance_id=%s AND request_id=%s""",
                                (identity.session_id,identity.user_id,identity.instance_id,request.request_id))
                    prior=cur.fetchone()
                    if prior is not None and prior["approved_at"] is not None:
                        _live(cur,identity)
                        verified=True
                        _checked_change(identity,prior,request)
                        return _receipt(prior,replayed=True)
                # Same selection->session ordering as Conversation/Lifecycle.
                # Select only the source generation, not a different selected
                # persona. Historical receipts need only the session fence.
                current=None
                if request.action!="lifecycle_receipt":
                    current=_selection(cur,identity,write=request.action=="lifecycle_approve")
                _live(cur,identity)
                verified=True
                if request.action=="lifecycle_list":
                    result=_list(cur,identity,current,request)
                elif request.action=="lifecycle_preview":
                    result=_preview(cur,identity,current,request)
                elif request.action=="lifecycle_approve":
                    result=_approve(cur,identity,current,request)
                else:
                    row=_pending(cur,identity,request.request_id)
                    result=_receipt(row)
                    if row["approved_at"] is None:
                        cur.execute("SELECT clock_timestamp() AS now")
                        if row["expires_at"]<=cur.fetchone()["now"]:
                            result["status"]="EXPIRED"
                _live(cur,identity)
                return result
    except (PermissionDenied,StaleSelection,VersionConflict,IdempotencyConflict) as exc:
        if verified:
            _audit_denial(connection,identity,request,
                "NOT_AUTHORIZED" if isinstance(exc,(PermissionDenied,StaleSelection)) else "CONFLICT")
        raise
    except (InvalidLifecycleTransition,StalePresence,LockNotAvailable,DeadlockDetected,QueryCanceled) as exc:
        if verified:
            _audit_denial(connection,identity,request,"CONFLICT")
        raise VersionConflict("lifecycle transition unavailable") from exc
