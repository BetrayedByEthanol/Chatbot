"""Fixed authenticated lifecycle ingress; no generic actor or platform action."""
from typing import Annotated,Literal
from uuid import UUID
from pydantic import BaseModel,ConfigDict,Field,TypeAdapter,model_validator


class Contract(BaseModel):
    model_config=ConfigDict(extra="forbid",frozen=True)


class LifecycleChange(Contract):
    action:Literal["SWITCH","DEPART","RETURN"]
    target_instance_id:UUID
    expected_generation:int=Field(strict=True,ge=1,le=2**63-2)
    expected_presence_revision:int=Field(strict=True,ge=0,le=2**63-2)
    expected_mode:Literal["FOREGROUND","BACKGROUND"]
    target_conversation_id:UUID|None=None

    @model_validator(mode="after")
    def valid_transition(self):
        if self.action!="SWITCH" and self.target_conversation_id is not None:
            raise ValueError("conversation selection requires switch")
        if ((self.action=="DEPART" and self.expected_mode!="FOREGROUND") or
                (self.action=="RETURN" and self.expected_mode!="BACKGROUND")):
            raise ValueError("invalid expected mode")
        return self


class ListLifecycle(Contract):
    action:Literal["lifecycle_list"]
    after_instance:UUID|None=None
    limit:int=Field(default=50,strict=True,ge=1,le=100)


class PreviewLifecycle(Contract):
    action:Literal["lifecycle_preview"]
    request_id:UUID
    change:LifecycleChange


class ApproveLifecycle(Contract):
    action:Literal["lifecycle_approve"]
    request_id:UUID
    approval_sha256:str=Field(pattern=r"^[a-f0-9]{64}$")


class ReadLifecycleReceipt(Contract):
    action:Literal["lifecycle_receipt"]
    request_id:UUID


REQUEST=TypeAdapter(Annotated[ListLifecycle|PreviewLifecycle|ApproveLifecycle|ReadLifecycleReceipt,
                              Field(discriminator="action")])
