"""Content-free identity and historical result are not Memory content."""
from uuid import uuid4

import pytest
from pydantic import ValidationError
from persona_agent.memory_contracts import MemoryIdentitySnapshot,MemoryHistoricalReceipt,MemoryWriteResult,MemoryHit


def test_identity_and_receipt_are_exact_metadata():
    fields=dict(user_id=uuid4(),instance_id=uuid4(),memory_id=uuid4(),version=2,
                record_status="RETRACTED",content_state="TOMBSTONE")
    identity=MemoryIdentitySnapshot(**fields)
    assert MemoryIdentitySnapshot.model_validate_json(identity.model_dump_json())==identity
    for extra in ({"record_status":"ACTIVE"},{"content_state":"ERASED"},{"version":True},
                  {"value_text":"private"},{"source_quote":"private"},{"slot_hash":"private"},
                  {"source_turn_id":uuid4()},{"erasure_confirmed":True}):
        with pytest.raises(ValidationError):
            MemoryIdentitySnapshot(**{**fields,**extra})
    with pytest.raises(ValidationError):
        MemoryHit.model_validate(identity.model_dump())
    result=MemoryWriteResult(memory_id=identity.memory_id,version=1,event_id=uuid4(),replayed=True)
    data=dict(receipt_id=uuid4(),identity=identity,result=result)
    receipt=MemoryHistoricalReceipt(**data)
    assert receipt.historical_only and not receipt.execution_authorized
    assert MemoryHistoricalReceipt.model_validate_json(receipt.model_dump_json())==receipt
    for changes in ({"execution_authorized":True},{"historical_only":False},{"fingerprint":"private"},
                    {"result":result.model_copy(update={"memory_id":uuid4()})},
                    {"result":result.model_copy(update={"version":3})},
                    {"result":result.model_copy(update={"version":0})},
                    {"result":result.model_copy(update={"replayed":False})}):
        with pytest.raises(ValidationError):
            MemoryHistoricalReceipt(**{**data,**changes})
