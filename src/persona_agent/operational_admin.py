"""Authenticated, exact cancellation and scoped operational metadata.

No general worker or scheduler authority. The session is server-resolved;
the Task and Operation owners alone perform their established transitions.
"""
import hashlib
import hmac
import json
from datetime import datetime
from uuid import UUID,uuid4

from psycopg.errors import LockNotAvailable,DeadlockDetected,QueryCanceled
from psycopg.rows import dict_row

from .application_auth import authenticate_application
from .conversation import _selection
from .lifecycle import TrustedPlatformActor
from .operational_admin_contracts import (
    CHANGE,REQUEST,PreviewOperationalChange,ApproveOperationalChange,
    ReadOperationalReceipt,ReadOperationalHealth,ReadOperationalTarget,
)
from .operation_contracts import require_idle,InvalidOperation,StaleOperation
from .operation_control import _cancel_operation_in_transaction,_resume_suspended_in_transaction
from .capability_policy import MANAGED_CAPABILITIES,capability_name,policy_view,set_capability_in_transaction
from .runtime import PermissionDenied,StaleSelection,VersionConflict,IdempotencyConflict
from .task_state import _cancel_task_in_transaction
from .tool_contracts import CAPABILITIES
from .private_admin import PRIVATE_ACTIONS,PRIVATE_KINDS,private_target,validate_private_preview,apply_private_change

_OPERATION_COLUMNS="""operation_id,task_id,operation_type,status,version,origin,execution_policy,
    priority_class,selection_generation,background_epoch,claim_generation,attempt_count,max_attempts,capability_policy_revision,underlying_capability_revision,
    eligible_at,deadline,claimed_at,lease_until,effect_class,effect_status,
    checkpoint_ref IS NOT NULL AS has_checkpoint,result_ref IS NOT NULL AS has_result,
    last_error IS NOT NULL AS has_error,created_at,updated_at"""
_TASK_COLUMNS="""task_id,goal_id,status,version,executor,suspended,exclusive_only,deadline,updated_at"""
_GRANT_SELECT="""SELECT a.operation_id AS target_id,a.run_id,a.task_id,a.step_id,a.capability,
                       a.selection_generation,a.approved_background_epoch,a.state AS status,
                       CASE WHEN a.state='AUTHORIZED' THEN 1 ELSE 2 END AS version,
                       o.status AS operation_status,w.request_id AS withdrawal_request_id
                       FROM procedure_agent_operation_authorizations a
                       LEFT JOIN operations o ON o.operation_id=a.operation_id
                           AND o.user_id=a.user_id AND o.instance_id=a.instance_id
                       LEFT JOIN procedure_admin_grant_withdrawals w ON w.operation_id=a.operation_id
                           AND w.user_id=a.user_id AND w.instance_id=a.instance_id
                       WHERE a.user_id=%s AND a.instance_id=%s"""


def _public(row):
    return {k:str(v) if isinstance(v,UUID) else v.isoformat() if isinstance(v,datetime) else v
            for k,v in row.items()}


def _scope(identity):
    return identity.user_id,identity.instance_id


def _fence(cur,identity):
    _selection(cur,identity.actor,identity.instance_id,identity.generation,identity.conversation_id)


def _digest(identity,request_id,change):
    envelope={"domain":"operational-admin.v1","user_id":str(identity.user_id),
              "instance_id":str(identity.instance_id),"session_id":str(identity.session_id),
              "generation":identity.generation,"request_id":str(request_id),
              "change":change.model_dump(mode="json")}
    return hashlib.sha256(json.dumps(envelope,sort_keys=True,separators=(",",":"),
                                     allow_nan=False).encode()).hexdigest()


