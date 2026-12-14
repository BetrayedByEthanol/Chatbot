"""Monotonic evidence exclusion commands carry no content or mutation payload."""
from uuid import uuid4

import pytest
from pydantic import ValidationError

from persona_agent.memory_owner_remediation_contracts import OwnerRemediationRequest


@pytest.mark.parametrize("owner",["CONVERSATION","MEMORY"])
def test_exact_exclusion_contract(owner):
    data=dict(request_id=uuid4(),review_id=uuid4(),owner=owner,
        object_id=uuid4(),expected_version=0)
    command=OwnerRemediationRequest(**data)
    assert OwnerRemediationRequest.model_validate_json(command.model_dump_json())==command
    for extra in ({"expected_version":1},{"expected_version":False},
                  {"surface":"summary"},{"outcome":"RESPONSE_EXCLUDED"},
                  {"content":"new summary"},{"delivery_status":"DELIVERED"},
                  {"execution_authorized":True},{"action":"DELETE"}):
        with pytest.raises(ValidationError):
            OwnerRemediationRequest(**{**data,**extra})
