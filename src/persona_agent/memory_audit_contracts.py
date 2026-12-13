"""Opaque candidate decision projection, never approval or reconstructed command."""
from typing import Literal
from uuid import UUID
from pydantic import Field,model_validator
from .model_registry_contracts import Contract
from .memory_contracts import MemoryIdentitySnapshot

class CandidateDecisionSnapshot(Contract):
    origin:Literal["EXPLICIT_EXTRACTION","REVIEWED_MODEL"]
    candidate_id:UUID
    source_turn_id:UUID
    source_event_id:UUID
    target_memory_id:UUID
    target_version:int=Field(strict=True,ge=1,le=2**63-1)
    target_revision_event_id:UUID
    status:Literal["PENDING","ADMITTED","CORROBORATED","CONFLICT","STALE","APPROVED"]
    historical_only:Literal[True]=True
    approval_replay_authorized:Literal[False]=False

    @model_validator(mode="after")
    def valid_origin(self):
        # A linked model candidate must be APPROVED by its owner schema.
        # This is observed target lineage, not proof of the original decision
        # command, its author or its exact idempotency outcome.
        if self.origin=="REVIEWED_MODEL" and self.status!="APPROVED":
            raise ValueError("linked model candidate status inconsistent")
        return self


class CandidateDecisionHistory(Contract):
    """Exact historical mapping; no candidate body, approval or new admission."""
    identity:MemoryIdentitySnapshot
    decision:CandidateDecisionSnapshot
    storage_state:Literal["LIVE_PROJECTION","ARCHIVED"]

    @model_validator(mode="after")
    def exact_target(self):
        if (self.decision.target_memory_id!=self.identity.memory_id
                or self.decision.target_version>self.identity.version):
            raise ValueError("candidate history does not match target identity")
        return self
