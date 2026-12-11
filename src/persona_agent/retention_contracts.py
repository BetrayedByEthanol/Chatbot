"""Bounded review of a pending user erasure request, not deletion authority."""
from typing import Literal
from uuid import UUID
from pydantic import Field,model_validator
from .model_registry_contracts import Contract

RetentionBlocker=Literal["POLICY_UNAPPROVED","COPY_INVENTORY_INCOMPLETE","OWNER_ERASURE_CONTRACT_MISSING"]

class RetentionReview(Contract):
    request_id:UUID
    memory_id:UUID
    erasure_request_id:UUID
    requested_version:int=Field(ge=1,le=2**63-2,strict=True)
    expected_review_revision:int=Field(ge=0,le=2**63-2,strict=True)
    blocker:RetentionBlocker
    policy_ref:UUID|None=None
    inventory_ref:UUID|None=None

    @model_validator(mode="after")
    def references_match_blocker(self):
        if (self.blocker=="POLICY_UNAPPROVED")!=(self.policy_ref is None):
            raise ValueError("policy reference must match policy review state")
        if self.blocker=="OWNER_ERASURE_CONTRACT_MISSING" and self.inventory_ref is None:
            raise ValueError("owner-contract blocker requires external inventory reference")
        return self