def _target(cur,identity,kind,target_id):
    # Fixed projections; never serialize private action descriptions, input,
    # worker identity, result/error/checkpoint content, or authorization secrets.
    if kind in PRIVATE_KINDS:
        return private_target(cur,identity,kind,target_id)
    if kind=="CAPABILITY":
        return policy_view(cur,*_scope(identity),capability_name(target_id))
    if kind=="PERSONA":
        cur.execute("""SELECT id AS target_id,label,version,'CONFIGURED' AS status
                       FROM persona_instances WHERE user_id=%s AND id=%s AND id=%s""",
                    (identity.user_id,identity.instance_id,target_id))
        row=cur.fetchone()
        if row is None:
            raise PermissionDenied("persona configuration unavailable")
        return row
    if kind in ("RESEARCH_GRANT","SYNTHESIS_GRANT"):
        from .research_grant_admin import research_grant_target
        return research_grant_target(cur,*_scope(identity),kind,target_id)
    if kind=="PROCEDURE_GRANT":
        cur.execute(_GRANT_SELECT+" AND a.operation_id=%s",(*_scope(identity),target_id))
        row=cur.fetchone()
        if row is None:
            raise PermissionDenied("procedure grant unavailable")
        return row
    table,columns,key=(("goal_tasks",_TASK_COLUMNS,"task_id") if kind=="TASK"
                       else ("operations",_OPERATION_COLUMNS,"operation_id"))
    cur.execute(f"""SELECT {columns} FROM {table}
                    WHERE user_id=%s AND instance_id=%s AND {key}=%s""",
                (*_scope(identity),target_id))
    row=cur.fetchone()
    if row is None:
        raise PermissionDenied("operational target unavailable")
    return row


def _kind(action):
    if action in PRIVATE_ACTIONS:
        return PRIVATE_ACTIONS[action]
    if action=="RENAME_PERSONA":
        return "PERSONA"
    if action in ("REVOKE_RESEARCH_GRANT","REVOKE_SYNTHESIS_GRANT"):
        return action.removeprefix("REVOKE_")
    if action=="REVOKE_PROCEDURE_GRANT":
        return "PROCEDURE_GRANT"
    return ("TASK" if action=="CANCEL_TASK" else "CAPABILITY"
            if action in ("ENABLE_CAPABILITY","DISABLE_CAPABILITY") else "OPERATION")


def _pending(cur,identity,request_id,*,lock=False):
    cur.execute("""SELECT * FROM operational_admin_approvals
                   WHERE user_id=%s AND instance_id=%s AND request_id=%s"""
                + (" FOR UPDATE" if lock else ""),(*_scope(identity),request_id))
    row=cur.fetchone()
    if row is None or row["session_id"]!=identity.session_id or row["selection_generation"]!=identity.generation:
        raise PermissionDenied("operational approval unavailable")
    return row


def _receipt(cur,identity,row,*,replayed=False):
    target=_target(cur,identity,_kind(row["action"]),row["target_id"])
    _fence(cur,identity)
    return {"type":"operational_admin_receipt","request_id":str(row["request_id"]),
            "action":row["action"],"target_id":str(row["target_id"]),
            "result_version":row["result_version"],"result_status":row["result_status"],
            "current_version":target["version"],"current_status":target["status"],
            "event_id":str(row["event_id"]),"approved_at":row["approved_at"].isoformat(),
            "approval_source":"AUTHENTICATED_APPLICATION","replayed":replayed,
            "execution_authorized":False,
            "operation_stop_confirmed":row["action"]=="CANCEL_OPERATION" and target["status"]=="CANCELLED",
            **({"propagation":"OWNER_COMMITTED; derived eligibility rechecked on read; no physical erasure",
                "erasure_confirmed":False,
                "erasure_status":target.get("erasure_status"),
                "erasure_requested_version":target.get("erasure_requested_version"),
                "erasure_review_revision":target.get("erasure_review_revision"),
                "erasure_review_blocker":target.get("erasure_review_blocker")}
                if row["action"] in PRIVATE_ACTIONS else {})}


