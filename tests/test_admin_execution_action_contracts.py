"""ADM-4B exact web contracts independent of the database."""
import hashlib
import hmac
from uuid import uuid4

import pytest
from pydantic import ValidationError

from persona_agent.admin_execution_actions import Change,action_binding


def test_binding_separates_action_revision_target_request_and_browser():
    key=b"fixture-key"
    nonce="fixture-session"
    rid=uuid4()
    digest="a"*64
    change=Change(action="CANCEL_OPERATION",target_id=uuid4(),expected_version="9007199254740993")
    assert change.owner_change().expected_version==9007199254740993
    token=action_binding(key,nonce,rid,change,digest)
    rename_binding=hmac.new(key,f"{nonce}:{rid}:{digest}".encode("ascii"),hashlib.sha256).hexdigest()
    assert token!=rename_binding
    for other in (change.model_copy(update={"action":"RESUME_OPERATION"}),
                  change.model_copy(update={"target_id":uuid4()}),
                  change.model_copy(update={"expected_version":"9007199254740992"})):
        assert action_binding(key,nonce,rid,other,digest)!=token
    assert action_binding(key,"new-session",rid,change,digest)!=token
    assert action_binding(key,nonce,uuid4(),change,digest)!=token
    assert action_binding(key,nonce,rid,change,"b"*64)!=token


@pytest.mark.parametrize("version",["-1","01","9223372036854775807","9223372036854775808",1])
def test_version_and_owner_bounds(version):
    with pytest.raises(ValidationError):
        Change(action="CANCEL_OPERATION",target_id=uuid4(),expected_version=version)


def test_no_generic_retry_or_task_version_zero():
    with pytest.raises(ValidationError):
        Change(action="RETRY_OPERATION",target_id=uuid4(),expected_version="1")
    with pytest.raises(ValidationError):
        Change(action="CANCEL_TASK",target_id=uuid4(),expected_version="0")
