"""F6b desktop client adapters, not an authority or new state owner.

All database access delegates to fixed existing inspection/configuration
contracts. User writes travel over the authenticated local application socket.
No credential discovery, private export, generic SQL or actor impersonation.
"""
from dataclasses import dataclass,replace,field
from datetime import datetime
import io
import json
import re
from uuid import UUID,uuid4

from .local_transport import application_request,LocalUnavailable


class ClientError(Exception):
    """Only fixed, non-sensitive client errors are displayed."""


def _json(value):
    return json.dumps(value,ensure_ascii=True,allow_nan=False,sort_keys=True,separators=(",",":"))


def _digest(value):
    if not isinstance(value,str) or not re.fullmatch(r"[a-f0-9]{64}",value):
        raise ClientError("Invalid approval response.")
    return value


def _connect(dsn):
    import psycopg
    if not dsn:
        raise ClientError("Operator database configuration is missing.")
    return psycopg.connect(dsn,autocommit=True,connect_timeout=3,
                           options="-c statement_timeout=5000 -c lock_timeout=2000")


# Fixed choices; only server-owned query fields are used.
METADATA_VIEWS=("instance","doctor","conversation","turns","dialogue","dialogue-acts",
    "summaries","memory","episodes","thoughts","intentions","predictions","emotions",
    "relationship","goals","goal-relationships","strategies","strategy-selections",
    "goal-evidence","tasks","task-outcomes","procedures","runs","operations","tools",
    "notifications","background","models","budgets","events","diagnostics",
    "trace-turn","trace-operation","context","retrieval","task-status","goal-status",
    "procedure-status","run-steps","task-dependencies","alignment")
PRIVATE_VIEWS=("memory","episodes","summaries","dialogue","dialogue-acts","thoughts",
    "tasks","strategies","turns","intentions","prediction","emotions","relationship",
    "goals","run-steps")
TARGET_OPTIONS={"trace-turn":"--turn","trace-operation":"--operation","context":"--turn",
    "retrieval":"--turn","task-status":"--task","task-dependencies":"--task",
    "goal-status":"--goal","procedure-status":"--run","run-steps":"--run",
    "alignment":"--epoch"}


@dataclass(frozen=True)
class Inspector:
    dsn:str=field(repr=False)
    token:str=field(repr=False)
    instance_id:UUID

    def read(self,view,*,private=False,target="",before=None,after=None,after_task=None):
        from .developer_cli import build_parser,_execute,_validate,_plain
        if not self.token:
            raise ClientError("Connect an inspection credential first.")
        # Owner cursors are not interchangeable. In particular diagnostics
        # can legitimately advance to zero or to a watermark with no rows.
        if after is not None and (private or view!="diagnostics" or
                type(after) is not int or not 0<=after<=2**63-1):
            raise ClientError("Invalid diagnostic continuation cursor.")
        if after_task is not None and (private or view!="alignment"):
            raise ClientError("Invalid alignment continuation cursor.")
        if before is not None and (after is not None or after_task is not None):
            raise ClientError("Continuation cursor does not match the view.")
        if private:
            if view not in PRIVATE_VIEWS:
                raise ClientError("Unsupported private view.")
            from .private_inspection import inspect_private_state
            from .inspection_views import PageCursor
            cursor=None
            if before is not None:
                at,identifier=before.split("|",1)
                cursor=PageCursor(datetime.fromisoformat(at),UUID(identifier))
            identifier=UUID(target) if view in ("prediction","run-steps") else None
            if target and identifier is None:
                raise ClientError("This private page has no target field.")
            with _connect(self.dsn) as conn:
                result=_plain(inspect_private_state(conn,self.token,self.instance_id,
                    view,limit=20,before=cursor,target_id=identifier,export=False))
            if isinstance(result.get("next_before"),dict):
                cursor=result["next_before"]
                result["next_before"]=cursor["at"]+"|"+cursor["id"]
            return result
        if view not in METADATA_VIEWS:
            raise ClientError("Unsupported metadata view.")
        from .inspection_views import VIEW_NAMES
        if view=="doctor":
            argv=["doctor"]
        elif view=="diagnostics":
            argv=["debug","--limit","50"]
            if after is not None:
                argv+=["--after",str(after)]
        elif view in ("trace-turn","trace-operation"):
            argv=["trace",TARGET_OPTIONS[view],str(UUID(target))]
        else:
            argv=["inspect",view]
            if view in VIEW_NAMES or view in ("events","background","alignment"):
                argv+=["--limit","50"]
            if view in TARGET_OPTIONS:
                identifier=str(int(target)) if view=="alignment" else str(UUID(target))
                argv += [TARGET_OPTIONS[view],identifier]
            if after_task is not None:
                argv+=["--after-task",str(UUID(str(after_task)))]
        if target and view not in TARGET_OPTIONS:
            raise ClientError("This page has no target field.")
        if before is not None:
            if view not in VIEW_NAMES:
                raise ClientError("This page does not support pagination.")
            argv+=["--before",before]
        args=build_parser().parse_args(argv+["--instance",str(self.instance_id),"--format","json"])
        _validate(args)
        # Reuse the canonical safe read projection and conversion. No subprocess,
        # no arbitrary CLI options, and never its private/export code path.
        output=io.StringIO()
        with _connect(self.dsn) as conn:
            _execute(conn,self.token,self.instance_id,args,output)
        return json.loads(output.getvalue())


