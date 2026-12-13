"""Fixed scoped journal metadata, never an executable event envelope."""
from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import Field,model_validator
from .model_registry_contracts import Contract


class JournalDeliveryCounts(Contract):
    pending:int=Field(strict=True,ge=0,le=257)
    claimed:int=Field(strict=True,ge=0,le=257)
    processed:int=Field(strict=True,ge=0,le=257)
    retry_pending:int=Field(strict=True,ge=0,le=257)
    deferred:int=Field(strict=True,ge=0,le=257)
    failed:int=Field(strict=True,ge=0,le=257)
    retired:int=Field(default=0,strict=True,ge=0,le=257)
    observed_count_lower_bound:int=Field(strict=True,ge=0,le=257)
    truncated:bool

    @model_validator(mode="after")
    def exact_counts(self):
        if (sum((self.pending,self.claimed,self.processed,self.retry_pending,
                 self.deferred,self.failed,self.retired))!=self.observed_count_lower_bound
                or self.truncated!=(self.observed_count_lower_bound==257)):
            raise ValueError("inconsistent bounded journal delivery counts")
        return self


class MemoryJournalHistory(Contract):
    user_id:UUID
    instance_id:UUID
    memory_id:UUID
    event_id:UUID
    stream_id:UUID
    stream_sequence:int=Field(strict=True,ge=1)
    schema_version:int=Field(strict=True,ge=1)
    event_type:str=Field(min_length=1,max_length=200)
    replay_state:Literal["LIVE","RETIRED"]
    disposition_ref:UUID|None
    payload_state:Literal["PRESENT","CLEARED"]="PRESENT"
    payload_disposition_ref:UUID|None=None
    payload_shape_matches:bool=False
    payload_present:bool
    payload_ref_present:bool
    source_event_key_present:bool
    idempotency_key_present:bool
    outbox_state:Literal["ABSENT","PENDING","DISPATCHED","RETIRED"]
    outbox_disposition_ref:UUID|None=None
    deliveries:JournalDeliveryCounts
    historical_only:Literal[True]=True
    execution_authorized:Literal[False]=False
    content_deleted:Literal[False]=False
    retirement_authorized:Literal[False]=False
    disposition_complete:Literal[False]=False

    @model_validator(mode="after")
    def exact_disposition(self):
        if ((self.replay_state=="RETIRED")!=(self.disposition_ref is not None)
                or (self.replay_state=="RETIRED" and self.deliveries.claimed)
                or (self.replay_state=="LIVE" and (self.deliveries.retired or self.outbox_state=="RETIRED"))
                or ((self.outbox_state=="RETIRED")!=(self.outbox_disposition_ref is not None))
                or (self.outbox_disposition_ref is not None and self.outbox_disposition_ref==self.disposition_ref)):
            raise ValueError("inconsistent journal retirement metadata")
        if ((self.payload_state=="CLEARED")!=(self.payload_disposition_ref is not None)
                or (self.payload_state=="CLEARED" and (self.replay_state!="RETIRED"
                    or self.payload_present or self.payload_ref_present or self.payload_shape_matches
                    or self.payload_disposition_ref==self.disposition_ref))):
            raise ValueError("inconsistent journal payload disposition")
        return self


class RetiredJournalDelivery(Contract):
    """Exact historical nonprocessing evidence, never a successful ACK."""
    user_id:UUID
    instance_id:UUID
    memory_id:UUID
    event_id:UUID
    delivery_id:UUID
    status:Literal["RETIRED"]="RETIRED"
    retired_from_status:Literal["PENDING","RETRY_PENDING","DEFERRED","FAILED"]
    retired_at:datetime
    retirement_disposition_ref:UUID
    attempt_count:int=Field(strict=True,ge=0)
    claim_generation:int=Field(strict=True,ge=0)
    historical_only:Literal[True]=True
    processing_confirmed:Literal[False]=False
    execution_authorized:Literal[False]=False
