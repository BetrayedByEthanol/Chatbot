from uuid import uuid4
import pytest
from pydantic import ValidationError
from persona_agent.retention_contracts import RetentionReview
from persona_agent.admin_cli import build_parser

def fields():
    return dict(request_id=uuid4(),memory_id=uuid4(),erasure_request_id=uuid4(),
                requested_version=2,expected_review_revision=0,blocker="POLICY_UNAPPROVED")

def test_review_does_not_accept_erasure_or_implicit_policy():
    value=fields()
    assert RetentionReview(**value).policy_ref is None
    for extra in ({"blocker":"ERASED"},{"blocker":"COPY_INVENTORY_INCOMPLETE"},
                  {"policy_ref":uuid4()},{"expected_review_revision":True},{"retention_days":30},
                  {"blocker":"OWNER_ERASURE_CONTRACT_MISSING","policy_ref":uuid4()},
                  {"erasure_confirmed":True}):
        with pytest.raises(ValidationError):
            RetentionReview(**{**value,**extra})
    assert RetentionReview(**{**value,"blocker":"OWNER_ERASURE_CONTRACT_MISSING",
                             "policy_ref":uuid4(),"inventory_ref":uuid4()}).expected_review_revision==0

def test_operator_cli_requires_exact_digest():
    parser=build_parser()
    assert parser.parse_args(["retention-list","--limit","1"]).limit==1
    assert parser.parse_args(["health"]).limit==50
    assert parser.parse_args(["retention-apply","--confirm","a"*64]).confirm=="a"*64