GOAL_ACTIONS=("CREATE_GOAL","SET_STATUS","SET_ARBITRATION")
OPERATION_ACTIONS=("CANCEL_TASK","CANCEL_OPERATION","RESUME_OPERATION",
    "ENABLE_CAPABILITY","DISABLE_CAPABILITY","RETRACT_MEMORY",
    "CORRECT_MEMORY_FROM_TURN","REJECT_REFLECTION","DISMISS_AFFECT","REQUEST_MEMORY_ERASURE",
    "RENAME_PERSONA","REVOKE_PROCEDURE_GRANT","REVOKE_RESEARCH_GRANT","REVOKE_SYNTHESIS_GRANT")
USER_ACTIONS=GOAL_ACTIONS+OPERATION_ACTIONS
TARGET_KINDS=("TASK","OPERATION","CAPABILITY","MEMORY","REFLECTION","AFFECT","PERSONA","PROCEDURE_GRANT","RESEARCH_GRANT","SYNTHESIS_GRANT")


def normalized_change(action,fields):
    """Typed form values only. Neither scope nor actor is form-controlled."""
    if action not in USER_ACTIONS or "action" in fields:
        raise ClientError("Unsupported user action.")
    if action in GOAL_ACTIONS:
        from .admin_goal_contracts import CHANGE
    else:
        from .operational_admin_contracts import CHANGE
    return CHANGE.validate_python({"action":action,**fields}).model_dump(mode="json")


@dataclass(frozen=True)
class PendingApproval:
    family:str
    request_id:str
    change_json:str=field(repr=False)
    digest:str|None=None
    review_json:str=field(default="{}",repr=False)

    @property
    def change(self):
        # Return a detached copy; edits cannot change the approved request.
        return json.loads(self.change_json)


def _assert_preview(pending,result,*,configuration=False):
    if configuration:
        if result.get("scope")!="USER_WIDE":
            raise ClientError("Unexpected configuration preview.")
    elif (result.get("type")!=pending.family+"_preview" or
          result.get("request_id")!=pending.request_id or result.get("status")!="PENDING"):
        raise ClientError("Unexpected approval preview; read the receipt.")
    if _json(result.get("change"))!=pending.change_json:
        raise ClientError("Preview does not match the exact prepared change.")
    digest=_digest(result.get("approval_sha256"))
    if not configuration:
        UUID(result["instance_id"])
        if type(result.get("generation")) is not int or result["generation"]<1:
            raise ClientError("Preview has no authenticated scope.")
    if result.get("expected_version_matches") is False or result.get("expected_revision_matches") is False:
        digest=None
    return replace(pending,digest=digest,review_json=_json(result))


class UserAdmin:
    """One application credential; do not silently reuse approvals after reconnect."""
    def __init__(self,directory,token,*,send=None):
        self._send=send or (lambda req:application_request(directory,token,req,timeout=30))
        self._token=token
        self.pending=None
        self._consent=None
        self.scope=None
        self.lifecycle=LifecycleClient(self._request)
        self.procedure_retry=ProcedureRetryClient(self)

    def _request(self,request):
        from .application_contracts import ApplicationEnvelope
        # Reject malformed/spoofed request locally; server still validates.
        validated=ApplicationEnvelope.model_validate({"token":self._token,"request":request})
        return self._send(validated.request.model_dump(mode="json"))

    def read(self,view,*,target="",kind="OPERATION",after_grant=None,after_research_grant=None):
        if (after_grant is not None or after_research_grant is not None) and view!="health":
            raise ClientError("Grant cursors require the health view.")
        requests={"status":{"action":"status"},"health":{"action":"operational_admin_health","limit":50,
            "after_grant":str(UUID(str(after_grant))) if after_grant else None,
            "after_research_grant":after_research_grant},
            "goals":{"action":"goal_admin_list","limit":50},
            "arbitrations":{"action":"goal_admin_arbitrations","resolved_limit":16}}
        if view=="goal-detail":
            request={"action":"goal_admin_read","goal_id":str(UUID(target))}
        elif view=="target":
            if kind not in TARGET_KINDS:
                raise ClientError("Unsupported target kind.")
            request={"action":"operational_admin_read","kind":kind,"target_id":str(UUID(target))}
        else:
            if view not in requests:
                raise ClientError("Unsupported application view.")
            request=requests[view]
        if view=="health":
            self.scope=None
        result=self._request(request)
        if view=="health":
            if result.get("type")=="operational_admin_health":
                iid=str(UUID(result["instance_id"]))
                generation=result["generation"]
                if type(generation) is not int or generation<1:
                    raise ClientError("Invalid authenticated scope.")
                self.scope={"instance_id":iid,"generation":generation}
        return result

    def prepare(self,action,fields):
        if self.pending is not None:
            raise ClientError("Resolve or explicitly discard the existing local approval first.")
        change=normalized_change(action,fields)
        family="goal_admin" if action in GOAL_ACTIONS else "operational_admin"
        self.pending=PendingApproval(family,str(uuid4()),_json(change))
        return self.preview()

    def preview(self):
        p=self._pending()
        self.pending=replace(p,digest=None,review_json="{}")
        result=self._request({"action":p.family+"_preview","request_id":p.request_id,"change":p.change})
        if result.get("type")==p.family+"_preview":
            if self.scope is not None and (
                    result.get("instance_id")!=self.scope["instance_id"] or
                    result.get("generation")!=self.scope["generation"]):
                raise ClientError("Preview does not match the verified application scope.")
            self.pending=_assert_preview(p,result)
        else:
            # Never keep an old approval digest after a failed preview.
            self.pending=replace(p,digest=None)
        return result

    def _pending(self):
        if self.pending is None:
            raise ClientError("No prepared approval.")
        return self.pending

    def approve(self,*,confirmed=False):
        p=self._pending()
        if confirmed is not True or p.digest is None:
            raise ClientError("An exact preview and explicit confirmation are required.")
        return self._request({"action":p.family+"_approve","request_id":p.request_id,
                              "approval_sha256":p.digest})

    def receipt(self,family=None,request_id=None):
        if request_id is None:
            p=self._pending()
            family,request_id=p.family,p.request_id
        if family not in ("goal_admin","operational_admin"):
            raise ClientError("Unsupported receipt kind.")
        return self._request({"action":family+"_receipt","request_id":str(UUID(request_id))})

    def discard(self):
        # Local UI state only; no server cancellation or rollback.
        self.pending=None

    def presence(self,*,confirmed=False):
        if confirmed is not True or self.scope is None:
            raise ClientError("Verify the selected scope and confirm explicit presence.")
        return self._request({"action":"presence","idempotency_key":str(uuid4())})

    def prepare_consent(self,principal,role,content_scope,ttl_seconds):
        if self.scope is None:
            raise ClientError("Verify the selected application scope first.")
        if self._consent is not None:
            raise ClientError("Resolve or discard the prior consent request first.")
        request={"action":"approve_inspection","request_id":str(uuid4()),
            "principal_id":str(UUID(principal)),"role":role,"content_scope":content_scope,
            "ttl_seconds":ttl_seconds,"private_export":False,"private_capture":False}
        from .application_contracts import ApproveInspection
        self._consent=_json(ApproveInspection.model_validate(request).model_dump(mode="json"))
        return json.loads(self._consent)

    def consent(self,*,confirmed=False):
        if confirmed is not True or self._consent is None:
            raise ClientError("Explicit consent confirmation required.")
        return self._request(json.loads(self._consent))

    def discard_consent(self):
        self._consent=None

    def revoke_consent(self,grant_id,*,confirmed=False):
        if confirmed is not True:
            raise ClientError("Explicit withdrawal confirmation required.")
        return self._request({"action":"revoke_inspection","grant_id":str(UUID(grant_id))})


