"""Content-free journal history is never replay authority."""
from uuid import uuid4

import pytest
from pydantic import ValidationError

from persona_agent.memory_journal_contracts import JournalDeliveryCounts,MemoryJournalHistory


def counts(**updates):
    return JournalDeliveryCounts(**{**dict(pending=1,claimed=0,processed=2,retry_pending=0,
        deferred=1,failed=0,observed_count_lower_bound=4,truncated=False),**updates})


def test_delivery_count_bounds():
    assert counts().observed_count_lower_bound==4
    for extra in ({"pending":True},{"failed":-1},{"truncated":True},{"observed_count_lower_bound":3},
                  {"pending":258}):
        with pytest.raises(ValidationError):
            counts(**extra)
    assert counts(pending=254,observed_count_lower_bound=257,truncated=True).truncated


def test_history_is_not_event_envelope_or_approval():
    fields=dict(user_id=uuid4(),instance_id=uuid4(),memory_id=uuid4(),event_id=uuid4(),
        stream_id=uuid4(),stream_sequence=1,schema_version=1,event_type="memory.record.admitted.v1",
        replay_state="LIVE",disposition_ref=None,payload_present=True,payload_ref_present=False,
        source_event_key_present=False,idempotency_key_present=False,outbox_state="PENDING",deliveries=counts())
    history=MemoryJournalHistory(**fields)
    assert MemoryJournalHistory.model_validate_json(history.model_dump_json())==history
    retired=MemoryJournalHistory(**{**fields,"replay_state":"RETIRED","disposition_ref":uuid4()})
    assert retired.historical_only and not retired.execution_authorized and not retired.retirement_authorized
    assert retired.payload_present and not retired.content_deleted and not retired.disposition_complete
    for extra in ({"replay_state":"RETIRED"},{"disposition_ref":uuid4()},{"payload":{"secret":"x"}},
                  {"source_id":"private"},{"idempotency_key":"private"},{"last_error":"private"},
                  {"execution_authorized":True},{"content_deleted":True},{"retirement_authorized":True},
                  {"historical_only":False},{"disposition_complete":True},
                  {"replay_state":"RETIRED","disposition_ref":uuid4(),
                   "deliveries":counts(claimed=1,observed_count_lower_bound=5)}):
        with pytest.raises(ValidationError):
            MemoryJournalHistory(**{**fields,**extra})
