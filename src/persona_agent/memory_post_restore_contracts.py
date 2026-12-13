"""Version 2 exact scoped restoration evidence. Not a startup permit."""
from typing import Literal
from uuid import UUID
from pydantic import Field,field_validator,model_validator
from .model_registry_contracts import Contract
from .memory_restore_contracts import RESTORE_SURFACES,ROW_LIMIT,Digest,metadata_digest

POST_RESTORE_SURFACES=RESTORE_SURFACES+(
    "candidate_identity_reservations","candidate_decision_archives",
    "prepared_memory_receipts","prepared_journal_events",
    "prepared_event_outbox","prepared_event_deliveries","retention_schema",
)


class PostRestorePin(Contract):
    surface:Literal["memory_erasure_requests","memory_retention_reviews","memory_source_withdrawals",
        "memory_erasure_preparations","pending_memory_identities","pending_memory_revisions",
        "candidate_identity_reservations","candidate_decision_archives","prepared_memory_receipts",
        "prepared_journal_events","prepared_event_outbox","prepared_event_deliveries","retention_schema"]
    count:int=Field(strict=True,ge=0,le=ROW_LIMIT)
    metadata_sha256:Digest


class PostActivationRestoreCheckpoint(Contract):
    contract_version:Literal[2]=2
    user_id:UUID
    instance_id:UUID
    historical_revision:int=Field(strict=True,ge=0,le=2**63-1)
    pins:tuple[PostRestorePin,...]=Field(min_length=len(POST_RESTORE_SURFACES),
                                      max_length=len(POST_RESTORE_SURFACES))

    @field_validator("contract_version",mode="before")
    @classmethod
    def exact_version(cls,value):
        if type(value) is not int:
            raise ValueError("exact v2 checkpoint version required")
        return value

    @model_validator(mode="after")
    def exact_surfaces(self):
        if tuple(pin.surface for pin in self.pins)!=POST_RESTORE_SURFACES:
            raise ValueError("v2 requires all exact ordered restoration surfaces")
        return self


def post_checkpoint_digest(checkpoint:PostActivationRestoreCheckpoint):
    return metadata_digest({"domain":"memory.restore.checkpoint.v2",
                            "checkpoint":checkpoint.model_dump(mode="json")})
