"""Explicit local policy and erasure commands for one non-authoritative sink."""
from datetime import datetime,timezone
from typing import Annotated,Literal
from uuid import UUID
from pydantic import AwareDatetime,Field,TypeAdapter,field_validator
from .model_registry_contracts import Contract

class DiagnosticRetentionCommand(Contract):
    request_id:UUID
    expected_revision:int=Field(ge=0,le=2**63-2,strict=True)
    policy_ref:UUID
    inventory_ref:UUID
    authorization_ref:UUID

class ApproveDiagnosticRetention(DiagnosticRetentionCommand):
    action:Literal["APPROVE_DIAGNOSTIC_RETENTION"]
    max_age_seconds:int=Field(ge=1,le=900,strict=True)

class EraseCollectedDiagnostics(DiagnosticRetentionCommand):
    action:Literal["ERASE_COLLECTED_DIAGNOSTICS"]
    expected_revision:int=Field(ge=1,le=2**63-2,strict=True)
    through:AwareDatetime

    @field_validator("through",mode="before")
    @classmethod
    def explicit_timestamp(cls,value):
        if isinstance(value,str):
            value=datetime.fromisoformat(value)
        if not isinstance(value,datetime) or value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("explicit offset-aware timestamp required")
        return value

    @field_validator("through")
    @classmethod
    def utc(cls,value):
        return value.astimezone(timezone.utc)

CHANGE=TypeAdapter(Annotated[ApproveDiagnosticRetention|EraseCollectedDiagnostics,Field(discriminator="action")])