class ConfigurationAdmin:
    """Explicit trusted local operator, never an application or inspection actor."""
    def __init__(self,env):
        from .admin_configuration import LocalConfigurationAuthority
        self._dsn=env.get("PERSONA_ADMIN_DSN")
        self.authority=LocalConfigurationAuthority(
            UUID(env["PERSONA_ADMIN_USER_ID"]),UUID(env["PERSONA_ADMIN_INSTANCE_ID"]),
            UUID(env["PERSONA_ADMIN_PRINCIPAL_ID"]))
        if not self._dsn:
            raise ClientError("Operator configuration credentials are missing.")
        self.pending=None

    def read(self):
        from .admin_configuration import read_configuration
        from .developer_cli import _plain
        with _connect(self._dsn) as conn:
            return _plain(read_configuration(conn,self.authority))

    def scopes(self):
        from .admin_configuration import list_configuration_scopes
        from .developer_cli import _plain
        with _connect(self._dsn) as conn:
            return _plain(list_configuration_scopes(conn,self.authority))

    def prepare(self,action,spec,revision):
        from .admin_configuration import CHANGE
        if self.pending is not None:
            raise ClientError("Resolve or discard the prior configuration approval first.")
        if action not in ("REPLACE_REGISTRY","REPLACE_BUDGETS") or type(revision) is not int:
            raise ClientError("Unsupported configuration action.")
        rid=str(uuid4())
        change=CHANGE.validate_python({"action":action,"command":{
            "instance_id":str(self.authority.instance_id),"request_id":rid,
            "expected_revision":revision,"spec":spec}}).model_dump(mode="json")
        self.pending=PendingApproval("configuration",rid,_json(change))
        return self.preview()

    def _pending(self):
        if self.pending is None:
            raise ClientError("No prepared configuration approval.")
        return self.pending

    def preview(self):
        from .admin_configuration import CHANGE,preview_configuration
        from .developer_cli import _plain
        p=self._pending()
        # Clear an earlier digest before retrying; failure cannot reuse it.
        self.pending=replace(p,digest=None,review_json="{}")
        with _connect(self._dsn) as conn:
            result=_plain(preview_configuration(conn,self.authority,CHANGE.validate_json(p.change_json)))
        if (result.get("user_id")!=str(self.authority.user_id)
                or result.get("audit_instance_id")!=str(self.authority.instance_id)
                or result.get("principal_id")!=str(self.authority.principal_id)):
            raise ClientError("Configuration preview has the wrong operator scope.")
        self.pending=_assert_preview(p,result,configuration=True)
        return result

    def apply(self,*,confirmed=False):
        from .admin_configuration import CHANGE,apply_configuration
        p=self._pending()
        if confirmed is not True or p.digest is None:
            raise ClientError("An exact preview and explicit operator confirmation are required.")
        with _connect(self._dsn) as conn:
            return apply_configuration(conn,self.authority,CHANGE.validate_json(p.change_json),
                                       confirmed_sha256=p.digest).model_dump(mode="json")

    def receipt(self,request_id=None):
        from .admin_configuration import configuration_receipt
        rid=UUID(request_id if request_id is not None else self._pending().request_id)
        with _connect(self._dsn) as conn:
            return configuration_receipt(conn,self.authority,rid).model_dump(mode="json")

    def discard(self):
        self.pending=None


@dataclass(frozen=True)
class IssuedCredential:
    """One-time newly minted secret; never passed to generic result renderer."""
    kind:str
    session_id:UUID
    expires_at:datetime
    token:str=field(repr=False)
    conversation_id:UUID|None=None


