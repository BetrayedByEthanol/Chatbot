"""Exact bounded metadata contracts, no new authority."""
from uuid import uuid4

import pytest
from pydantic import ValidationError
from persona_agent.memory_audit_contracts import CandidateDecisionSnapshot
from persona_agent.memory_restore_contracts import (
    RESTORE_SURFACES,RestoreSurfacePin,MemoryRestoreCheckpoint,metadata_digest,checkpoint_digest)


def test_candidate_decision_projection_is_not_approval():
    fields=dict(origin="REVIEWED_MODEL",candidate_id=uuid4(),source_turn_id=uuid4(),
        source_event_id=uuid4(),target_memory_id=uuid4(),target_version=1,
        target_revision_event_id=uuid4(),status="APPROVED")
    decision=CandidateDecisionSnapshot(**fields)
    assert CandidateDecisionSnapshot.model_validate_json(decision.model_dump_json())==decision
    assert decision.historical_only and not decision.approval_replay_authorized
    for extra in ({"status":"REJECTED"},{"origin":"USER"},{"status":"CONFLICT"},
                  {"target_version":0},{"target_version":True},{"target_revision_event_id":None},
                  {"source_quote":"private"},{"idempotency_key":"private"},
                  {"approval_replay_authorized":True},{"historical_only":False}):
        with pytest.raises(ValidationError):
            CandidateDecisionSnapshot(**{**fields,**extra})
    assert CandidateDecisionSnapshot(**{**fields,"origin":"EXPLICIT_EXTRACTION",
        "status":"STALE"}).status=="STALE"


def test_restore_checkpoint_exact_scope_order_and_digest():
    pins=tuple(RestoreSurfacePin(surface=s,count=0,metadata_sha256=metadata_digest([]))
               for s in RESTORE_SURFACES)
    checkpoint=MemoryRestoreCheckpoint(user_id=uuid4(),instance_id=uuid4(),
        historical_revision=7,pins=pins)
    assert MemoryRestoreCheckpoint.model_validate_json(checkpoint.model_dump_json())==checkpoint
    digest=checkpoint_digest(checkpoint)
    assert len(digest)==64
    for change in ({"historical_revision":8},{"user_id":uuid4()},{"instance_id":uuid4()}):
        assert checkpoint_digest(checkpoint.model_copy(update=change))!=digest
    changed=pins[0].model_copy(update={"count":1,"metadata_sha256":metadata_digest([{"id":"opaque"}])})
    assert checkpoint_digest(checkpoint.model_copy(update={"pins":(changed,*pins[1:])}))!=digest
    assert metadata_digest({"b":1,"a":2})==metadata_digest({"a":2,"b":1})
    for extra in ({"pins":pins[:-1]},{"pins":tuple(reversed(pins))},
                  {"pins":(pins[0],*pins[:-1])},{"historical_revision":True},
                  {"historical_revision":-1},{"contract_version":2},{"contract_version":True},
                  {"startup_authorized":True},{"checkpoint_sha256":digest}):
        with pytest.raises(ValidationError):
            MemoryRestoreCheckpoint(**{**checkpoint.model_dump(),**extra})
    for extra in ({"count":257},{"count":True},{"count":-1},{"metadata_sha256":"bad"},
                  {"surface":"unknown"},{"payload":"private"}):
        with pytest.raises(ValidationError):
            RestoreSurfacePin(**{**pins[0].model_dump(),**extra})
