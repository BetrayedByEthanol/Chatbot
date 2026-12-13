"""Typed historical payload and delivery dispositions never authorize execution."""
from datetime import datetime,timezone
from uuid import uuid4

import pytest
from pydantic import ValidationError

from persona_agent.memory_journal_contracts import MemoryJournalHistory,RetiredJournalDelivery
from test_p35_f7c3d9_journal_contracts import counts


def test_cleared_payload_and_terminal_counts_are_not_processing():
    ref,payload_ref,outbox_ref=uuid4(),uuid4(),uuid4()
    fields=dict(user_id=uuid4(),instance_id=uuid4(),memory_id=uuid4(),event_id=uuid4(),
        stream_id=uuid4(),stream_sequence=1,schema_version=1,event_type="memory.record.admitted.v1",
        replay_state="RETIRED",disposition_ref=ref,payload_state="CLEARED",
        payload_disposition_ref=payload_ref,payload_present=False,payload_ref_present=False,
        source_event_key_present=True,idempotency_key_present=True,
        outbox_state="RETIRED",outbox_disposition_ref=outbox_ref,
        deliveries=counts(pending=0,deferred=0,retired=2))
    history=MemoryJournalHistory(**fields)
    assert MemoryJournalHistory.model_validate_json(history.model_dump_json())==history
    assert history.deliveries.retired==2 and history.deliveries.processed==2
    assert not history.content_deleted and not history.execution_authorized and not history.disposition_complete
    for extra in ({"payload_present":True},{"payload_ref_present":True},{"payload_shape_matches":True},
                  {"payload_disposition_ref":None},{"payload_disposition_ref":ref},
                  {"payload_state":"PRESENT"},{"replay_state":"LIVE","disposition_ref":None},
                  {"outbox_disposition_ref":None},{"outbox_disposition_ref":ref},
                  {"outbox_state":"DISPATCHED"},{"deliveries":{**counts().model_dump(),"retired":1}},
                  {"content_deleted":True},{"processing_confirmed":True}):
        with pytest.raises(ValidationError):
            MemoryJournalHistory(**{**fields,**extra})


def test_exact_retired_delivery_never_claims_processing():
    fields=dict(user_id=uuid4(),instance_id=uuid4(),memory_id=uuid4(),event_id=uuid4(),
        delivery_id=uuid4(),retired_from_status="FAILED",retired_at=datetime.now(timezone.utc),
        retirement_disposition_ref=uuid4(),attempt_count=3,claim_generation=3)
    result=RetiredJournalDelivery(**fields)
    assert RetiredJournalDelivery.model_validate_json(result.model_dump_json())==result
    assert result.status=="RETIRED" and not result.processing_confirmed and not result.execution_authorized
    for extra in ({"status":"PROCESSED"},{"retired_from_status":"CLAIMED"},
                  {"retired_from_status":"PROCESSED"},{"processing_confirmed":True},
                  {"execution_authorized":True},{"attempt_count":True},{"claim_generation":-1},
                  {"last_error":"private"},{"consumer_id":"private"},{"processed_at":fields["retired_at"]}):
        with pytest.raises(ValidationError):
            RetiredJournalDelivery(**{**fields,**extra})
