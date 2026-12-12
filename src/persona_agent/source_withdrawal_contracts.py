"""Explicit whole-turn exclusion; no claim/span erasure or policy installation."""
from typing import Literal
from uuid import UUID
from pydantic import Field
from .model_registry_contracts import Contract

class WithdrawMemorySource(Contract):
    request_id:UUID
    memory_id:UUID
    erasure_request_id:UUID
    requested_version:int=Field(ge=1,le=2**63-2,strict=True)
    conversation_id:UUID
    source_turn_id:UUID
    expected_historical_revision:int=Field(ge=0,le=2**63-2,strict=True)
    disposition:Literal["WITHDRAW_ENTIRE_TURN"]
    authorization_ref:UUID
    disposition_ref:UUID
