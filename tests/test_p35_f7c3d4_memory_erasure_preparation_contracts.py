"""Exact preparation has no destructive authority."""
from uuid import uuid4

import pytest
from pydantic import ValidationError
from persona_agent.memory_erasure_preparation_contracts import PrepareMemoryErasure


def test_preparation_contract_requires_explicit_identity_reservation():
    fields=dict(request_id=uuid4(),memory_id=uuid4(),erasure_request_id=uuid4(),
        requested_version=2,expected_review_revision=1,expected_historical_revision=7,
        policy_ref=uuid4(),inventory_ref=uuid4(),authorization_ref=uuid4(),
        action="PREPARE_MEMORY_ERASURE",identity_disposition="RESERVE_EXISTING_IDENTITY")
    command=PrepareMemoryErasure(**fields)
    assert PrepareMemoryErasure.model_validate_json(command.model_dump_json())==command
    for changes in ({"action":"ERASE_MEMORY"},{"identity_disposition":"RELEASE_SLOT"},
                    {"identity_disposition":"ERASE_IDENTITY"},{"expected_review_revision":0},
                    {"expected_review_revision":True},{"expected_historical_revision":-1},
                    {"requested_version":"2"},{"policy_ref":None},{"inventory_ref":None},
                    {"authorization_ref":None},{"user_id":uuid4()},{"force":True},
                    {"content_deleted":True},{"max_age_seconds":1},{"slot_hash":"private"}):
        with pytest.raises(ValidationError):
            PrepareMemoryErasure(**{**fields,**changes})
    for key in fields:
        with pytest.raises(ValidationError):
            PrepareMemoryErasure(**{k:v for k,v in fields.items() if k!=key})
