"""Goal-owned authenticated application administration.

A pending preview is inert. Exact confirmation, selection/session fence,
Goal mutation, event/outbox and durable receipt commit together. No user
turns, strategy selection, tool grants or operations are fabricated.
"""
from dataclasses import dataclass
import hashlib
import hmac
import json
from datetime import datetime
from uuid import UUID,uuid4,uuid5,NAMESPACE_URL

from psycopg.rows import dict_row

from .admin_goal_contracts import (
    CHANGE,ADMIN_REQUEST,PreviewGoalChange,ApproveGoalChange,ReadGoalReceipt,ListAdminGoals,ReadAdminGoal,ListAdminArbitrations,
)
from .application_auth import authenticate_application
from .conversation import _selection
from .goal_state import _goal,_prepare_goal_creation,_prepare_goal_status,_publish
from .operation_contracts import require_idle
from .runtime import PermissionDenied,VersionConflict,IdempotencyConflict,StaleSelection
from .lifecycle import TrustedPlatformActor
from .workflow_evidence import lock_scope


@dataclass(frozen=True)
class _ScopedChange:
    instance_id: UUID
    change: object

    def __getattr__(self,name):
        return getattr(self.change,name)


def _digest(uid,iid,sid,generation,request_id,change):
    envelope={"version":1,"user_id":str(uid),"instance_id":str(iid),
              "session_id":str(sid),"generation":generation,
              "request_id":str(request_id),"change":change.model_dump(mode="json")}
    return hashlib.sha256(json.dumps(envelope,sort_keys=True,separators=(",",":"),
                                     allow_nan=False).encode()).hexdigest()


def _pending(cur,identity,request_id,*,lock=False):
    cur.execute("""SELECT * FROM goal_admin_approvals WHERE user_id=%s AND instance_id=%s
                   AND request_id=%s""" + (" FOR UPDATE" if lock else ""),
                (identity.user_id,identity.instance_id,request_id))
    row=cur.fetchone()
    if row is not None and (row["session_id"]!=identity.session_id
                           or row["selection_generation"]!=identity.generation):
        raise PermissionDenied("goal approval unavailable")
    return row


def _receipt(cur,identity,row,*,replayed=False):
    if row["action"]=="SET_ARBITRATION":
        change=CHANGE.validate_python(row["command"])
        aid=_arbitration_id(row["user_id"],row["instance_id"],change)
        cur.execute("""SELECT revision,event_id FROM goal_arbitrations WHERE user_id=%s
                       AND instance_id=%s AND arbitration_id=%s""",
                    (identity.user_id,identity.instance_id,aid))
        head=cur.fetchone()
        if head is None:
            raise PermissionDenied("arbitration receipt unavailable")
        _selection(cur,identity.actor,identity.instance_id,identity.generation,identity.conversation_id)
        return {"type":"goal_admin_receipt","request_id":str(row["request_id"]),
                "goal_id":str(row["goal_id"]),"other_goal_id":str(change.other_goal_id),
                "action":row["action"],"arbitration_id":str(aid),
                "arbitration_revision":row["result_version"],"current_revision":head["revision"],
                "event_id":str(row["event_id"]),"current_event_id":str(head["event_id"]),
                "approval_source":"AUTHENTICATED_APPLICATION","approved_at":row["approved_at"].isoformat(),
                "replayed":replayed,"execution_authorized":False}
    goal=_goal(cur,identity.actor,identity.instance_id,row["goal_id"],lock="SHARE")
    _selection(cur,identity.actor,identity.instance_id,identity.generation,identity.conversation_id)
    return {"type":"goal_admin_receipt","request_id":str(row["request_id"]),
            "goal_id":str(row["goal_id"]),"action":row["action"],
            "goal_version":row["result_version"],"current_version":goal["version"],
            "current_status":goal["status"],"event_id":str(row["event_id"]),
            "approval_source":"AUTHENTICATED_APPLICATION","approved_at":row["approved_at"].isoformat(),
            "replayed":replayed,"execution_authorized":False}


