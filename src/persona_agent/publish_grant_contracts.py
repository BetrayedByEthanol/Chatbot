"""Exact negative publishing authorization, not a grant issuance or renewal."""
from typing import Literal
from uuid import UUID
from pydantic import Field
from .model_registry_contracts import Contract

class WithdrawPublishGrant(Contract):
    request_id:UUID
    persona_id:UUID
    grant_id:UUID
    expected_version:int=Field(ge=1,le=1,strict=True)
    action:Literal["WITHDRAW_PUBLISH_GRANT"]="WITHDRAW_PUBLISH_GRANT"