def _preview(cur,identity,request):
    change=request.change
    target=_target(cur,identity,_kind(change.action),change.target_id)
    if change.action in PRIVATE_ACTIONS:
        validate_private_preview(cur,identity,change)
    digest=_digest(identity,request.request_id,change)
    cur.execute("""INSERT INTO operational_admin_approvals(user_id,instance_id,request_id,session_id,
                   session_conversation_id,selection_generation,action,target_id,expected_version,
                   approval_sha256,evidence_turn_id,new_label,expires_at)
                   VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,clock_timestamp()+interval '15 minutes')
                   ON CONFLICT(user_id,instance_id,request_id) DO NOTHING""",
                (*_scope(identity),request.request_id,identity.session_id,identity.conversation_id,
                 identity.generation,change.action,change.target_id,change.expected_version,digest,
                 getattr(change,"evidence_turn_id",None),getattr(change,"new_label",None)))
    row=_pending(cur,identity,request.request_id,lock=True)
    if row["approval_sha256"]!=digest:
        raise IdempotencyConflict("operational preview request reused")
    if row["approved_at"] is not None:
        return _receipt(cur,identity,row,replayed=True)
    cur.execute("SELECT clock_timestamp() AS now")
    if cur.fetchone()["now"]>=row["expires_at"]:
        raise PermissionDenied("operational preview expired")
    _fence(cur,identity)
    return {"type":"operational_admin_preview","request_id":str(request.request_id),
            "instance_id":str(identity.instance_id),"generation":identity.generation,
            "change":change.model_dump(mode="json"),"target":_public(target),
            "approval_sha256":digest,"expires_at":row["expires_at"].isoformat(),
            "status":"PENDING","expected_version_matches":target["version"]==change.expected_version,
            "owner_validation":"PENDING_APPROVAL","execution_authorized":False,
            "semantics":("TASK_STATE_ONLY; linked operations require separate cancellation"
                         if change.action=="CANCEL_TASK" else
                         "RE_ADMISSION_ONLY; owner checks and attempt budget remain"
                         if change.action=="RESUME_OPERATION" else
                         "RESTRICTION_ONLY; enabling does not grant execution or revive old work"
                         if _kind(change.action)=="CAPABILITY" else
                         "LABEL_ONLY; stable identity, role and selection unchanged"
                         if change.action=="RENAME_PERSONA" else
                         "GRANT_WITHDRAWAL_ONLY; no physical stop; linked operation cancellation separate"
                         if change.action in ("REVOKE_PROCEDURE_GRANT","REVOKE_RESEARCH_GRANT","REVOKE_SYNTHESIS_GRANT") else
                         "ERASURE_REQUEST_ONLY; retract first; retention review pending"
                         if change.action=="REQUEST_MEMORY_ERASURE" else
                         "PRIVATE_OWNER_CORRECTION; genuine evidence or scoped invalidation; no erasure"
                         if change.action in PRIVATE_ACTIONS else
                         "STOP_REQUEST; dispatched external effect requires reconciliation")}


def _approve(cur,identity,request):
    row=_pending(cur,identity,request.request_id,lock=True)
    if not hmac.compare_digest(row["approval_sha256"],request.approval_sha256):
        raise PermissionDenied("exact operational approval required")
    if row["approved_at"] is not None:
        return _receipt(cur,identity,row,replayed=True)
    fields={k:row[k] for k in ("action","target_id","expected_version")}
    if row["action"]=="CORRECT_MEMORY_FROM_TURN":
        fields["evidence_turn_id"]=row["evidence_turn_id"]
    if row["action"]=="RENAME_PERSONA":
        fields["new_label"]=row["new_label"]
    change=CHANGE.validate_python(fields)
    if _digest(identity,request.request_id,change)!=row["approval_sha256"]:
        raise PermissionDenied("operational approval content mismatch")
    cur.execute("SELECT clock_timestamp() AS now")
    if cur.fetchone()["now"]>=row["expires_at"]:
        raise PermissionDenied("operational preview expired")
    audit={"admin_approval_id":str(request.request_id),"approval_sha256":row["approval_sha256"],
           "approval_source":"AUTHENTICATED_APPLICATION","expected_version":change.expected_version,
           "execution_authorized":False}
    if change.action=="CANCEL_TASK":
        result=_cancel_task_in_transaction(cur,identity.actor,identity.instance_id,
            change.target_id,change.expected_version,request.request_id,
            source_detail=audit,administrative=True)
        status,event,version="CANCELLED",result.event_id,result.version
    elif change.action=="RESUME_OPERATION":
        status,event,version=_resume_suspended_in_transaction(cur,identity.actor,change.target_id,
            instance_id=identity.instance_id,expected_version=change.expected_version,audit=audit)
    elif change.action=="RENAME_PERSONA":
        from .contracts import RenameInstanceCommand
        from .runtime import _rename_instance_in_transaction
        if change.target_id!=identity.instance_id:
            raise PermissionDenied("persona target outside selected scope")
        result=_rename_instance_in_transaction(cur,identity.actor,RenameInstanceCommand(
            instance_id=identity.instance_id,expected_generation=identity.generation,
            expected_version=change.expected_version,new_label=change.new_label,
            idempotency_key=f"admin-rename:{identity.session_id}:{request.request_id}"),audit=audit)
        if result.replayed:
            raise IdempotencyConflict("owner receipt exists without approval")
        status,event,version="CONFIGURED",result.event_id,result.new_version
    elif change.action=="REVOKE_PROCEDURE_GRANT":
        from .procedure_agent_state import _withdraw_agent_grant_in_transaction
        status,event,version=_withdraw_agent_grant_in_transaction(cur,identity.actor,identity.instance_id,
            change.target_id,change.expected_version,request.request_id,audit)
    elif change.action in ("REVOKE_RESEARCH_GRANT","REVOKE_SYNTHESIS_GRANT"):
        from .research_grant_admin import withdraw_research_grant
        status,event,version=withdraw_research_grant(cur,identity.actor,identity.instance_id,
            _kind(change.action),change.target_id,change.expected_version,request.request_id,audit)
    elif change.action in PRIVATE_ACTIONS:
        status,event,version=apply_private_change(cur,identity,change,request.request_id,audit)
    elif _kind(change.action)=="CAPABILITY":
        status,event,version=set_capability_in_transaction(cur,identity.actor,identity.instance_id,
            change.target_id,change.expected_version,change.action=="ENABLE_CAPABILITY",request.request_id,audit)
    else:
        status,event,version=_cancel_operation_in_transaction(cur,identity.actor,identity.instance_id,
            change.target_id,change.expected_version,audit=audit)
        status=status.value
    # Revalidate live session and clock after every potentially blocking owner lock.
    _fence(cur,identity)
    cur.execute("""UPDATE operational_admin_approvals SET approved_at=clock_timestamp(),
                   result_version=%s,result_status=%s,event_id=%s
                   WHERE user_id=%s AND instance_id=%s AND request_id=%s
                     AND approved_at IS NULL AND expires_at>clock_timestamp() RETURNING *""",
                (version,status,event,*_scope(identity),request.request_id))
    committed=cur.fetchone()
    if committed is None:
        raise PermissionDenied("operational preview expired")
    return _receipt(cur,identity,committed)