class SessionIssuer:
    """Separate explicitly configured trusted operator provisioning ingress.

    This is not a login, selection command, or promotion of an inspector.
    Existing owner functions validate scope and consent at commit.
    """
    def __init__(self,env):
        self._dsn=env.get("PERSONA_SESSION_ISSUER_DSN")
        self.user_id=UUID(env["PERSONA_SESSION_ISSUER_USER_ID"])
        self.instance_id=UUID(env["PERSONA_SESSION_ISSUER_INSTANCE_ID"])
        self.principal_id=UUID(env["PERSONA_SESSION_ISSUER_PRINCIPAL_ID"])
        if not self._dsn:
            raise ClientError("Explicit session-issuer configuration is missing.")

    def actor(self):
        from .lifecycle import TrustedPlatformActor
        return TrustedPlatformActor(user_id=self.user_id,
            source_id=f"local-session-issuer:{self.principal_id}")

    def issue_application(self,*,generation,conversation_id=None,ttl_seconds):
        from .application_auth import issue_application_session
        if type(generation) is not int or generation<1:
            raise ClientError("A current selected generation is required.")
        with _connect(self._dsn) as conn:
            cred=issue_application_session(conn,self.actor(),self.instance_id,generation,
                conversation_id=UUID(conversation_id) if conversation_id else None,
                ttl_seconds=ttl_seconds)
        return IssuedCredential("application",cred.session_id,cred.expires_at,cred.token,cred.conversation_id)

    def issue_inspection(self,*,principal_id,role,ttl_seconds,content_scope=None,grant_id=None):
        from .inspection import issue_inspection_session,InspectionRole
        from .application_contracts import InspectionContent
        if bool(content_scope)!=bool(grant_id):
            raise ClientError("Private inspection needs a matching content scope and consent grant.")
        with _connect(self._dsn) as conn:
            cred=issue_inspection_session(conn,self.actor(),self.instance_id,
                principal_id=UUID(principal_id),role=InspectionRole(role),ttl_seconds=ttl_seconds,
                private_read=bool(grant_id),private_export=False,private_capture=False,
                sensitive_grant_ref=UUID(grant_id) if grant_id else None,
                content_scope=InspectionContent(content_scope) if content_scope else None)
        return IssuedCredential("inspection",cred.session_id,cred.expires_at,cred.token)

    def revoke(self,kind,session_id,*,confirmed=False):
        if confirmed is not True:
            raise ClientError("Confirm the exact user-wide session withdrawal.")
        if kind=="application":
            from .application_auth import revoke_application_session as revoke
        elif kind=="inspection":
            from .inspection import revoke_inspection_session as revoke
        else:
            raise ClientError("Unsupported credential kind.")
        with _connect(self._dsn) as conn:
            changed=revoke(conn,self.actor(),UUID(session_id))
        return {"type":"session_revoked","kind":kind,"session_id":str(UUID(session_id)),
                "user_id":str(self.user_id),"replayed":not changed}


@dataclass(frozen=True)
class LifecycleOutcome:
    receipt:dict
    credential:IssuedCredential|None=field(default=None,repr=False)


class LifecycleClient:
    """Shared chat/desktop exact lifecycle approval state. No secret logging."""
    def __init__(self,send):
        self._send=send
        self.snapshot=None
        self.pending=None

    def list(self,*,after_instance=None):
        self.snapshot=None
        req={"action":"lifecycle_list","limit":50}
        if after_instance is not None:
            req["after_instance"]=str(UUID(str(after_instance)))
        result=self._send(req)
        if "successor_credential" in result:
            raise ClientError("Unexpected secret in lifecycle list.")
        if result.get("type")=="lifecycle_list":
            UUID(result["instance_id"])
            if (type(result["generation"]) is not int or result["generation"]<1 or
                type(result["presence_revision"]) is not int or result["presence_revision"]<0 or
                result["mode"] not in ("FOREGROUND","BACKGROUND")):
                raise ClientError("Invalid selected lifecycle snapshot.")
            self.snapshot={k:result[k] for k in ("instance_id","generation","presence_revision","mode")}
        return result

    def _pending(self):
        if self.pending is None:
            raise ClientError("No prepared lifecycle approval.")
        return self.pending

    def prepare(self,action,target=None,conversation=None):
        from .lifecycle_admin_contracts import LifecycleChange
        if self.pending is not None:
            raise ClientError("Resolve or discard the existing lifecycle approval first.")
        if self.snapshot is None:
            raise ClientError("Read the selected lifecycle state first.")
        if action=="SWITCH" and not target:
            raise ClientError("Choose the target persona.")
        state=self.snapshot
        change=LifecycleChange(action=action,target_instance_id=target or state["instance_id"],
            target_conversation_id=conversation or None,expected_generation=state["generation"],
            expected_presence_revision=state["presence_revision"],expected_mode=state["mode"]).model_dump(mode="json")
        self.pending=PendingApproval("lifecycle",str(uuid4()),_json(change))
        return self.preview()

    def preview(self):
        p=self._pending()
        self.pending=replace(p,digest=None,review_json="{}")
        result=self._send({"action":"lifecycle_preview","request_id":p.request_id,"change":p.change})
        if "successor_credential" in result:
            raise ClientError("Unexpected secret in lifecycle preview.")
        if result.get("type")=="lifecycle_preview":
            if (self.snapshot is None or result.get("instance_id")!=self.snapshot["instance_id"]
                    or result.get("generation")!=self.snapshot["generation"]):
                raise ClientError("Lifecycle preview scope changed.")
            self.pending=_assert_preview(p,result)
        return result

    def approve(self,*,confirmed=False):
        p=self._pending()
        if confirmed is not True or p.digest is None:
            raise ClientError("An exact preview and explicit lifecycle confirmation are required.")
        raw=self._send({"action":"lifecycle_approve","request_id":p.request_id,"approval_sha256":p.digest})
        result=dict(raw)
        secret=result.pop("successor_credential",None)
        if result.get("type")=="error" and secret is None:
            return LifecycleOutcome(result)
        if (result.get("type")!="lifecycle_receipt" or result.get("request_id")!=p.request_id
            or result.get("status")!="COMMITTED" or _json(result.get("change"))!=p.change_json):
            raise ClientError("Unexpected lifecycle outcome. Read the exact receipt.")
        self.snapshot=None
        credential=None
        change=p.change
        if (result.get("instance_id")!=change["target_instance_id"] or
            result.get("generation")!=change["expected_generation"]+(change["action"]=="SWITCH") or
            result.get("presence_revision")!=change["expected_presence_revision"]+1 or
            result.get("mode")!=("BACKGROUND" if change["action"]=="DEPART" else "FOREGROUND")):
            raise ClientError("Unexpected lifecycle result. Read the exact receipt.")
        if secret is not None:
            if (change["action"]!="SWITCH" or result.get("replayed") is not False or
                secret["session_id"]!=result["successor_session_id"] or
                secret["conversation_id"]!=result["successor_conversation_id"] or
                secret["expires_at"]!=result["successor_expires_at"] or
                not re.fullmatch(r"[A-Za-z0-9_-]{43}",secret["token"])):
                raise ClientError("Invalid successor credential. Use trusted recovery.")
            credential=IssuedCredential("application",UUID(secret["session_id"]),
                datetime.fromisoformat(secret["expires_at"]),secret["token"],UUID(secret["conversation_id"]))
        return LifecycleOutcome(result,credential)

    def receipt(self,request_id=None):
        rid=str(UUID(request_id if request_id else self._pending().request_id))
        result=dict(self._send({"action":"lifecycle_receipt","request_id":rid}))
        if "successor_credential" in result:
            raise ClientError("Unexpected secret in historical receipt.")
        return result

    def discard(self):
        self.pending=None


