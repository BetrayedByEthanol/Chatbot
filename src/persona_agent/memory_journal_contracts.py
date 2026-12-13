"""Fixed scoped journal metadata, never an executable event envelope."""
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
    observed_count_lower_bound:int=Field(strict=True,ge=0,le=257)
    truncated:bool

    @model_validator(mode="after")
    def exact_counts(self):
        if (sum((self.pending,self.claimed,self.processed,self.retry_pending,
                 self.deferred,self.failed))!=self.observed_count_lower_bound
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
    payload_present:bool
    payload_ref_present:bool
    source_event_key_present:bool
    idempotency_key_present:bool
    outbox_state:Literal["ABSENT","PENDING","DISPATCHED"]
    deliveries:JournalDeliveryCounts
    historical_only:Literal[True]=True
    execution_authorized:Literal[False]=False
    content_deleted:Literal[False]=False
    retirement_authorized:Literal[False]=False
    disposition_complete:Literal[False]=False

    @model_validator(mode="after")
    def exact_disposition(self):
        if ((self.replay_state=="RETIRED")!=(self.disposition_ref is not None)
                or (self.replay_state=="RETIRED" and self.deliveries.claimed)):
            raise ValueError("inconsistent journal retirement metadata")
        return self
