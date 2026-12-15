"""ADM-4B web boundary for the existing authenticated operational owner.

Separate action-specific browser binding. The owner remains authoritative
for scope, version, approval expiry, safe resume and idempotent receipts.
"""
from datetime import datetime
import hashlib
import hmac
from typing import Literal
from uuid import UUID

from pydantic import Field, StrictBool, model_validator

from .model_registry_contracts import Contract
from .operational_admin_contracts import CancelTaskChange, CancelOperationChange, ResumeOperationChange

Action = Literal["CANCEL_TASK","CANCEL_OPERATION","RESUME_OPERATION"]
HEX = r"^[0-9a-f]{64}$"
VERSION = r"^(0|[1-9][0-9]{0,18})$"


class Change(Contract):
    action: Action
    target_id: UUID
    expected_version: str = Field(pattern=VERSION)

    @model_validator(mode="after")
    def owner_contract(self):
        self.owner_change()
        return self

    def owner_change(self):
        cls={"CANCEL_TASK":CancelTaskChange,"CANCEL_OPERATION":CancelOperationChange,
             "RESUME_OPERATION":ResumeOperationChange}[self.action]
        return cls(action=self.action,target_id=self.target_id,expected_version=int(self.expected_version))


class TargetRequest(Contract):
    kind: Literal["TASK","OPERATION"]
    target_id: UUID


class Target(Contract):
    kind: Literal["TASK","OPERATION"]
    target_id: UUID
    status: str
    version: str = Field(pattern=VERSION)
    task_id: UUID | None = None
    effect_class: str | None = None
    effect_status: str | None = None
    origin: str | None = None
    execution_policy: str | None = None
    attempt_count: int | None = None
    max_attempts: int | None = None
    deadline: datetime | None = None
    has_checkpoint: bool | None = None
    has_result: bool | None = None


def target_projection(raw,kind,target_id):
    """Fixed metadata only; never return owner result/checkpoint content."""
    key="task_id" if kind=="TASK" else "operation_id"
    if UUID(str(raw[key]))!=target_id or type(raw["version"]) is not int:
        raise ValueError("unexpected owner target")
    fields={k:raw.get(k) for k in ("task_id","effect_class","effect_status","origin",
        "execution_policy","attempt_count","max_attempts","deadline","has_checkpoint","has_result")}
    return Target(kind=kind,target_id=target_id,status=raw["status"],version=str(raw["version"]),**fields)


def kind_for(change):
    return "TASK" if change.action=="CANCEL_TASK" else "OPERATION"


class PreviewRequest(Contract):
    request_id: UUID
    change: Change


class Preview(Contract):
    type: Literal["operational_admin_preview"]
    request_id: UUID
    instance_id: UUID
    change: Change
    target: Target
    approval_sha256: str = Field(pattern=HEX)
    preview_binding: str = Field(pattern=HEX)
    expires_at: datetime
    expected_version_matches: StrictBool
    execution_authorized: Literal[False]
    owner_validation: Literal["PENDING_APPROVAL"]
    semantics: str


class ReceiptRequest(PreviewRequest):
    approval_sha256: str = Field(pattern=HEX)
    preview_binding: str = Field(pattern=HEX)


class ApproveRequest(ReceiptRequest):
    confirmed: StrictBool


class Receipt(Contract):
    type: Literal["operational_admin_receipt"]
    request_id: UUID
    action: Action
    target_id: UUID
    result_version: str = Field(pattern=VERSION)
    result_status: str
    current_version: str = Field(pattern=VERSION)
    current_status: str
    event_id: UUID
    approved_at: datetime
    approval_source: Literal["AUTHENTICATED_APPLICATION"]
    replayed: StrictBool
    execution_authorized: Literal[False]
    operation_stop_confirmed: StrictBool


class Pending(Contract):
    type: Literal["operational_admin_receipt"]
    request_id: UUID
    status: Literal["PENDING","EXPIRED"]
    execution_authorized: Literal[False]


def receipt_projection(raw,request):
    if "status" in raw:
        result=Pending.model_validate(raw)
    else:
        if any(type(raw[k]) is not int for k in ("result_version","current_version")):
            raise ValueError("invalid owner version")
        result=Receipt.model_validate({**raw,"result_version":str(raw["result_version"]),
            "current_version":str(raw["current_version"])})
        allowed={"CANCEL_TASK":{"CANCELLED"},"CANCEL_OPERATION":{"CANCELLED","CANCEL_REQUESTED","OUTCOME_UNKNOWN"},
                 "RESUME_OPERATION":{"QUEUED"}}
        if (result.action!=request.change.action or result.target_id!=request.change.target_id
            or result.result_status not in allowed[result.action]
            or result.operation_stop_confirmed!=(result.action=="CANCEL_OPERATION" and result.current_status=="CANCELLED")):
            raise ValueError("unexpected owner receipt")
    if result.request_id!=request.request_id:
        raise ValueError("unexpected owner receipt ID")
    return result


def action_binding(key,nonce,request_id,change,digest):
    # Separate from rename, lifecycle and configuration preview bindings.
    # No server-side duplicate approval store. Bind exact action, target,
    # revision, request ID, browser handle and the authoritative owner digest.
    message=(f"execution-action.v1:{nonce}:{request_id}:{change.action}:"
             f"{change.target_id}:{change.expected_version}:{digest}")
    return hmac.new(key,message.encode("ascii"),hashlib.sha256).hexdigest()


def preview_projection(raw,request,instance_id,key,nonce):
    if raw.get("type")=="operational_admin_receipt":
        result=receipt_projection(raw,request)
        if not isinstance(result,Receipt):
            raise ValueError("unexpected pending receipt")
        return result
    if (UUID(str(raw["request_id"]))!=request.request_id or UUID(str(raw["instance_id"]))!=instance_id
        or raw["change"]!=request.change.owner_change().model_dump(mode="json")
        or raw["status"]!="PENDING"):
        raise ValueError("unexpected owner preview")
    target=target_projection(raw["target"],kind_for(request.change),request.change.target_id)
    if raw["expected_version_matches"]!=(target.version==request.change.expected_version):
        raise ValueError("unexpected owner version match")
    digest=raw["approval_sha256"]
    return Preview(type=raw["type"],request_id=request.request_id,instance_id=instance_id,
        change=request.change,target=target,approval_sha256=digest,
        preview_binding=action_binding(key,nonce,request.request_id,request.change,digest),
        expires_at=raw["expires_at"],expected_version_matches=raw["expected_version_matches"],
        execution_authorized=raw["execution_authorized"],owner_validation=raw["owner_validation"],
        semantics=raw["semantics"])
