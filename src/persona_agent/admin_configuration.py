"""F5a trusted local configuration facade; NOT an inspection or user actor.

The OS/runtime operator is the trust boundary. Only trusted host ingress
constructs LocalConfigurationAuthority, never a request body or bearer.
Both supported changes are user-wide platform configuration, not user goal
approval, tool permission or persona lifecycle commands.
"""
from dataclasses import dataclass
import hashlib
import hmac
import json
from typing import Annotated, Literal
from uuid import UUID

from psycopg.rows import dict_row
from pydantic import Field, TypeAdapter

from .budget_contracts import ReplaceBudgets
from .execution_budgets import (
    BUDGET_OPERATOR, current_budget, lock_budget_owner, _replace_budgets_in_transaction,
)
from .lifecycle import TrustedPlatformActor
from .model_registry import REGISTRY_OPERATOR, _current, _scope, _replace_registry_in_transaction
from .model_registry_contracts import Contract, ReplaceRegistry
from .operation_contracts import require_idle
from .runtime import PermissionDenied, IdempotencyConflict, VersionConflict


@dataclass(frozen=True,slots=True)
class LocalConfigurationAuthority:
    user_id: UUID
    instance_id: UUID
    principal_id: UUID


class RegistryChange(Contract):
    action: Literal["REPLACE_REGISTRY"]
    command: ReplaceRegistry


class BudgetChange(Contract):
    action: Literal["REPLACE_BUDGETS"]
    command: ReplaceBudgets


ConfigurationChange = Annotated[RegistryChange | BudgetChange, Field(discriminator="action")]
CHANGE = TypeAdapter(ConfigurationChange)


class ConfigurationReceipt(Contract):
    request_id: UUID
    user_id: UUID
    instance_id: UUID
    principal_id: UUID
    action: Literal["REPLACE_REGISTRY","REPLACE_BUDGETS"]
    approval_sha256: str
    owner_revision: int
    owner_event_id: UUID
    current_revision: int
    replayed: bool = False
    execution_authorized: Literal[False] = False


def _authority(authority):
    if type(authority) is not LocalConfigurationAuthority or any(
            type(value) is not UUID for value in (authority.user_id,authority.instance_id,
                                                authority.principal_id)):
        raise PermissionDenied("trusted local configuration authority required")


def _validated(authority, change):
    _authority(authority)
    if type(change) not in (RegistryChange,BudgetChange):
        raise TypeError("expected fixed configuration action")
    change=CHANGE.validate_json(change.model_dump_json())
    if change.command.instance_id!=authority.instance_id:
        raise PermissionDenied("configuration audit scope unavailable")
    return change


def _digest(authority,change):
    envelope={"version":1,"user_id":str(authority.user_id),
              "instance_id":str(authority.instance_id),"principal_id":str(authority.principal_id),
              "change":change.model_dump(mode="json")}
    return hashlib.sha256(json.dumps(envelope,sort_keys=True,separators=(",",":"),
                                     allow_nan=False).encode()).hexdigest()


def _owner(action):
    if action=="REPLACE_REGISTRY":
        return REGISTRY_OPERATOR,_current,_replace_registry_in_transaction,"model_registry_revisions"
    if action=="REPLACE_BUDGETS":
        return BUDGET_OPERATOR,current_budget,_replace_budgets_in_transaction,"execution_budget_revisions"
    raise ValueError("unsupported configuration action")


def list_configuration_scopes(connection,authority):
    """Local operator discovery only; does not select or activate a persona."""
    require_idle(connection)
    _authority(authority)
    with connection.transaction(),connection.cursor(row_factory=dict_row) as cur:
        _scope(cur,authority.user_id,authority.instance_id)
        cur.execute("""SELECT i.id AS instance_id,i.persona_id,i.version,
                       coalesce(s.mode,'INACTIVE') AS mode
                       FROM persona_instances i LEFT JOIN persona_selection s
                       ON s.user_id=i.user_id AND s.instance_id=i.id
                       WHERE i.user_id=%s ORDER BY i.id LIMIT 129""",(authority.user_id,))
        rows=cur.fetchall()
        return {"records":[dict(row) for row in rows[:128]],"truncated":len(rows)>128,
                "audit_instance_id":authority.instance_id,"selection_changed":False}


def read_configuration(connection,authority):
    require_idle(connection)
    _authority(authority)
    with connection.transaction(),connection.cursor(row_factory=dict_row) as cur:
        _scope(cur,authority.user_id,authority.instance_id)
        return {"scope":"USER_WIDE","audit_instance_id":authority.instance_id,
                "registry":_current(cur,authority.user_id).model_dump(mode="json"),
                "budgets":current_budget(cur,authority.user_id).model_dump(mode="json")}


