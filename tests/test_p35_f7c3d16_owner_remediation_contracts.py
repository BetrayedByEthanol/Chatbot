"""Owner remediation has fixed effects and no user-supplied SQL or authority."""
from uuid import uuid4
import pytest
from pydantic import ValidationError
from persona_agent.memory_owner_remediation_contracts import OwnerRemediationRequest


def test_exact_owner_remediation_command():
    data=dict(request_id=uuid4(),review_id=uuid4(),owner="EMOTION",object_id=uuid4(),expected_version=0)
    command=OwnerRemediationRequest(**data)
    assert OwnerRemediationRequest.model_validate_json(command.model_dump_json())==command
    for extra in ({"owner":"GOAL","expected_version":1},{"owner":"EXTERNAL"},{"expected_version":True},
                  {"expected_version":-1},{"expected_version":2**63-1},{"contract_version":True},
                  {"contract_version":2},{"request_id":data["review_id"]},
                  {"execution_authorized":True},{"action":"DELETE"},{"value":0.5}):
        with pytest.raises(ValidationError):
            OwnerRemediationRequest(**{**data,**extra})