class ReconciliationAdmin:
    """Trusted local operator, separate from user and inspection credentials."""
    def __init__(self,env):
        from .admin_configuration import LocalConfigurationAuthority
        self._dsn=env.get("PERSONA_ADMIN_DSN")
        self.authority=LocalConfigurationAuthority(UUID(env["PERSONA_ADMIN_USER_ID"]),
            UUID(env["PERSONA_ADMIN_INSTANCE_ID"]),UUID(env["PERSONA_ADMIN_PRINCIPAL_ID"]))
        if not self._dsn:
            raise ClientError("Operator database configuration is missing.")
        self.pending=None

    def list(self,*,after=None):
        from .operator_reconciliation import list_unknown
        with _connect(self._dsn) as conn:
            return list_unknown(conn,self.authority,after=UUID(str(after)) if after else None)

    def prepare(self,operation_id,expected_version,outcome,evidence_id):
        from .operator_reconciliation import ReconcileChange
        if self.pending is not None:
            raise ClientError("Resolve or discard the current reconciliation draft.")
        change=ReconcileChange(request_id=uuid4(),operation_id=UUID(operation_id),
            expected_version=expected_version,outcome=outcome,evidence_id=UUID(evidence_id))
        self.pending=PendingApproval("reconciliation",str(change.request_id),_json(change.model_dump(mode="json")))
        return self.preview()

    def _pending(self):
        if self.pending is None:
            raise ClientError("No prepared reconciliation approval.")
        return self.pending

    def preview(self):
        from .operator_reconciliation import ReconcileChange,preview_reconciliation
        p=self._pending()
        self.pending=replace(p,digest=None,review_json="{}")
        with _connect(self._dsn) as conn:
            value=preview_reconciliation(conn,self.authority,ReconcileChange.model_validate_json(p.change_json))
        auth=self.authority
        if (value.get("user_id")!=str(auth.user_id) or value.get("instance_id")!=str(auth.instance_id)
            or value.get("principal_id")!=str(auth.principal_id) or _json(value.get("change"))!=p.change_json
            or not re.fullmatch(r"[a-f0-9]{64}",value.get("approval_sha256",""))):
            raise ClientError("Reconciliation preview scope or content mismatch.")
        if value.get("eligible") is True and value.get("expected_version_matches") is True:
            self.pending=replace(p,digest=value["approval_sha256"],review_json=_json(value))
        return value

    def apply(self,*,confirmed=False):
        from .operator_reconciliation import ReconcileChange,apply_reconciliation
        p=self._pending()
        if confirmed is not True or not p.digest:
            raise ClientError("Exact eligible preview and explicit operator confirmation required.")
        with _connect(self._dsn) as conn:
            return apply_reconciliation(conn,self.authority,ReconcileChange.model_validate_json(p.change_json),
                                        confirmed_sha256=p.digest)

    def receipt(self,request_id=None):
        from .operator_reconciliation import read_reconciliation_receipt
        rid=UUID(request_id if request_id else self._pending().request_id)
        with _connect(self._dsn) as conn:
            return read_reconciliation_receipt(conn,self.authority,rid)

    def discard(self):
        self.pending=None


