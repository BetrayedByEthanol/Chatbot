"""Operator-attested retention governance; no command grants execution."""
from datetime import datetime,timezone
from typing import Annotated,Literal
from uuid import UUID
from pydantic import AwareDatetime,Field,StrictBool,TypeAdapter,field_validator,model_validator
from .model_registry_contracts import Contract
from .memory_removal_contracts import MemoryRemovalPlanRequest
from .memory_restore_contracts import Digest

Revision=Annotated[int,Field(strict=True,ge=0,le=2**63-2)]
Residual=Literal["RETAIN_REVIEWED","BLOCK_PENDING_REMEDIATION"]


class ResidualMetadataPolicy(Contract):
    # Explicit, per class; no assumed permission to retain arbitrary keys.
    idempotency_keys:Residual
    source_event_keys:Residual
    source_labels:Residual
    delivery_diagnostics:Residual
    consumer_identifiers:Residual
    opaque_identity_reservations:Residual
    request_fingerprints:Literal["CLEAR_ON_REVIEWED_RETIREMENT","BLOCK_PENDING_REMEDIATION"]

    def permits_review(self):
        return all(value!="BLOCK_PENDING_REMEDIATION" for value in self.model_dump().values())


class GovernanceChange(Contract):
    request_id:UUID
    expected_revision:Revision


class SetRetentionPolicy(GovernanceChange):
    action:Literal["SET_POLICY"]
    deployment_ref:UUID
    policy_ref:UUID
    legal_assessment_ref:UUID
    hold_inventory_ref:UUID
    metadata_assessment_ref:UUID
    hold_inventory_reviewed:StrictBool
    mode:Literal["BLOCK","ALLOW_EXACT_OWNER_REVIEW"]
    # Deployment chooses the age; this is not a general retention timer.
    minimum_request_age_seconds:int=Field(strict=True,ge=0,le=2**31-1)
    valid_until:AwareDatetime
    residual_metadata:ResidualMetadataPolicy

    @field_validator("valid_until",mode="before")
    @classmethod
    def timestamp_input(cls,value):
        if (not isinstance(value,(str,datetime))
                or (isinstance(value,str) and not any(c in value for c in ("T","t"," ")))):
            raise ValueError("explicit timezone-aware expiry required")
        return value

    @field_validator("valid_until")
    @classmethod
    def utc(cls,value):
        return value.astimezone(timezone.utc)


class PlaceRetentionHold(GovernanceChange):
    action:Literal["PLACE_HOLD"]
    hold_id:UUID
    memory_id:UUID|None  # None means whole scope; must be explicit.
    basis_ref:UUID


class ReleaseRetentionHold(GovernanceChange):
    action:Literal["RELEASE_HOLD"]
    hold_id:UUID
    memory_id:UUID|None
    basis_ref:UUID


class InvalidateOwnerApprovals(GovernanceChange):
    action:Literal["INVALIDATE_OWNER_APPROVALS"]
    basis_ref:UUID


GOVERNANCE_CHANGE=TypeAdapter(Annotated[
    SetRetentionPolicy|PlaceRetentionHold|ReleaseRetentionHold|InvalidateOwnerApprovals,
    Field(discriminator="action")])
GOVERNANCE_TYPES=(SetRetentionPolicy,PlaceRetentionHold,ReleaseRetentionHold,InvalidateOwnerApprovals)

DispositionKind=Literal["DIRECT_MEMORY_REMOVE","CANDIDATE_ARCHIVE","RECEIPT_RETIRE",
    "EVENT_RETIRE","EVENT_CLEAR_PAYLOAD","DELIVERY_RETIRE","OUTBOX_RETIRE"]


class OwnerDispositionReview(Contract):
    request_id:UUID
    target:MemoryRemovalPlanRequest
    expected_governance_revision:int=Field(strict=True,ge=1,le=2**63-2)
    kind:DispositionKind
    object_id:UUID
    candidate_origin:Literal["EXPLICIT_EXTRACTION","REVIEWED_MODEL"]|None=None
    owner_approval_ref:UUID
    metadata_review_ref:UUID
    expires_at:AwareDatetime

    @field_validator("expires_at",mode="before")
    @classmethod
    def timestamp_input(cls,value):
        if (not isinstance(value,(str,datetime))
                or (isinstance(value,str) and not any(c in value for c in ("T","t"," ")))):
            raise ValueError("explicit timezone-aware expiry required")
        return value

    @field_validator("expires_at")
    @classmethod
    def utc(cls,value):
        return value.astimezone(timezone.utc)

    @model_validator(mode="after")
    def exact_kind(self):
        if (self.kind=="CANDIDATE_ARCHIVE")!=(self.candidate_origin is not None):
            raise ValueError("candidate origin required only for candidate disposition")
        if self.kind=="DIRECT_MEMORY_REMOVE" and self.object_id!=self.target.memory_id:
            raise ValueError("direct removal binds exact Memory identity")
        if self.request_id in (self.target.erasure_request_id,self.target.preparation_request_id):
            raise ValueError("separate owner review identity required")
        return self


class OwnerDispositionPin(Contract):
    governance_revision:int=Field(strict=True,ge=1,le=2**63-1)
    policy_revision:int=Field(strict=True,ge=1,le=2**63-1)
    manifest_sha256:Digest
    object_sha256:Digest

    @model_validator(mode="after")
    def revision_order(self):
        if self.policy_revision>self.governance_revision:
            raise ValueError("policy revision newer than governance revision")
        return self
