"""Exact bounded bundle of independently recorded owner reviews."""
from typing import Literal
from uuid import UUID
from pydantic import Field,field_validator,model_validator
from .model_registry_contracts import Contract
from .memory_removal_contracts import MemoryRemovalPlanRequest
from .retention_governance_contracts import DispositionKind
from .memory_restore_contracts import Digest

BUNDLE_LIMIT=256


class DispositionObject(Contract):
    kind:DispositionKind
    object_id:UUID
    candidate_origin:Literal["EXPLICIT_EXTRACTION","REVIEWED_MODEL"]|None=None

    @model_validator(mode="after")
    def exact_origin(self):
        if (self.kind=="CANDIDATE_ARCHIVE")!=(self.candidate_origin is not None):
            raise ValueError("candidate origin required only for archive")
        return self

    def key(self):
        return self.kind,str(self.object_id),self.candidate_origin or ""


class DispositionBundleRequest(Contract):
    contract_version:Literal[1]=1
    request_id:UUID
    target:MemoryRemovalPlanRequest
    expected_governance_revision:int=Field(strict=True,ge=1,le=2**63-2)
    review_ids:tuple[UUID,...]=Field(max_length=BUNDLE_LIMIT)

    @field_validator("contract_version",mode="before")
    @classmethod
    def exact_version(cls,value):
        if type(value) is not int:
            raise ValueError("exact bundle contract version required")
        return value

    @field_validator("review_ids")
    @classmethod
    def canonical_reviews(cls,value):
        if len(set(value))!=len(value):
            raise ValueError("duplicate owner review identity")
        return tuple(sorted(value))

    @model_validator(mode="after")
    def separate_identity(self):
        if self.request_id in (self.target.erasure_request_id,self.target.preparation_request_id,*self.review_ids):
            raise ValueError("distinct bundle request identity required")
        return self


class DispositionBundlePin(Contract):
    governance_revision:int=Field(strict=True,ge=1,le=2**63-1)
    policy_revision:int=Field(strict=True,ge=1,le=2**63-1)
    manifest_sha256:Digest
    inventory_sha256:Digest
    reviews_sha256:Digest
    required_count:int=Field(strict=True,ge=1,le=BUNDLE_LIMIT)

    @model_validator(mode="after")
    def exact_revisions(self):
        if self.policy_revision>self.governance_revision:
            raise ValueError("policy revision newer than governance")
        return self