def _preview(cur,identity,request):
    change=CHANGE.validate_json(CHANGE.dump_json(request.change))
    uid,iid,sid=identity.user_id,identity.instance_id,identity.session_id
    digest=_digest(uid,iid,sid,identity.generation,request.request_id,change)
    # Insert first, then lock the one scoped request. Concurrent identical
    # previews converge; conflicting content can never replace a preview.
    cur.execute("""INSERT INTO goal_admin_approvals(request_id,user_id,instance_id,session_id,
                   session_conversation_id,selection_generation,goal_id,action,command,
                   approval_sha256,expires_at)
                   VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s,clock_timestamp()+interval '15 minutes')
                   ON CONFLICT(user_id,instance_id,request_id) DO NOTHING""",
                (request.request_id,uid,iid,sid,identity.conversation_id,identity.generation,
                 change.goal_id,change.action,CHANGE.dump_json(change).decode(),digest))
    row=_pending(cur,identity,request.request_id,lock=True)
    _selection(cur,identity.actor,iid,identity.generation,identity.conversation_id)
    if row["approval_sha256"]!=digest:
        raise IdempotencyConflict("goal preview request reused")
    if row["approved_at"] is not None:
        return _receipt(cur,identity,row,replayed=True)
    cur.execute("SELECT clock_timestamp() AS now")
    if cur.fetchone()["now"]>=row["expires_at"]:
        raise PermissionDenied("goal preview expired")
    return {"type":"goal_admin_preview","request_id":str(request.request_id),
            "instance_id":str(iid),"generation":identity.generation,
            "change":change.model_dump(mode="json"),"approval_sha256":digest,
            "expires_at":row["expires_at"].isoformat(),"status":"PENDING",
            "owner_validation":"PENDING_APPROVAL","execution_authorized":False}


