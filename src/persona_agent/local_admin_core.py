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

    def read(self,view,*,private=False,target="",before=None):
        from .developer_cli import build_parser,_execute,_validate,_plain
        if not self.token:
            raise ClientError("Connect an inspection credential first.")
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
        elif view in ("trace-turn","trace-operation"):
            argv=["trace",TARGET_OPTIONS[view],str(UUID(target))]
        else:
            argv=["inspect",view]
            if view in VIEW_NAMES or view in ("events","background","alignment"):
                argv+=["--limit","50"]
            if view in TARGET_OPTIONS:
                identifier=str(int(target)) if view=="alignment" else str(UUID(target))
                argv += [TARGET_OPTIONS[view],identifier]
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
    "CORRECT_MEMORY_FROM_TURN","REJECT_REFLECTION","DISMISS_AFFECT","REQUEST_MEMORY_ERASURE")
USER_ACTIONS=GOAL_ACTIONS+OPERATION_ACTIONS
TARGET_KINDS=("TASK","OPERATION","CAPABILITY","MEMORY","REFLECTION","AFFECT")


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

    def _request(self,request):
        from .application_contracts import ApplicationEnvelope
        # Reject malformed/spoofed request locally; server still validates.
        validated=ApplicationEnvelope.model_validate({"token":self._token,"request":request})
        return self._send(validated.request.model_dump(mode="json"))

    def read(self,view,*,target="",kind="OPERATION"):
        requests={"status":{"action":"status"},"health":{"action":"operational_admin_health","limit":50},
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
        return self._request(request)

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
        if confirmed is not True:
            raise ClientError("Explicit presence confirmation required.")
        return self._request({"action":"presence","idempotency_key":str(uuid4())})

    def prepare_consent(self,principal,role,content_scope,ttl_seconds):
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