class PersonaRoleAdmin:
    """Explicit shared-definition operator scope; no fallback to user/admin credentials."""
    def __init__(self,env):
        from .persona_role_contracts import PersonaRoleAuthority
        self._dsn=env.get("PERSONA_ROLE_DSN")
        self.authority=PersonaRoleAuthority(UUID(env["PERSONA_ROLE_DEFINITION_ID"]),
            UUID(env["PERSONA_ROLE_AUDIT_USER_ID"]),UUID(env["PERSONA_ROLE_AUDIT_INSTANCE_ID"]),
            UUID(env["PERSONA_ROLE_PRINCIPAL_ID"]))
        if not self._dsn:
            raise ClientError("Definition operator configuration is missing.")
        self.pending=None

    def read(self):
        from .operator_persona_role import read_role_configuration
        with _connect(self._dsn) as conn:
            return read_role_configuration(conn,self.authority)

    def prepare(self,spec,revision):
        from .persona_role_contracts import ReplacePersonaRole
        if self.pending is not None:
            raise ClientError("Resolve or discard the prior role approval first.")
        change=ReplacePersonaRole(persona_id=self.authority.persona_id,request_id=uuid4(),
                                  expected_revision=revision,spec=spec)
        self.pending=PendingApproval("persona_role",str(change.request_id),_json(change.model_dump(mode="json")))
        return self.preview()

    def _pending(self):
        if self.pending is None:
            raise ClientError("No prepared role configuration approval.")
        return self.pending

    def preview(self):
        from .persona_role_contracts import ReplacePersonaRole
        from .operator_persona_role import preview_role_configuration
        p=self._pending()
        self.pending=replace(p,digest=None,review_json="{}")
        with _connect(self._dsn) as conn:
            result=preview_role_configuration(conn,self.authority,ReplacePersonaRole.model_validate_json(p.change_json))
        if (result.get("scope")!="SHARED_PERSONA_DEFINITION"
            or result.get("type")!="persona_role_preview"
            or result.get("persona_id")!=str(self.authority.persona_id)
            or result.get("principal_id")!=str(self.authority.principal_id)
            or result.get("audit_user_id")!=str(self.authority.user_id)
            or result.get("audit_instance_id")!=str(self.authority.instance_id)
            or _json(result.get("change"))!=p.change_json):
            raise ClientError("Role preview does not match exact operator scope and change.")
        digest=_digest(result.get("approval_sha256")) if result.get("expected_revision_matches") is True else None
        self.pending=replace(p,digest=digest,review_json=_json(result))
        return result

    def apply(self,*,confirmed=False):
        from .persona_role_contracts import ReplacePersonaRole
        from .operator_persona_role import apply_role_configuration
        p=self._pending()
        if confirmed is not True or p.digest is None:
            raise ClientError("Exact shared-definition confirmation required.")
        with _connect(self._dsn) as conn:
            return apply_role_configuration(conn,self.authority,ReplacePersonaRole.model_validate_json(p.change_json),
                                            confirmed_sha256=p.digest)

    def receipt(self,request_id=None):
        from .operator_persona_role import role_configuration_receipt
        rid=UUID(request_id if request_id is not None else self._pending().request_id)
        with _connect(self._dsn) as conn:
            return role_configuration_receipt(conn,self.authority,rid)

    def discard(self):
        self.pending=None


def _local_governance_authority(env):
    from .admin_configuration import LocalConfigurationAuthority
    dsn=env.get("PERSONA_ADMIN_DSN")
    if not dsn:
        raise ClientError("Operator database configuration is missing.")
    return dsn,LocalConfigurationAuthority(UUID(env["PERSONA_ADMIN_USER_ID"]),
        UUID(env["PERSONA_ADMIN_INSTANCE_ID"]),UUID(env["PERSONA_ADMIN_PRINCIPAL_ID"]))


def _governance_scope(value,auth,kind):
    if (value.get("type")!=kind or value.get("user_id")!=str(auth.user_id)
        or value.get("instance_id")!=str(auth.instance_id)
        or value.get("principal_id")!=str(auth.principal_id)
        or value.get("execution_authorized") is not False):
        raise ClientError("Operator response scope mismatch.")


def _governance_preview(pending,value,auth,kind,*,eligible):
    _governance_scope(value,auth,kind)
    if _json(value.get("change"))!=pending.change_json:
        raise ClientError("Operator preview content mismatch.")
    digest=_digest(value.get("approval_sha256"))
    return replace(pending,digest=digest if eligible else None,review_json=_json(value))