def _approve(cur,identity,request):
    row=_pending(cur,identity,request.request_id,lock=True)
    if row is None or not hmac.compare_digest(row["approval_sha256"],request.approval_sha256):
        raise PermissionDenied("exact pending goal approval required")
    if row["approved_at"] is not None:
        return _receipt(cur,identity,row,replayed=True)
    change=CHANGE.validate_python(row["command"])
    uid,iid=identity.user_id,identity.instance_id
    if row["approval_sha256"]!=_digest(uid,iid,identity.session_id,identity.generation,
                                       request.request_id,change):
        raise PermissionDenied("goal approval content mismatch")
    cur.execute("SELECT clock_timestamp() AS now")
    approved=cur.fetchone()["now"]
    if approved>=row["expires_at"]:
        raise PermissionDenied("goal preview expired")
    cmd=_ScopedChange(iid,change)
    detail={"goal_id":str(change.goal_id),"admin_approval_id":str(request.request_id),
            "approval_sha256":row["approval_sha256"],"user_approved":True,
            "approval_source":"AUTHENTICATED_APPLICATION"}
    if change.action=="CREATE_GOAL":
        # Conversation candidates have an independent exact-delivery approval.
        cur.execute("SELECT 1 FROM goal_conversation_candidates WHERE goal_id=%s LIMIT 1",
                    (change.goal_id,))
        if cur.fetchone() is not None:
            raise PermissionDenied("conversation candidate requires its own approval")
        depth=_prepare_goal_creation(cur,identity.actor,cmd)
        detail.update(parent_goal_id=str(change.parent_goal_id) if change.parent_goal_id else None,
                      depth=depth)
        event=_publish(cur,identity.actor,iid,"goal.admin.created.v1",detail,request.request_id)
        cur.execute("""INSERT INTO goal_records(goal_id,user_id,instance_id,parent_goal_id,depth,
                       title,desired_outcome,success_criterion,horizon,target_at,evaluation_start_at,
                       evaluation_end_at,created_event_id,admin_approval_id)
                       VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                    (change.goal_id,uid,iid,change.parent_goal_id,depth,change.title.strip(),
                     change.desired_outcome.strip(),change.success_criterion.strip(),change.horizon,
                     change.target_at,change.evaluation_start_at,change.evaluation_end_at,event,
                     request.request_id))
        version=1
    elif change.action=="SET_ARBITRATION":
        from .goal_arbitration import _apply_arbitration
        result=_apply_arbitration(cur,identity.actor,cmd,request.request_id,admin_approval=row)
        event=result.event_id
        version=change.expected_revision+1
    else:
        old,version=_prepare_goal_status(cur,identity.actor,cmd)
        detail.update(old_status=old,new_status=change.new_status,version=version)
        event=_publish(cur,identity.actor,iid,"goal.admin.status.changed.v1",detail,request.request_id)
        cur.execute("""UPDATE goal_records SET status=%s,version=%s,updated_at=clock_timestamp()
                       WHERE goal_id=%s AND user_id=%s AND instance_id=%s""",
                    (change.new_status,version,change.goal_id,uid,iid))
        cur.execute("""INSERT INTO goal_status_revisions(revision_id,goal_id,user_id,instance_id,
                       goal_version,old_status,new_status,event_id,admin_approval_id)
                       VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                    (uuid4(),change.goal_id,uid,iid,version,old,change.new_status,event,request.request_id))
    # Recheck expiration after any owner lock wait. Session revocation waits
    # behind the held share lock; no model/transport is in this transaction.
    _selection(cur,identity.actor,iid,identity.generation,identity.conversation_id)
    cur.execute("""UPDATE goal_admin_approvals SET approved_at=clock_timestamp(),
                   result_version=%s,event_id=%s WHERE user_id=%s AND instance_id=%s
                   AND request_id=%s AND approved_at IS NULL AND expires_at>clock_timestamp()
                   RETURNING *""",(version,event,uid,iid,request.request_id))
    final=cur.fetchone()
    if final is None:
        raise PermissionDenied("goal preview expired")
    return _receipt(cur,identity,final)


def _arbitration_id(uid,iid,change):
    left,right=sorted((change.goal_id,change.other_goal_id))
    return uuid5(NAMESPACE_URL,f"persona-agent/goal-arbitration/{uid}/{iid}/{left}/{right}/{change.conflict_kind}")


def admin_arbitration_current(cur,head,event):
    """Verify exact committed user decision, independent of session lifetime."""
    aid=head["admin_approval_id"]
    cur.execute("""SELECT * FROM goal_admin_approvals WHERE user_id=%s AND instance_id=%s
                   AND request_id=%s AND event_id=%s AND approved_at IS NOT NULL""",
                (head["user_id"],head["instance_id"],aid,head["event_id"]))
    row=cur.fetchone()
    if row is None or row["action"]!="SET_ARBITRATION":
        return False
    try:
        change=CHANGE.validate_python(row["command"])
        if change.action!="SET_ARBITRATION" or change.goal_id!=row["goal_id"]:
            return False
        digest=_digest(row["user_id"],row["instance_id"],row["session_id"],
                       row["selection_generation"],aid,change)
        left,right=sorted((change.goal_id,change.other_goal_id))
        versions={change.goal_id:change.expected_goal_version,
                  change.other_goal_id:change.expected_other_goal_version}
        p=event["payload"]
        expected={"arbitration_id":str(head["arbitration_id"]),"goal_id":str(left),
                  "other_goal_id":str(right),"conflict_kind":change.conflict_kind,
                  "decision":change.decision,"preferred_goal_id":str(change.preferred_goal_id)
                  if change.preferred_goal_id else None,"revision":change.expected_revision+1,
                  "goal_version":versions[left],"other_goal_version":versions[right],
                  "admin_approval_id":str(aid),"approval_sha256":digest,
                  "approval_source":"AUTHENTICATED_APPLICATION","exclusive":False,
                  "dispatch_authorized":False}
        expiry=datetime.fromisoformat(p["expires_at"]) if p.get("expires_at") else None
        return (event["source_id"]==f"application-session:{row['session_id']}"
                and event["event_type"]=="goal.arbitration.recorded.v1"
                and event["trust_level"]=="AUTHENTICATED_USER"
                and digest==row["approval_sha256"]
                and head["arbitration_id"]==_arbitration_id(row["user_id"],row["instance_id"],change)
                and (head["goal_id"],head["other_goal_id"])==(left,right)
                and head["goal_version"]==versions[left] and head["other_goal_version"]==versions[right]
                and head["revision"]==row["result_version"]==change.expected_revision+1
                and all(head[k]==getattr(change,k) for k in ("conflict_kind","decision","preferred_goal_id","expires_at"))
                and expiry==head["expires_at"]
                and all(p.get(k)==v for k,v in expected.items()))
    except (ValueError,TypeError,KeyError,AttributeError):
        return False