def preview_configuration(connection,authority,change):
    require_idle(connection)
    change=_validated(authority,change)
    _,read,_,_=_owner(change.action)
    with connection.transaction(),connection.cursor(row_factory=dict_row) as cur:
        _scope(cur,authority.user_id,authority.instance_id)
        revision=read(cur,authority.user_id).revision
    return {"scope":"USER_WIDE","user_id":authority.user_id,
            "audit_instance_id":authority.instance_id,"principal_id":authority.principal_id,
            "change":change.model_dump(mode="json"),"approval_sha256":_digest(authority,change),
            "current_revision":revision,"expected_revision_matches":revision==change.command.expected_revision,
            "owner_validation":"PENDING_APPLY","execution_authorized":False}


def _receipt(row,read,cur,*,replayed):
    return ConfigurationReceipt(request_id=row["request_id"],user_id=row["user_id"],
        instance_id=row["instance_id"],principal_id=row["principal_id"],action=row["action"],
        approval_sha256=row["approval_sha256"],owner_revision=row["owner_revision"],
        owner_event_id=row["owner_event_id"],current_revision=read(cur,row["user_id"]).revision,
        replayed=replayed)


def _prior(cur,authority,request_id):
    cur.execute("""SELECT * FROM admin_configuration_receipts
                   WHERE user_id=%s AND request_id=%s""",(authority.user_id,request_id))
    row=cur.fetchone()
    if row is not None and (row["instance_id"]!=authority.instance_id
                           or row["principal_id"]!=authority.principal_id):
        raise PermissionDenied("configuration receipt unavailable")
    return row


def configuration_receipt(connection,authority,request_id):
    require_idle(connection)
    _authority(authority)
    if type(request_id) is not UUID:
        raise ValueError("invalid configuration request id")
    with connection.transaction(),connection.cursor(row_factory=dict_row) as cur:
        _scope(cur,authority.user_id,authority.instance_id)
        row=_prior(cur,authority,request_id)
        if row is None:
            raise PermissionDenied("configuration receipt unavailable")
        _,read,_,_=_owner(row["action"])
        return _receipt(row,read,cur,replayed=False)


def apply_configuration(connection,authority,change,*,confirmed_sha256,expected_registry_revision=None):
    """Exact approval + owner mutation + audit receipt in one transaction.

    The digest binds the action, principal, target and expected revision; it
    is not a secret or independently authenticated user consent. Owner checks
    are still authoritative, and no new operation is admitted here.
    """
    require_idle(connection)
    change=_validated(authority,change)
    digest=_digest(authority,change)
    if type(confirmed_sha256) is not str or len(confirmed_sha256)!=64 or not confirmed_sha256.isascii() or not hmac.compare_digest(digest,confirmed_sha256):
        raise PermissionDenied("exact configuration approval required")
    source,read,apply,table=_owner(change.action)
    uid,iid=authority.user_id,authority.instance_id
    command=change.command
    if expected_registry_revision is not None and (
            change.action!="REPLACE_BUDGETS" or type(expected_registry_revision) is not int
            or not 0<=expected_registry_revision<=2**63-1):
        raise ValueError("invalid budget registry fence")
    with connection.transaction(),connection.cursor(row_factory=dict_row) as cur:
        lock_budget_owner(cur,uid)
        _scope(cur,uid,iid)
        row=_prior(cur,authority,command.request_id)
        if row is not None:
            if row["action"]!=change.action or row["approval_sha256"]!=digest:
                raise IdempotencyConflict("configuration request reused")
            return _receipt(row,read,cur,replayed=True)
        # A browser budget preview also pins the model configuration it
        # reviewed. Check under the same user lock as replacement/admission.
        # Historical exact receipts above do not require renewed authority.
        if expected_registry_revision is not None and _current(cur,uid).revision!=expected_registry_revision:
            raise VersionConflict("model registry changed since budget preview")
        # Fixed owner table names only. A prior direct provisioning receipt
        # must not be retroactively relabeled as administrative approval.
        cur.execute(f"SELECT 1 FROM {table} WHERE user_id=%s AND request_id=%s",
                    (uid,command.request_id))
        if cur.fetchone() is not None:
            raise IdempotencyConflict("request already used outside administration")
        result=apply(cur,TrustedPlatformActor(user_id=uid,source_id=source),command)
        cur.execute(f"""SELECT event_id FROM {table}
                       WHERE user_id=%s AND revision=%s AND request_id=%s""",
                    (uid,result.revision,command.request_id))
        event_id=cur.fetchone()["event_id"]
        cur.execute("""INSERT INTO admin_configuration_receipts
                       (user_id,instance_id,request_id,principal_id,action,approval_sha256,
                        owner_revision,owner_event_id)
                       VALUES(%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *""",
                    (uid,iid,command.request_id,authority.principal_id,change.action,digest,
                     result.revision,event_id))
        return _receipt(cur.fetchone(),read,cur,replayed=False)