def _health(cur,identity,limit,after_grant=None,after_research_grant=None):
    return _scoped_health(cur,identity,limit,after_grant,after_research_grant,
                          mode="FOREGROUND",generation=identity.generation)


def _scoped_health(cur,identity,limit,after_grant=None,after_research_grant=None,*,mode,generation):
    """Fixed metadata projection; callers establish authority and actual lifecycle."""
    scope=_scope(identity)
    cur.execute("""SELECT status,count(*) AS count FROM operations
                   WHERE user_id=%s AND instance_id=%s GROUP BY status ORDER BY status""",scope)
    counts={r["status"]:r["count"] for r in cur.fetchall()}
    cur.execute(f"""SELECT {_OPERATION_COLUMNS} FROM operations
                    WHERE user_id=%s AND instance_id=%s ORDER BY updated_at DESC,operation_id LIMIT %s""",
                (*scope,limit+1))
    rows=cur.fetchall()
    cur.execute("""SELECT resource_key,count(*) AS reservations,sum(units)::bigint AS reserved_units
                   FROM operation_resource_reservations r JOIN operations o USING(operation_id)
                   WHERE o.user_id=%s AND o.instance_id=%s GROUP BY resource_key
                   ORDER BY resource_key LIMIT 101""",scope)
    resources=cur.fetchall()
    cur.execute("""SELECT count(*) FILTER(WHERE lease_until>clock_timestamp()) AS live_leases,
                          count(*) FILTER(WHERE lease_until<=clock_timestamp()) AS expired_leases
                   FROM operations WHERE user_id=%s AND instance_id=%s
                     AND status IN ('RUNNING','CANCEL_REQUESTED','SUSPEND_REQUESTED')""",scope)
    leases=cur.fetchone()
    cur.execute("""SELECT p.background_epoch,p.selection_generation,p.status,p.preparation_stage,p.role_revision,
                   p.preparation_updated_at,c.checked_tasks,c.eligible_tasks,c.blocked_tasks,c.review_tasks
                   FROM background_preparation_epochs p LEFT JOIN background_alignment_certificates c
                     ON c.user_id=p.user_id AND c.instance_id=p.instance_id AND c.background_epoch=p.background_epoch
                   WHERE p.user_id=%s AND p.instance_id=%s ORDER BY p.background_epoch DESC LIMIT 1""",scope)
    preparation=cur.fetchone()
    from .persona_role import role_state
    role=role_state(cur,*scope,lock=None)
    if preparation is not None:
        preparation["role_current"]=preparation["role_revision"]==role["role_revision"]
    cur.execute(_GRANT_SELECT+""" AND a.state='AUTHORIZED'
                AND (%s::uuid IS NULL OR a.operation_id>%s)
                ORDER BY a.operation_id LIMIT %s""",(*scope,after_grant,after_grant,limit+1))
    grants=cur.fetchall()
    from .research_grant_admin import list_research_grants
    research=list_research_grants(cur,*scope,limit,after_research_grant)
    research_next=({"kind":research[limit-1]["kind"],"target_id":str(research[limit-1]["target_id"])}
                   if len(research)>limit else None)
    return {"type":"operational_admin_health","instance_id":str(identity.instance_id),
            "mode":mode,"generation":generation,"operation_counts":counts,
            "operations":{"records":[_public(r) for r in rows[:limit]],"truncated":len(rows)>limit},
            "leases":dict(leases),"worker_liveness":"NOT_PROBED",
            "instance_resource_reservations":{"records":[dict(r) for r in resources[:100]],
                                              "truncated":len(resources)>100},
            "latest_background_preparation":_public(preparation) if preparation else None,
            "registered_conversation_tools":[{"capability":v.name,"mode":v.mode.value,
                "effect_class":v.effect_class,"resource_key":v.resource_key,
                "requires_authenticated_user":v.requires_authenticated_user,
                "dispatch_authorized":False} for v in CAPABILITIES.values()],
            "managed_capability_policy":[_public(policy_view(cur,*scope,name)) for name in MANAGED_CAPABILITIES],
            "persona_configuration":_public(_target(cur,identity,"PERSONA",identity.instance_id)),
            "persona_role":_public(role),
            "procedure_grants":{"records":[_public(g) for g in grants[:limit]],"truncated":len(grants)>limit,
                "next_after":str(grants[limit-1]["target_id"]) if len(grants)>limit else None},
            "research_grants":{"records":[_public(g) for g in research[:limit]],"truncated":len(research)>limit,
                "next_after":research_next},
            "semantics":"Scoped stored metadata; no worker probe, global pool usage or admission grant."}


