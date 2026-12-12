"""Portable metadata-only checkpoint, not a backup or startup authorization."""
from typing import Annotated,Literal
from uuid import UUID
import hashlib
import json
from pydantic import Field,field_validator,model_validator
from .model_registry_contracts import Contract

RESTORE_SURFACES=(
    "memory_erasure_requests","memory_retention_reviews","memory_source_withdrawals",
    "memory_erasure_preparations","pending_memory_identities","pending_memory_revisions",
)
ROW_LIMIT=256
Digest=Annotated[str,Field(pattern=r"^[0-9a-f]{64}$")]

class RestoreSurfacePin(Contract):
    surface:Literal["memory_erasure_requests","memory_retention_reviews","memory_source_withdrawals",
                    "memory_erasure_preparations","pending_memory_identities","pending_memory_revisions"]
    count:int=Field(strict=True,ge=0,le=ROW_LIMIT)
    metadata_sha256:Digest

class MemoryRestoreCheckpoint(Contract):
    contract_version:Literal[1]=1
    user_id:UUID
    instance_id:UUID
    historical_revision:int=Field(strict=True,ge=0,le=2**63-1)
    pins:tuple[RestoreSurfacePin,...]=Field(min_length=len(RESTORE_SURFACES),max_length=len(RESTORE_SURFACES))

    @field_validator("contract_version",mode="before")
    @classmethod
    def exact_version(cls,value):
        if type(value) is not int:
            raise ValueError("exact checkpoint contract version required")
        return value

    @model_validator(mode="after")
    def exact_surfaces(self):
        if tuple(pin.surface for pin in self.pins)!=RESTORE_SURFACES:
            raise ValueError("checkpoint requires all exact ordered surfaces")
        return self

def metadata_digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(",",":"),
        ensure_ascii=True,allow_nan=False).encode("utf-8")).hexdigest()

def checkpoint_digest(checkpoint:MemoryRestoreCheckpoint):
    return metadata_digest({"domain":"memory.restore.checkpoint.v1",
                            "checkpoint":checkpoint.model_dump(mode="json")})
