"""Fixed user controls, never serialized actors, grants or scheduler commands."""
from typing import Annotated,Literal
from uuid import UUID
from pydantic import Field,TypeAdapter,field_validator
from .model_registry_contracts import Contract


class CancelTaskChange(Contract):
    action: Literal["CANCEL_TASK"]
    target_id: UUID
    expected_version: int=Field(ge=1,le=2**63-2,strict=True)


class CancelOperationChange(Contract):
    action: Literal["CANCEL_OPERATION"]
    target_id: UUID
    expected_version: int=Field(ge=0,le=2**63-2,strict=True)


class ResumeOperationChange(Contract):
    action: Literal["RESUME_OPERATION"]
    target_id: UUID
    expected_version: int=Field(ge=0,le=2**63-2,strict=True)


class CapabilityChange(Contract):
    action: Literal["ENABLE_CAPABILITY","DISABLE_CAPABILITY"]
    target_id: UUID
    expected_version: int=Field(ge=0,le=2**63-2,strict=True)


class PrivateInvalidationChange(Contract):
    action: Literal["RETRACT_MEMORY","REJECT_REFLECTION","DISMISS_AFFECT","REQUEST_MEMORY_ERASURE"]
    target_id: UUID
    expected_version: int=Field(ge=1,le=2**63-2,strict=True)


class CorrectMemoryFromTurn(Contract):
    action: Literal["CORRECT_MEMORY_FROM_TURN"]
    target_id: UUID
    expected_version: int=Field(ge=1,le=2**63-2,strict=True)
    evidence_turn_id: UUID


class RenamePersonaChange(Contract):
    action: Literal["RENAME_PERSONA"]
    target_id: UUID
    expected_version: int=Field(ge=0,le=2**63-2,strict=True)
    new_label: str=Field(min_length=1,max_length=80)

    @field_validator("new_label")
    @classmethod
    def normalize_label(cls,value):
        from .contracts import RenameInstanceCommand
        return RenameInstanceCommand.normalize_label(value)


class RevokeProcedureGrantChange(Contract):
    action: Literal["REVOKE_PROCEDURE_GRANT"]
    target_id: UUID
    expected_version: int=Field(ge=1,le=1,strict=True)


class RevokeResearchGrantChange(Contract):
    action: Literal["REVOKE_RESEARCH_GRANT","REVOKE_SYNTHESIS_GRANT"]
    target_id: UUID
    expected_version: int=Field(ge=1,le=1,strict=True)


class ResearchGrantCursor(Contract):
    kind: Literal["RESEARCH_GRANT","SYNTHESIS_GRANT"]
    target_id: UUID


Change=Annotated[CancelTaskChange|CancelOperationChange|ResumeOperationChange|CapabilityChange
                 |PrivateInvalidationChange|CorrectMemoryFromTurn|RenamePersonaChange|RevokeProcedureGrantChange|RevokeResearchGrantChange,
                 Field(discriminator="action")]
CHANGE=TypeAdapter(Change)


class PreviewOperationalChange(Contract):
    action: Literal["operational_admin_preview"]
    request_id: UUID
    change: Change


class ApproveOperationalChange(Contract):
    action: Literal["operational_admin_approve"]
    request_id: UUID
    approval_sha256: str=Field(pattern=r"^[0-9a-f]{64}$",min_length=64,max_length=64)


class ReadOperationalReceipt(Contract):
    action: Literal["operational_admin_receipt"]
    request_id: UUID


class ReadOperationalHealth(Contract):
    action: Literal["operational_admin_health"]
    limit: int=Field(default=50,ge=1,le=100,strict=True)
    after_grant: UUID|None=None
    after_research_grant: ResearchGrantCursor|None=None


class ReadOperationalTarget(Contract):
    action: Literal["operational_admin_read"]
    kind: Literal["TASK","OPERATION","CAPABILITY","MEMORY","REFLECTION","AFFECT","PERSONA","PROCEDURE_GRANT","RESEARCH_GRANT","SYNTHESIS_GRANT"]
    target_id: UUID


REQUEST=TypeAdapter(Annotated[PreviewOperationalChange|ApproveOperationalChange|
    ReadOperationalReceipt|ReadOperationalHealth|ReadOperationalTarget,Field(discriminator="action")])
