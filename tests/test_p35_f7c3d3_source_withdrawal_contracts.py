"""Exact whole-turn disposition, no generic erase or inferred source authorization."""
from uuid import uuid4

import pytest
from pydantic import ValidationError
from persona_agent.source_withdrawal_contracts import WithdrawMemorySource

def test_explicit_source_withdrawal_contract():
    fields=dict(request_id=uuid4(),memory_id=uuid4(),erasure_request_id=uuid4(),
        requested_version=2,conversation_id=uuid4(),source_turn_id=uuid4(),
        expected_historical_revision=7,disposition="WITHDRAW_ENTIRE_TURN",
        authorization_ref=uuid4(),disposition_ref=uuid4())
    cmd=WithdrawMemorySource(**fields)
    assert WithdrawMemorySource.model_validate_json(cmd.model_dump_json())==cmd
    for changes in ({"disposition":"ERASE"},{"disposition":"WITHDRAW_MATCHING_SPAN"},
                    {"expected_historical_revision":True},{"expected_historical_revision":-1},
                    {"requested_version":0},{"requested_version":"2"},{"authorization_ref":None},
                    {"disposition_ref":None},{"user_id":uuid4()},{"source_text":"private"},{"auto_apply":True}):
        with pytest.raises(ValidationError):
            WithdrawMemorySource(**{**fields,**changes})
    for key in fields:
        with pytest.raises(ValidationError):
            WithdrawMemorySource(**{k:v for k,v in fields.items() if k!=key})
