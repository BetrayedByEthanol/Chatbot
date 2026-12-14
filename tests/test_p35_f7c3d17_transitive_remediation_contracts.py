"""Fixed reviewed Cognitive evidence rejection command."""
from uuid import uuid4

import pytest
from pydantic import ValidationError

from persona_agent.memory_owner_remediation_contracts import OwnerRemediationRequest


def test_cognitive_rejection_is_versioned_and_has_no_mutation_payload():
    data=dict(request_id=uuid4(),review_id=uuid4(),owner="COGNITION",
        object_id=uuid4(),expected_version=1)
    command=OwnerRemediationRequest(**data)
    assert OwnerRemediationRequest.model_validate_json(command.model_dump_json())==command
    for extra in ({"expected_version":0},{"expected_version":True},
                  {"owner":"PROCEDURE"},{"owner":"GOAL"},{"owner":"TASK"},
                  {"review_status":"REJECTED"},{"disposition":"DELETE"},
                  {"content":"new claim"},{"execution_authorized":True}):
        with pytest.raises(ValidationError):
            OwnerRemediationRequest(**{**data,**extra})