def _read(cur,identity,request):
    result={"type":"operational_admin_target","kind":request.kind,
            "target":_public(_target(cur,identity,request.kind,request.target_id)),
            "execution_authorized":False}
    if request.kind=="TASK":
        cur.execute(f"""SELECT {_OPERATION_COLUMNS} FROM operations WHERE user_id=%s
                       AND instance_id=%s AND task_id=%s ORDER BY updated_at DESC,operation_id LIMIT 51""",
                    (*_scope(identity),request.target_id))
        rows=cur.fetchall()
        result["linked_operations"]={"records":[_public(r) for r in rows[:50]],"truncated":len(rows)>50}
    elif request.kind=="OPERATION":
        cur.execute("""SELECT d.depends_on_id,o.status,o.version FROM operation_dependencies d
                       JOIN operations o ON o.operation_id=d.depends_on_id
                       WHERE d.operation_id=%s AND o.user_id=%s AND o.instance_id=%s
                       ORDER BY d.depends_on_id LIMIT 101""",(request.target_id,*_scope(identity)))
        rows=cur.fetchall()
        result["dependencies"]={"records":[_public(r) for r in rows[:100]],"truncated":len(rows)>100}
    return result


def _read_only(connection,identity,request):
    """No selection/owner row locks while collecting bounded metadata."""
    with connection.transaction(),connection.cursor(row_factory=dict_row) as cur:
        cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        cur.execute("SET LOCAL lock_timeout='2s'")
        cur.execute("SET LOCAL statement_timeout='5s'")
        result=(_health(cur,identity,request.limit,request.after_grant,request.after_research_grant) if request.action=="operational_admin_health"
                else _read(cur,identity,request))
    # Ingress authenticated the exact identity. Recheck at disclosure, in a
    # fresh short transaction, not the old read snapshot. A concurrent switch
    # or session withdrawal discards the entire response.
    with connection.transaction(),connection.cursor(row_factory=dict_row) as cur:
        cur.execute("SET LOCAL lock_timeout='2s'")
        cur.execute("SET LOCAL statement_timeout='5s'")
        _fence(cur,identity)
    return result