def admin_origin_current(cur,goal):
    """Validate persisted exact creation, not the lifetime of the old session.

    Session expiration/revocation prevents future approvals, not erasure of
    an already committed user objective. Old conversational evidence still
    uses its independent source-currentness gates.
    """
    aid=goal.get("admin_approval_id")
    if aid is None or goal["creation_authority"]!="USER_APPROVED":
        return False
    cur.execute("""SELECT a.*,e.event_type,e.trust_level,e.source_id,e.payload
                   FROM goal_admin_approvals a JOIN events e ON e.event_id=a.event_id
                   AND e.user_id=a.user_id AND e.instance_id=a.instance_id
                   WHERE a.user_id=%s AND a.instance_id=%s AND a.request_id=%s
                   AND a.event_id=%s AND a.approved_at IS NOT NULL""",
                (goal["user_id"],goal["instance_id"],aid,goal["created_event_id"]))
    row=cur.fetchone()
    if (row is None or row["action"]!="CREATE_GOAL" or row["goal_id"]!=goal["goal_id"]
            or row["result_version"]!=1 or row["event_type"]!="goal.admin.created.v1"
            or row["trust_level"]!="AUTHENTICATED_USER"
            or row["source_id"]!=f"application-session:{row['session_id']}"):
        return False
    try:
        change=CHANGE.validate_python(row["command"])
        digest=_digest(row["user_id"],row["instance_id"],row["session_id"],
                       row["selection_generation"],aid,change)
        p=row["payload"]
        return (change.action=="CREATE_GOAL" and change.goal_id==goal["goal_id"]
            and change.parent_goal_id==goal["parent_goal_id"]
            and digest==row["approval_sha256"]==p.get("approval_sha256")
            and p.get("goal_id")==str(goal["goal_id"]) and p.get("admin_approval_id")==str(aid)
            and p.get("user_approved") is True and p.get("approval_source")=="AUTHENTICATED_APPLICATION"
            and p.get("depth")==goal["depth"]
            and p.get("parent_goal_id")== (str(goal["parent_goal_id"]) if goal["parent_goal_id"] else None)
            and all(getattr(change,k).strip()==goal[k] for k in ("title","desired_outcome","success_criterion"))
            and all(getattr(change,k)==goal[k] for k in ("horizon","target_at","evaluation_start_at","evaluation_end_at")))
    except (ValueError,TypeError,KeyError,AttributeError):
        return False


