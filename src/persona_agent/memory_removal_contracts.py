"""Direct Memory owner removal contract; no destructive execution authority."""
from typing import Annotated,Literal
from uuid import UUID

from pydantic import Field,model_validator
from .model_registry_contracts import Contract

CONTRACT_VERSION=1
# Leaf before parent; retain all parent/revision opaque keys. No SQL or
# caller-controlled relation/action/column selector is accepted.
REMOVAL_SEQUENCE=(
    ("memory_meaning_associations","REMOVE_LINKED_ROWS"),
    ("memory_meaning_components","REMOVE_LINKED_ROWS"),
    ("memory_claim_support","REMOVE_LINKED_ROWS"),
    ("memory_extraction_candidates","REMOVE_LINKED_ROWS"),
    ("memory_model_candidates","REMOVE_LINKED_ROWS"),
    ("memory_entity_evidence_links","REMOVE_LINKED_ROWS"),
    ("memory_revisions","CLEAR_CONTENT_KEEP_REVISION"),
    ("memory_records","CLEAR_CONTENT_KEEP_IDENTITY"),
)
# Exact internal owner link columns; never inferred from an arbitrary
# relation name or caller-supplied selector. The content clear lists match
# the reserved shape in migration 0144.
_LINK_COLUMNS={"memory_extraction_candidates":"target_memory_id",
               "memory_model_candidates":"approved_memory_id"}
_CLEAR_FIELDS={
    "memory_revisions":("value_text","confidence","source_turn_at","source_quote","source_id"),
    "memory_records":("memory_kind","subject_key","predicate_key","value_text","confidence",
                      "epistemic_status","privacy_class","source_turn_at","source_quote",
                      "source_id","expires_at"),
}
Count=Annotated[int,Field(strict=True,ge=0,le=256)]
Revision=Annotated[int,Field(strict=True,ge=0,le=2**63-2)]

class MemoryRemovalPlanRequest(Contract):
    memory_id:UUID
    erasure_request_id:UUID
    requested_version:int=Field(strict=True,ge=1,le=256)
    preparation_request_id:UUID
    expected_review_revision:int=Field(strict=True,ge=1,le=2**63-2)
    expected_historical_revision:Revision

class DirectMemoryRemovalCounts(Contract):
    memory_records:Literal[1]
    memory_revisions:int=Field(strict=True,ge=1,le=256)
    memory_meaning_associations:Count
    memory_meaning_components:Count
    memory_claim_support:Count
    memory_extraction_candidates:Count
    memory_model_candidates:Count
    memory_entity_evidence_links:Count

    @model_validator(mode="before")
    @classmethod
    def reject_boolean_parent(cls,value):
        if isinstance(value,dict) and type(value.get("memory_records")) is not int:
            raise ValueError("one exact parent row required")
        return value

    def sequence(self):
        return tuple({"relation":relation,"disposition":disposition,
                      "scope_columns":["user_id","instance_id",_LINK_COLUMNS.get(relation,"memory_id")],
                      "clear_fields":list(_CLEAR_FIELDS.get(relation,())),
                      "future_content_state":"TOMBSTONE" if relation in _CLEAR_FIELDS else None,
                      "expected_rows":getattr(self,relation)}
                     for relation,disposition in REMOVAL_SEQUENCE)

class MemoryOwnerRemovalReceiptContract(Contract):
    """Reserved future receipt schema only; no code emits or accepts it as proof.

    A future atomic owner transaction must compare the exact manifest before
    mutating and verify actual affected rows and postconditions before issuing
    this receipt. This type cannot establish that the transaction happened.
    """
    contract_version:Literal[1]=1
    user_id:UUID
    instance_id:UUID
    principal_id:UUID
    request_id:UUID
    target:MemoryRemovalPlanRequest
    policy_ref:UUID
    inventory_ref:UUID
    fresh_authorization_ref:UUID
    manifest_sha256:Annotated[str,Field(pattern=r"^[0-9a-f]{64}$")]
    approval_sha256:Annotated[str,Field(pattern=r"^[0-9a-f]{64}$")]
    expected_counts:DirectMemoryRemovalCounts
    affected_counts:DirectMemoryRemovalCounts
    fence_revision:int=Field(strict=True,ge=1,le=2**63-1)
    event_id:UUID
    scope:Literal["DIRECT_MEMORY_LIVE_ROWS_ONLY"]="DIRECT_MEMORY_LIVE_ROWS_ONLY"
    logical_owner_removal_committed:Literal[True]
    erasure_confirmed:Literal[False]=False
    propagation_complete:Literal[False]=False
    physical_erasure_confirmed:Literal[False]=False

    @model_validator(mode="before")
    @classmethod
    def exact_flags(cls,value):
        if isinstance(value,dict):
            for field in ("logical_owner_removal_committed","erasure_confirmed",
                          "propagation_complete","physical_erasure_confirmed"):
                if field in value and type(value[field]) is not bool:
                    raise ValueError("removal outcome flags must be booleans")
        return value

    @model_validator(mode="after")
    def exact_outcome(self):
        if (self.expected_counts!=self.affected_counts
                or self.expected_counts.memory_revisions!=self.target.requested_version
                or self.fence_revision!=self.target.expected_historical_revision+1):
            raise ValueError("removal outcome does not match reviewed owner transaction")
        if self.request_id in (self.target.erasure_request_id,self.target.preparation_request_id):
            raise ValueError("removal requires a distinct request")
        return self