class RetentionAdmin:
    """Native client of the existing retention review owner, never an eraser."""
    def __init__(self,env):
        self._dsn,self.authority=_local_governance_authority(env)
        self.pending=None

    def list(self,*,after=None):
        from .operator_retention import list_retention_requests
        with _connect(self._dsn) as conn:
            value=list_retention_requests(conn,self.authority,after=UUID(str(after)) if after else None)
        _governance_scope(value,self.authority,"retention_requests")
        return value

    def plan(self,memory_id,erasure_request_id,requested_version):
        from .memory_erasure_contracts import MemoryErasurePlanRequest
        from .memory_erasure_planning import preview_memory_erasure_plan
        request=MemoryErasurePlanRequest(memory_id=UUID(str(memory_id)),
            erasure_request_id=UUID(str(erasure_request_id)),requested_version=requested_version)
        with _connect(self._dsn) as conn:
            value=preview_memory_erasure_plan(conn,self.authority,request)
        _governance_scope(value,self.authority,"memory_erasure_plan")
        if (value.get("request")!=request.model_dump(mode="json") or value.get("read_only") is not True
            or any(value.get(k) is not False for k in ("inventory_complete","erasure_authorized",
                "erasure_confirmed","propagation_complete","policy_enforced"))):
            raise ClientError("Unexpected Memory erasure planning semantics.")
        return value

    def prepare(self,memory_id,erasure_request_id,requested_version,review_revision,blocker,
                policy_ref=None,inventory_ref=None):
        from .retention_contracts import RetentionReview
        if self.pending is not None:
            raise ClientError("Resolve or discard the current retention draft.")
        change=RetentionReview(request_id=uuid4(),memory_id=UUID(str(memory_id)),
            erasure_request_id=UUID(str(erasure_request_id)),requested_version=requested_version,
            expected_review_revision=review_revision,blocker=blocker,
            policy_ref=UUID(str(policy_ref)) if policy_ref else None,
            inventory_ref=UUID(str(inventory_ref)) if inventory_ref else None)
        self.pending=PendingApproval("retention",str(change.request_id),_json(change.model_dump(mode="json")))
        return self.preview()

    def _pending(self):
        if self.pending is None:
            raise ClientError("No prepared retention review.")
        return self.pending

    def preview(self):
        from .retention_contracts import RetentionReview
        from .operator_retention import preview_retention_review
        p=self._pending()
        self.pending=replace(p,digest=None,review_json="{}")
        with _connect(self._dsn) as conn:
            value=preview_retention_review(conn,self.authority,RetentionReview.model_validate_json(p.change_json))
        if any(value.get(k) is not False for k in ("erasure_confirmed","policy_enforced","propagation_complete")):
            raise ClientError("Unexpected retention review semantics.")
        self.pending=_governance_preview(p,value,self.authority,"retention_review_preview",
            eligible=value.get("expected_revision_matches") is True
                and value.get("target",{}).get("status")=="PENDING_RETENTION_REVIEW")
        return value

    def apply(self,*,confirmed=False):
        from .retention_contracts import RetentionReview
        from .operator_retention import apply_retention_review
        p=self._pending()
        if confirmed is not True or not p.digest:
            raise ClientError("Exact eligible review and explicit confirmation required.")
        with _connect(self._dsn) as conn:
            return apply_retention_review(conn,self.authority,RetentionReview.model_validate_json(p.change_json),
                                          confirmed_sha256=p.digest)

    def receipt(self,request_id=None):
        from .operator_retention import read_retention_receipt
        rid=UUID(str(request_id if request_id else self._pending().request_id))
        with _connect(self._dsn) as conn:
            return read_retention_receipt(conn,self.authority,rid)

    def discard(self):
        self.pending=None


class PublishGrantAdmin:
    """Native withdrawal only, scoped by explicit trusted host configuration."""
    def __init__(self,env):
        self._dsn,self.authority=_local_governance_authority(env)
        self.pending=None

    def read(self):
        from .operator_publish_grant import read_publish_grant
        with _connect(self._dsn) as conn:
            value=read_publish_grant(conn,self.authority)
        _governance_scope(value,self.authority,"publish_grant")
        return value

    def prepare(self,persona_id,grant_id,expected_version):
        from .publish_grant_contracts import WithdrawPublishGrant
        if self.pending is not None:
            raise ClientError("Resolve or discard the current publishing withdrawal draft.")
        change=WithdrawPublishGrant(request_id=uuid4(),persona_id=UUID(str(persona_id)),
            grant_id=UUID(str(grant_id)),expected_version=expected_version)
        self.pending=PendingApproval("publish_grant",str(change.request_id),_json(change.model_dump(mode="json")))
        return self.preview()

    def _pending(self):
        if self.pending is None:
            raise ClientError("No prepared publishing withdrawal.")
        return self.pending

    def preview(self):
        from .publish_grant_contracts import WithdrawPublishGrant
        from .operator_publish_grant import preview_publish_grant
        p=self._pending()
        self.pending=replace(p,digest=None,review_json="{}")
        with _connect(self._dsn) as conn:
            value=preview_publish_grant(conn,self.authority,WithdrawPublishGrant.model_validate_json(p.change_json))
        self.pending=_governance_preview(p,value,self.authority,"publish_grant_preview",
            eligible=value.get("eligible") is True and value.get("expected_version_matches") is True
                and value.get("persona_id")==p.change["persona_id"]
                and value.get("templates_changed") is False)
        return value

    def apply(self,*,confirmed=False):
        from .publish_grant_contracts import WithdrawPublishGrant
        from .operator_publish_grant import apply_publish_grant_withdrawal
        p=self._pending()
        if confirmed is not True or not p.digest:
            raise ClientError("Exact eligible withdrawal and explicit confirmation required.")
        with _connect(self._dsn) as conn:
            return apply_publish_grant_withdrawal(conn,self.authority,WithdrawPublishGrant.model_validate_json(p.change_json),
                                                  confirmed_sha256=p.digest)

    def receipt(self,request_id=None):
        from .operator_publish_grant import read_publish_grant_receipt
        rid=UUID(str(request_id if request_id else self._pending().request_id))
        with _connect(self._dsn) as conn:
            return read_publish_grant_receipt(conn,self.authority,rid)

    def discard(self):
        self.pending=None


class GlobalHealthAdmin:
    """Distinct host-wide read-only authority; no scoped/admin fallback."""
    def __init__(self,env):
        self._dsn=env.get("PERSONA_GLOBAL_HEALTH_DSN")
        if not self._dsn or not env.get("PERSONA_GLOBAL_HEALTH_PRINCIPAL_ID"):
            raise ClientError("Explicit global health configuration required.")
        from .global_health import GlobalHealthAuthority
        self.authority=GlobalHealthAuthority(UUID(env["PERSONA_GLOBAL_HEALTH_PRINCIPAL_ID"]))

    def read(self,*,after=None,limit=50):
        from .global_health import read_global_health
        with _connect(self._dsn) as conn:
            return read_global_health(conn,self.authority,after=after,limit=limit)


