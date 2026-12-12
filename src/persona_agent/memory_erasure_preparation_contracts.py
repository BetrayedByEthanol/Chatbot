"""Preparation authority is not erasure authority or a completed tombstone."""
from typing import Literal
from uuid import UUID
from pydantic import Field
from .model_registry_contracts import Contract

class PrepareMemoryErasure(Contract):
    request_id:UUID
    memory_id:UUID
    erasure_request_id:UUID
    requested_version:int=Field(ge=1,le=2**63-2,strict=True)
    expected_review_revision:int=Field(ge=1,le=2**63-2,strict=True)
    expected_historical_revision:int=Field(ge=0,le=2**63-2,strict=True)
    policy_ref:UUID
    inventory_ref:UUID
    authorization_ref:UUID
    action:Literal["PREPARE_MEMORY_ERASURE"]
    identity_disposition:Literal["RESERVE_EXISTING_IDENTITY"]
