"""Narrow reviewed owner remediation; no arbitrary update or deletion command."""
from typing import Literal
from uuid import UUID
from pydantic import Field,field_validator,model_validator
from .model_registry_contracts import Contract


class OwnerRemediationRequest(Contract):
    contract_version:Literal[1]=1
    request_id:UUID
    review_id:UUID
    owner:Literal["EMOTION","RELATIONSHIP","RUNTIME","COGNITION","CONVERSATION","MEMORY","GOAL","TASK","PROCEDURE"]
    object_id:UUID
    expected_version:int=Field(strict=True,ge=0,le=2**63-2)

    @field_validator("contract_version",mode="before")
    @classmethod
    def exact_version(cls,value):
        if type(value) is not int:
            raise ValueError("exact remediation contract version required")
        return value

    @model_validator(mode="after")
    def distinct_identity(self):
        if self.request_id==self.review_id:
            raise ValueError("remediation request must differ from its review")
        if self.owner=="COGNITION" and self.expected_version<1:
            raise ValueError("exact positive reflection review version required")
        if self.owner in ("CONVERSATION","MEMORY","GOAL","TASK","PROCEDURE") and self.expected_version!=0:
            raise ValueError("unexcluded evidence requires exclusion version zero")
        return self
