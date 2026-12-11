from uuid import uuid4
import pytest
from pydantic import ValidationError
from persona_agent.publish_grant_contracts import WithdrawPublishGrant

def test_publishing_contract_only_accepts_exact_negative_action():
    fields=dict(request_id=uuid4(),persona_id=uuid4(),grant_id=uuid4(),expected_version=1)
    assert WithdrawPublishGrant(**fields).action=="WITHDRAW_PUBLISH_GRANT"
    for extra in ({"action":"ISSUE_GRANT"},{"active":True},{"expected_version":2},
                  {"expected_version":True},{"user_id":uuid4()}):
        with pytest.raises(ValidationError):
            WithdrawPublishGrant(**{**fields,**extra})
