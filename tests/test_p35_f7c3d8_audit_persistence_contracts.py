"""Content-free history never confers approval or execution authority."""
from uuid import uuid4

import pytest
from pydantic import ValidationError

from persona_agent.memory_audit_contracts import CandidateDecisionHistory,CandidateDecisionSnapshot
from persona_agent.memory_contracts import MemoryHistoricalReceipt,MemoryIdentitySnapshot,MemoryWriteResult


def test_candidate_history_exact_identity_and_no_content():
    mid=uuid4()
    identity=MemoryIdentitySnapshot(user_id=uuid4(),instance_id=uuid4(),memory_id=mid,
        version=2,record_status="RETRACTED",content_state="PRESENT")
    decision=CandidateDecisionSnapshot(origin="REVIEWED_MODEL",candidate_id=uuid4(),
        source_turn_id=uuid4(),source_event_id=uuid4(),target_memory_id=mid,target_version=1,
        target_revision_event_id=uuid4(),status="APPROVED")
    for state in ("LIVE_PROJECTION","ARCHIVED"):
        history=CandidateDecisionHistory(identity=identity,decision=decision,storage_state=state)
        assert CandidateDecisionHistory.model_validate_json(history.model_dump_json())==history
        assert history.decision.historical_only and not history.decision.approval_replay_authorized
        for extra in ({"storage_state":"APPROVED"},{"source_quote":"private"},
                      {"decision":decision.model_copy(update={"target_memory_id":uuid4()})},
                      {"decision":decision.model_copy(update={"target_version":3})}):
            with pytest.raises(ValidationError):
                CandidateDecisionHistory(**{**history.model_dump(),**extra})


def test_retired_receipt_is_historical_only():
    mid=uuid4()
    identity=MemoryIdentitySnapshot(user_id=uuid4(),instance_id=uuid4(),memory_id=mid,
        version=2,record_status="RETRACTED",content_state="PRESENT")
    result=MemoryWriteResult(memory_id=mid,version=1,event_id=uuid4(),replayed=True)
    receipt=MemoryHistoricalReceipt(receipt_id=uuid4(),identity=identity,result=result,replay_state="RETIRED")
    assert MemoryHistoricalReceipt.model_validate_json(receipt.model_dump_json())==receipt
    assert receipt.historical_only and not receipt.execution_authorized
    for extra in ({"execution_authorized":True},{"historical_only":False},
                  {"request_fingerprint":"private"},{"idempotency_key":"private"},
                  {"replay_state":"UNUSED"},{"result":result.model_copy(update={"replayed":False})}):
        with pytest.raises(ValidationError):
            MemoryHistoricalReceipt(**{**receipt.model_dump(),**extra})