def _public_goal(cur,identity,row):
    from .goal_outcome import _goal_source_current
    keys=("goal_id","parent_goal_id","depth","title","desired_outcome","success_criterion",
          "horizon","target_at","evaluation_start_at","evaluation_end_at","status","version","creation_authority")
    data={k:(str(row[k]) if k.endswith("_id") and row[k] is not None else
             row[k].isoformat() if k.endswith("_at") and row[k] is not None else row[k]) for k in keys}
    if row["creation_authority"]=="USER_APPROVED":
        current=_goal_source_current(cur,row)
    else:
        from .goal_alignment import goal_alignment
        current=goal_alignment(cur,identity.user_id,identity.instance_id,row["goal_id"])[0]=="ELIGIBLE"
    data.update(origin="AUTHENTICATED_APPLICATION" if row.get("admin_approval_id") else
                "DELEGATED_FROM_APPLICATION" if row.get("inherited_admin_approval_id") else "CONVERSATION_OR_DELEGATED",
                origin_current=current,execution_authorized=False)
    if not current:
        for key in ("title","desired_outcome","success_criterion"):
            data[key]=None
    return data


def handle_goal_admin(connection,token,request):
    require_idle(connection)
    if type(request) not in (PreviewGoalChange,ApproveGoalChange,ReadGoalReceipt,ListAdminGoals,ReadAdminGoal,ListAdminArbitrations):
        raise PermissionDenied("unsupported goal administration request")
    request=ADMIN_REQUEST.validate_json(request.model_dump_json())
    identity=authenticate_application(connection,token)
    try:
        return _handle_authenticated(connection,identity,request)
    except (PermissionDenied,StaleSelection,VersionConflict,IdempotencyConflict) as exc:
        # Owner failure has rolled back before the minimal audit is written.
        # The identity was authenticated at ingress, not claimed by the input.
        reason={PermissionDenied:"NOT_AUTHORIZED",StaleSelection:"STALE_SELECTION",
                VersionConflict:"VERSION_CONFLICT",IdempotencyConflict:"IDEMPOTENCY_CONFLICT"}
        code=next((v for cls,v in reason.items() if isinstance(exc,cls)),"NOT_AUTHORIZED")
        with connection.transaction(),connection.cursor() as cur:
            cur.execute("""INSERT INTO goal_admin_denials(denial_id,user_id,instance_id,session_id,
                           session_conversation_id,selection_generation,action,request_id,reason)
                           VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                        (uuid4(),identity.user_id,identity.instance_id,identity.session_id,
                         identity.conversation_id,identity.generation,request.action,
                         getattr(request,"request_id",None),code))
        raise


def _handle_authenticated(connection,identity,request):
    with connection.transaction(),connection.cursor(row_factory=dict_row) as cur:
        _selection(cur,identity.actor,identity.instance_id,identity.generation,identity.conversation_id)
        if request.action=="goal_admin_preview":
            return _preview(cur,identity,request)
        if request.action=="goal_admin_approve":
            return _approve(cur,identity,request)
        if request.action=="goal_admin_receipt":
            row=_pending(cur,identity,request.request_id)
            if row is None:
                raise PermissionDenied("goal receipt unavailable")
            if row["approved_at"] is None:
                cur.execute("SELECT clock_timestamp() AS now")
                status="EXPIRED" if cur.fetchone()["now"]>=row["expires_at"] else "PENDING"
                return {"type":"goal_admin_receipt","request_id":str(request.request_id),
                        "status":status,"execution_authorized":False}
            return _receipt(cur,identity,row)
        if request.action=="goal_admin_arbitrations":
            from .goal_arbitration import _read_arbitrations
            result=_read_arbitrations(cur,identity.actor,identity.instance_id,
                                      resolved_limit=request.resolved_limit)
            _selection(cur,identity.actor,identity.instance_id,identity.generation,identity.conversation_id)
            return {"type":"goal_admin_arbitrations",**result.model_dump(mode="json")}
        if request.action=="goal_admin_read":
            row=_goal(cur,identity.actor,identity.instance_id,request.goal_id,lock="SHARE")
            lock_scope(cur,identity.user_id,identity.instance_id)
            result=_public_goal(cur,identity,row)
            cur.execute("""SELECT evidence_id,evidence_kind,epistemic_status,source_turn_id,
                           source_quote,goal_version,recorded_at,source_conversation_id
                           FROM goal_evidence WHERE user_id=%s AND instance_id=%s AND goal_id=%s
                           ORDER BY recorded_at DESC,evidence_id DESC LIMIT 51""",
                        (identity.user_id,identity.instance_id,request.goal_id))
            rows=cur.fetchall()
            evidence=[]
            for e in rows[:50]:
                cur.execute("SELECT goal_evidence_current(%s,%s,%s,ARRAY[%s]::uuid[]) AS current",
                            (identity.user_id,identity.instance_id,request.goal_id,e["evidence_id"]))
                current=bool(cur.fetchone()["current"])
                evidence.append({"evidence_id":str(e["evidence_id"]),"kind":e["evidence_kind"],
                    "epistemic_status":e["epistemic_status"],"source_turn_id":str(e["source_turn_id"]),
                    "source_quote":e["source_quote"] if current else None,"current":current,
                    "goal_version":e["goal_version"],"recorded_at":e["recorded_at"].isoformat()})
            _selection(cur,identity.actor,identity.instance_id,identity.generation,identity.conversation_id)
            return {"type":"goal_admin_detail","goal":result,"evidence":evidence,"truncated":len(rows)>50}
        if request.action=="goal_admin_list":
            cur.execute("""SELECT * FROM goal_records WHERE user_id=%s AND instance_id=%s
                           ORDER BY depth,created_at,goal_id LIMIT %s""",
                        (identity.user_id,identity.instance_id,request.limit+1))
            rows=cur.fetchall()
            lock_scope(cur,identity.user_id,identity.instance_id)
            records=[_public_goal(cur,identity,r) for r in rows[:request.limit]]
            _selection(cur,identity.actor,identity.instance_id,identity.generation,identity.conversation_id)
            return {"type":"goal_admin_list","records":records,
                    "truncated":len(rows)>request.limit,"execution_authorized":False}
        raise PermissionDenied("unsupported goal administration request")


def purge_expired_goal_previews(connection,actor,instance_id,*,limit=100):
    """Explicit trusted local maintenance, never selected persona execution.

    No pending row is removed while its session can still authorize a replay.
    Committed provenance is retained. SKIP LOCKED avoids blocking an approval.
    """
    require_idle(connection)
    if type(actor) is not TrustedPlatformActor or actor.source_id!="goal.admin.maintenance":
        raise PermissionDenied("goal preview maintenance requires trusted operator")
    if type(instance_id) is not UUID or type(limit) is not int or not 1<=limit<=100:
        raise ValueError("invalid goal preview maintenance bound")
    with connection.transaction(),connection.cursor(row_factory=dict_row) as cur:
        cur.execute("SELECT 1 FROM persona_instances WHERE user_id=%s AND id=%s",
                    (actor.user_id,instance_id))
        if cur.fetchone() is None:
            raise PermissionDenied("goal preview maintenance scope unavailable")
        cur.execute("""WITH expired AS (
                       SELECT a.user_id,a.instance_id,a.request_id
                       FROM goal_admin_approvals a JOIN application_sessions s
                         ON s.session_id=a.session_id
                       WHERE a.user_id=%s AND a.instance_id=%s AND a.approved_at IS NULL
                         AND a.expires_at<=clock_timestamp()
                         AND (s.revoked_at IS NOT NULL OR s.expires_at<=clock_timestamp())
                       ORDER BY a.expires_at,a.request_id LIMIT %s FOR UPDATE OF a SKIP LOCKED
                   ) DELETE FROM goal_admin_approvals a USING expired e
                   WHERE (a.user_id,a.instance_id,a.request_id)=(e.user_id,e.instance_id,e.request_id)
                   RETURNING a.request_id""",(actor.user_id,instance_id,limit))
        return len(cur.fetchall())
