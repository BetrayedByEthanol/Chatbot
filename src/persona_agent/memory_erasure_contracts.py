"""Read-only inventory of an exact existing pending Memory erasure request."""
from uuid import UUID
from pydantic import Field
from .model_registry_contracts import Contract

class MemoryErasurePlanRequest(Contract):
    memory_id:UUID
    erasure_request_id:UUID
    requested_version:int=Field(ge=1,le=2**63-2,strict=True)
