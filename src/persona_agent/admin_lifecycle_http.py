"""ADM-1C: fixed lifecycle HTTP shapes and owner response validation."""
from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, SecretStr, StrictBool, field_validator
import re

from .lifecycle_admin_contracts import LifecycleChange

HEX = r"^[0-9a-f]{64}$"


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)


class PersonaRow(Contract):
    instance_id: UUID
    label: str | None
    mode: Literal["FOREGROUND", "BACKGROUND", "INACTIVE"]


class LifecycleList(Contract):
    type: Literal["lifecycle_list"]
    instance_id: UUID
    generation: int = Field(ge=1)
    mode: Literal["FOREGROUND", "BACKGROUND"]
    presence_revision: int = Field(ge=0)
    background_epoch: int = Field(ge=0)
    records: list[PersonaRow] = Field(max_length=50)
    next_after_instance: UUID | None
    execution_authorized: Literal[False]


class ListRequest(Contract):
    after_instance: UUID | None = None


class PreviewRequest(Contract):
    request_id: UUID
    change: LifecycleChange


class LifecyclePreview(Contract):
    type: Literal["lifecycle_preview"]
    status: Literal["PENDING"]
    request_id: UUID
    instance_id: UUID
    generation: int
    change: LifecycleChange
    target_label: str | None
    approval_sha256: str = Field(pattern=HEX)
    expires_at: datetime
    owner_validation: Literal["PENDING_APPROVAL"]
    execution_authorized: Literal[False]
    credential_delivery: Literal["NEW_BEARER_ONCE", "UNCHANGED"]
    preview_binding: str = Field(pattern=HEX)


class ReceiptRequest(Contract):
    request_id: UUID
    approval_sha256: str = Field(pattern=HEX)
    preview_binding: str = Field(pattern=HEX)


class ApproveRequest(ReceiptRequest):
    confirmed: StrictBool


class LifecycleReceipt(Contract):
    type: Literal["lifecycle_receipt"]
    request_id: UUID
    change: LifecycleChange
    source_instance_id: UUID
    source_generation: int
    status: Literal["PENDING", "COMMITTED", "EXPIRED"]
    expires_at: datetime
    execution_authorized: Literal[False]
    replayed: StrictBool
    event_id: UUID | None = None
    approved_at: datetime | None = None
    instance_id: UUID | None = None
    generation: int | None = None
    mode: Literal["FOREGROUND", "BACKGROUND"] | None = None
    presence_revision: int | None = None
    background_epoch: int | None = None
    reconnect_required: bool | None = None
    successor_session_id: UUID | None = None
    successor_conversation_id: UUID | None = None
    successor_expires_at: datetime | None = None
    credential_delivery: Literal["ISSUED_ONCE_NOT_RETRIEVABLE"] | None = None


class Successor(Contract):
    token: SecretStr

    @field_validator("token")
    @classmethod
    def valid_token(cls, value):
        if not re.fullmatch(r"[A-Za-z0-9_-]{43}", value.get_secret_value()):
            raise ValueError("invalid successor credential")
        return value

    session_id: UUID
    conversation_id: UUID
    expires_at: datetime


class LifecycleApproval(Contract):
    receipt: LifecycleReceipt
    session_instance_id: UUID | None
    # True only if a fresh owner-issued successor was adopted in this browser.
    successor_adopted: bool
