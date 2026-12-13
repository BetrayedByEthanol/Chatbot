"""Reserved direct owner effect receipt; never an erasure/completion permit."""
from typing import Literal
from uuid import UUID
from pydantic import Field,model_validator,field_validator
from .model_registry_contracts import Contract
from .memory_removal_contracts import DirectMemoryRemovalCounts
from .memory_disposition_bundle_contracts import DispositionBundleRequest
from .memory_restore_contracts import Digest


class MemoryOwnerEffectsReceipt(Contract):
    contract_version:Literal[2]=2
    user_id:UUID
    instance_id:UUID
    principal_id:UUID
    bundle:DispositionBundleRequest
    manifest_sha256:Digest
    bundle_approval_sha256:Digest
    affected_counts:DirectMemoryRemovalCounts
    disposition_count:int=Field(strict=True,ge=1,le=256)
    previous_historical_revision:int=Field(strict=True,ge=0,le=2**63-2)
    final_historical_revision:int=Field(strict=True,ge=1,le=2**63-1)
    postcondition_sha256:Digest
    event_id:UUID
    logical_owner_removal_committed:Literal[False]=False
    transaction_commit_authorized:Literal[False]=False
    erasure_confirmed:Literal[False]=False
    propagation_complete:Literal[False]=False
    physical_erasure_confirmed:Literal[False]=False

    @field_validator("contract_version",mode="before")
    @classmethod
    def exact_version(cls,value):
        if type(value) is not int:
            raise ValueError("exact effect receipt version required")
        return value

    @model_validator(mode="before")
    @classmethod
    def exact_flags(cls,value):
        if isinstance(value,dict):
            for name in ("logical_owner_removal_committed","transaction_commit_authorized",
                         "erasure_confirmed","propagation_complete","physical_erasure_confirmed"):
                if name in value and type(value[name]) is not bool:
                    raise ValueError("effect flags must be booleans")
        return value

    @model_validator(mode="after")
    def exact_effects(self):
        if (self.affected_counts.memory_revisions!=self.bundle.target.requested_version
                or self.disposition_count!=len(self.bundle.review_ids)
                or self.previous_historical_revision!=self.bundle.target.expected_historical_revision
                or self.final_historical_revision<=self.previous_historical_revision):
            raise ValueError("effect receipt does not match exact bundle and advancing historical fence")
        return self