def _handle(connection,identity,request):
    if request.action in ("operational_admin_health","operational_admin_read"):
        return _read_only(connection,identity,request)
    with connection.transaction(),connection.cursor(row_factory=dict_row) as cur:
        # Contain administrative lock contention; never hold across I/O.
        cur.execute("SET LOCAL lock_timeout='2s'")
        cur.execute("SET LOCAL statement_timeout='5s'")
        _fence(cur,identity)
        if request.action=="operational_admin_preview":
            return _preview(cur,identity,request)
        if request.action=="operational_admin_approve":
            return _approve(cur,identity,request)
        if request.action=="operational_admin_receipt":
            row=_pending(cur,identity,request.request_id)
            if row["approved_at"] is not None:
                return _receipt(cur,identity,row)
            cur.execute("SELECT clock_timestamp() AS now")
            result={"type":"operational_admin_receipt","request_id":str(request.request_id),
                    "status":"EXPIRED" if cur.fetchone()["now"]>=row["expires_at"] else "PENDING",
                    "execution_authorized":False}
        else:
            raise PermissionDenied("unsupported operational administration request")
        _fence(cur,identity)
        return result


def handle_operational_admin(connection,token,request):
    require_idle(connection)
    if type(request) not in (PreviewOperationalChange,ApproveOperationalChange,ReadOperationalReceipt,
                             ReadOperationalHealth,ReadOperationalTarget):
        raise PermissionDenied("unsupported operational administration request")
    request=REQUEST.validate_json(request.model_dump_json())
    identity=authenticate_application(connection,token)
    try:
        return _handle(connection,identity,request)
    except (PermissionDenied,StaleSelection,VersionConflict,IdempotencyConflict,
            InvalidOperation,StaleOperation,LockNotAvailable,DeadlockDetected,QueryCanceled) as exc:
        # No partial owner mutation survives. Attribute only an authenticated session.
        reason=("NOT_AUTHORIZED" if isinstance(exc,(PermissionDenied,StaleSelection))
                else "INELIGIBLE" if isinstance(exc,InvalidOperation) else "CONFLICT")
        with connection.transaction(),connection.cursor() as cur:
            cur.execute("SET LOCAL lock_timeout='2s'")
            cur.execute("SET LOCAL statement_timeout='5s'")
            cur.execute("""INSERT INTO operational_admin_denials(denial_id,user_id,instance_id,
                           session_id,session_conversation_id,selection_generation,action,request_id,reason)
                           VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                        (uuid4(),*_scope(identity),identity.session_id,identity.conversation_id,
                         identity.generation,request.action,getattr(request,"request_id",None),reason))
        if reason=="NOT_AUTHORIZED":
            raise PermissionDenied("operational action unavailable") from exc
        raise VersionConflict("operational action ineligible or changed") from exc


def purge_expired_operational_previews(connection,actor,instance_id,*,limit=100):
    require_idle(connection)
    if type(actor) is not TrustedPlatformActor or actor.source_id!="operational.admin.maintenance":
        raise PermissionDenied("trusted operational maintenance required")
    if type(instance_id) is not UUID or type(limit) is not int or not 1<=limit<=100:
        raise ValueError("invalid operational maintenance bound")
    with connection.transaction(),connection.cursor() as cur:
        cur.execute("SELECT 1 FROM persona_instances WHERE user_id=%s AND id=%s",(actor.user_id,instance_id))
        if cur.fetchone() is None:
            raise PermissionDenied("operational maintenance scope unavailable")
        cur.execute("""WITH expired AS (
                         SELECT a.user_id,a.instance_id,a.request_id
                         FROM operational_admin_approvals a JOIN application_sessions s USING(session_id)
                         WHERE a.user_id=%s AND a.instance_id=%s AND a.approved_at IS NULL
                           AND a.expires_at<=clock_timestamp()
                           AND (s.revoked_at IS NOT NULL OR s.expires_at<=clock_timestamp())
                         ORDER BY a.expires_at,a.request_id LIMIT %s FOR UPDATE OF a SKIP LOCKED
                       ) DELETE FROM operational_admin_approvals a USING expired e
                         WHERE (a.user_id,a.instance_id,a.request_id)=(e.user_id,e.instance_id,e.request_id)
                         RETURNING a.request_id""",(actor.user_id,instance_id,limit))
        return len(cur.fetchall())