class ProcedureRetryClient:
    """Exact owner command preview, separate genuine approval turn, no synthetic input."""
    def __init__(self,user):
        self._request=user._request
        self.pending=None
        self.approval_turn=None

    def prepare(self,source_operation_id,evidence_turn_id,evidence_quote):
        if self.pending is not None:
            raise ClientError("Resolve or discard the frozen retry draft first.")
        rid=str(uuid4())
        result=self._request({"action":"procedure_retry_preview","request_id":rid,
            "source_operation_id":str(UUID(source_operation_id)),"evidence_turn_id":str(UUID(evidence_turn_id)),
            "evidence_quote":evidence_quote})
        if result.get("type")!="procedure_retry_preview":
            return result
        from .specialized_retry_contracts import ApplyProcedureRetry
        from .procedure_contracts import procedure_approval_phrase
        cmd=ApplyProcedureRetry(action="procedure_retry_apply",command=result["command"]).command
        if (result.get("approval_phrase")!=procedure_approval_phrase(cmd)
            or result.get("execution_authorized") is not False
            or str(cmd.operation_id)!=rid or cmd.approval_turn_id is not None
            or str(cmd.evidence_turn_id)!=str(UUID(evidence_turn_id))
            or cmd.evidence_quote!=evidence_quote
            or str(cmd.instance_id)!=result.get("instance_id") or cmd.expected_generation!=result.get("generation")
            or str(getattr(cmd,"resume_from_operation_id",getattr(cmd,"retry_from_operation_id",None)))!=str(UUID(source_operation_id))):
            raise ClientError("Unexpected retry preview.")
        self.pending=PendingApproval("procedure_retry",str(cmd.operation_id),
                                     _json(cmd.model_dump(mode="json")),review_json=_json(result))
        return result

    def apply(self,approval_turn_id,*,confirmed=False):
        if confirmed is not True or self.pending is None:
            raise ClientError("Frozen retry and explicit confirmation required.")
        rid=str(UUID(approval_turn_id))
        if self.approval_turn is not None and self.approval_turn!=rid:
            raise ClientError("Use the exact original approval turn or discard the draft.")
        self.approval_turn=rid
        return self._request({"action":"procedure_retry_apply","command":{
            **self.pending.change,"approval_turn_id":rid}})

    def receipt(self,operation_id=None):
        if not operation_id and self.pending is None:
            raise ClientError("Enter an exact retry operation UUID.")
        rid=str(UUID(operation_id or self.pending.request_id))
        return self._request({"action":"procedure_retry_receipt","operation_id":rid})

    def discard(self):
        self.pending=None
        self.approval_turn=None


class DiagnosticRetentionAdmin:
    """Exact owner approval for collected diagnostics only; never Memory erasure."""
    def __init__(self,env):
        self._dsn,self.authority=_local_governance_authority(env)
        self.pending=None

    def read(self):
        from .diagnostic_retention import read_diagnostic_retention
        with _connect(self._dsn) as conn:
            value=read_diagnostic_retention(conn,self.authority)
        _governance_scope(value,self.authority,"diagnostic_retention_policy")
        return value

    def prepare(self,action,expected_revision,policy_ref,inventory_ref,authorization_ref,*,value):
        from .diagnostic_retention_contracts import CHANGE
        if self.pending is not None:
            raise ClientError("Resolve or discard the current diagnostic retention draft.")
        if action not in ("APPROVE_DIAGNOSTIC_RETENTION","ERASE_COLLECTED_DIAGNOSTICS"):
            raise ClientError("Select an exact diagnostic retention action.")
        fields={"max_age_seconds":value} if action=="APPROVE_DIAGNOSTIC_RETENTION" else {"through":value}
        change=CHANGE.validate_python(dict(action=action,request_id=uuid4(),expected_revision=expected_revision,
            policy_ref=UUID(str(policy_ref)),inventory_ref=UUID(str(inventory_ref)),
            authorization_ref=UUID(str(authorization_ref)),**fields))
        self.pending=PendingApproval("diagnostic_retention",str(change.request_id),_json(change.model_dump(mode="json")))
        return self.preview()

    def _pending(self):
        if self.pending is None:
            raise ClientError("No frozen diagnostic retention draft.")
        return self.pending

    def preview(self):
        from .diagnostic_retention_contracts import CHANGE
        from .diagnostic_retention import preview_diagnostic_retention
        p=self._pending()
        self.pending=replace(p,digest=None,review_json="{}")
        with _connect(self._dsn) as conn:
            value=preview_diagnostic_retention(conn,self.authority,CHANGE.validate_json(p.change_json))
        if (value.get("scope")!="COLLECTED_DIAGNOSTICS_LIVE_DATABASE_ONLY"
            or any(value.get(k) is not False for k in ("memory_erasure_confirmed","propagation_complete","external_references_verified"))):
            raise ClientError("Unexpected diagnostic retention semantics.")
        self.pending=_governance_preview(p,value,self.authority,"diagnostic_retention_preview",
            eligible=value.get("eligible") is True and value.get("expected_revision_matches") is True)
        return value

    def apply(self,*,confirmed=False):
        from .diagnostic_retention_contracts import CHANGE
        from .diagnostic_retention import apply_diagnostic_retention
        p=self._pending()
        if confirmed is not True or not p.digest:
            raise ClientError("Exact eligible diagnostic retention preview and explicit confirmation required.")
        with _connect(self._dsn) as conn:
            return apply_diagnostic_retention(conn,self.authority,CHANGE.validate_json(p.change_json),
                                              confirmed_sha256=p.digest)

    def receipt(self,request_id=None):
        from .diagnostic_retention import read_diagnostic_retention_receipt
        rid=UUID(str(request_id if request_id else self._pending().request_id))
        with _connect(self._dsn) as conn:
            return read_diagnostic_retention_receipt(conn,self.authority,rid)

    def discard(self):
        self.pending=None
