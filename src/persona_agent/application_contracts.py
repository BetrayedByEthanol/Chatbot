"""Untrusted application input: explicit allowlist, no serialized actors."""
from enum import StrEnum
from typing import Annotated,Literal
from uuid import UUID

from pydantic import BaseModel,ConfigDict,Field,SecretStr,field_validator
from .lifecycle_admin_contracts import ListLifecycle,PreviewLifecycle,ApproveLifecycle,ReadLifecycleReceipt
from .admin_goal_contracts import (
    PreviewGoalChange,ApproveGoalChange,ReadGoalReceipt,ListAdminGoals,ReadAdminGoal,ListAdminArbitrations,
)


from .operational_admin_contracts import (
    PreviewOperationalChange,ApproveOperationalChange,ReadOperationalReceipt,
    ReadOperationalHealth,ReadOperationalTarget,
)


from .specialized_retry_contracts import PreviewProcedureRetry,ApplyProcedureRetry,ReadProcedureRetryReceipt


class ApplicationRequest(BaseModel):
    model_config=ConfigDict(extra="forbid",frozen=True)


class SubmitText(ApplicationRequest):
    action:Literal["message"]
    text:str=Field(min_length=1,max_length=12000)
    idempotency_key:str=Field(min_length=1,max_length=128)

    @field_validator("text","idempotency_key")
    @classmethod
    def valid_text(cls,value):
        if not value.strip() or "\x00" in value:
            raise ValueError("invalid input")
        return value


class ResumeText(ApplicationRequest):
    action:Literal["resume"]
    turn_id:UUID


class AcknowledgeText(ApplicationRequest):
    action:Literal["ack"]
    response_id:UUID


class ReadStatus(ApplicationRequest):
    action:Literal["status"]


class RecordPresence(ApplicationRequest):
    action:Literal["presence"]
    idempotency_key:str=Field(min_length=1,max_length=128)


    @field_validator("idempotency_key")
    @classmethod
    def valid_key(cls,value):
        if not value.strip() or "\x00" in value:
            raise ValueError("invalid key")
        return value


class InspectionContent(StrEnum):
    CONVERSATION="CONVERSATION"
    MEMORY="MEMORY"
    COGNITION="COGNITION"
    AFFECT="AFFECT"
    RELATIONSHIP="RELATIONSHIP"
    WORKFLOW="WORKFLOW"
    MODEL_IO="MODEL_IO"


class ApproveInspection(ApplicationRequest):
    # Explicit UI-confirmed action, not an instruction inferred from chat.
    action:Literal["approve_inspection"]
    request_id:UUID
    principal_id:UUID
    role:Literal["USER","OBSERVER","ADMINISTRATOR","DEVELOPER"]
    content_scope:InspectionContent
    ttl_seconds:int=Field(strict=True,ge=1,le=900)
    private_export:bool=Field(default=False,strict=True)
    private_capture:bool=Field(default=False,strict=True)


class RevokeInspection(ApplicationRequest):
    action:Literal["revoke_inspection"]
    grant_id:UUID


class ApplicationEnvelope(BaseModel):
    model_config=ConfigDict(extra="forbid",frozen=True)
    token:SecretStr
    request:Annotated[
        SubmitText|ResumeText|AcknowledgeText|ReadStatus|RecordPresence|ApproveInspection|RevokeInspection
        |PreviewGoalChange|ApproveGoalChange|ReadGoalReceipt|ListAdminGoals|ReadAdminGoal|ListAdminArbitrations
        |PreviewOperationalChange|ApproveOperationalChange|ReadOperationalReceipt
        |ReadOperationalHealth|ReadOperationalTarget
        |PreviewProcedureRetry|ApplyProcedureRetry|ReadProcedureRetryReceipt
        |ListLifecycle|PreviewLifecycle|ApproveLifecycle|ReadLifecycleReceipt,
        Field(discriminator="action"),
    ]
