"""Driver-free exact request contract: planning is not an approval."""
from uuid import uuid4

import pytest
from pydantic import ValidationError
from persona_agent.memory_erasure_contracts import MemoryErasurePlanRequest


def test_exact_pending_request_contract():
    fields=dict(memory_id=uuid4(),erasure_request_id=uuid4(),requested_version=2)
    command=MemoryErasurePlanRequest(**fields)
    assert MemoryErasurePlanRequest.model_validate_json(command.model_dump_json())==command
    for extra in ({"requested_version":0},{"requested_version":True},{"requested_version":"2"},
                  {"requested_version":2**63-1},{"memory_id":None},{"erasure_request_id":None},
                  {"user_id":uuid4()},{"action":"ERASE"},{"confirmed":True},{"table":"memory_records"},
                  {"policy_ref":uuid4()},{"include_content":True}):
        with pytest.raises(ValidationError):
            MemoryErasurePlanRequest(**{**fields,**extra})
    for key in fields:
        with pytest.raises(ValidationError):
            MemoryErasurePlanRequest(**{k:v for k,v in fields.items() if k!=key})
