"""Fixed user actions; never accept an actor or a user/persona identity."""
from typing import Annotated,Literal
from uuid import UUID

from pydantic import Field,TypeAdapter
from .goal_contracts import GoalDefinition,GoalArbitrationDefinition
from .model_registry_contracts import Contract


class AdminCreateGoal(GoalDefinition):
    action: Literal["CREATE_GOAL"]


class AdminSetGoalStatus(Contract):
    action: Literal["SET_STATUS"]
    goal_id: UUID
    expected_goal_version: int = Field(ge=1,le=2**63-2,strict=True)
    new_status: Literal["ACTIVE","PAUSED","ABANDONED"]


class AdminSetGoalArbitration(GoalArbitrationDefinition):
    action: Literal["SET_ARBITRATION"]


GoalChange=Annotated[AdminCreateGoal|AdminSetGoalStatus|AdminSetGoalArbitration,Field(discriminator="action")]
CHANGE=TypeAdapter(GoalChange)


class PreviewGoalChange(Contract):
    action: Literal["goal_admin_preview"]
    request_id: UUID
    change: GoalChange


class ApproveGoalChange(Contract):
    action: Literal["goal_admin_approve"]
    request_id: UUID
    approval_sha256: str = Field(pattern=r"^[0-9a-f]{64}$",min_length=64,max_length=64)


class ReadGoalReceipt(Contract):
    action: Literal["goal_admin_receipt"]
    request_id: UUID


class ListAdminGoals(Contract):
    action: Literal["goal_admin_list"]
    limit: int = Field(default=50,ge=1,le=100,strict=True)


class ReadAdminGoal(Contract):
    action: Literal["goal_admin_read"]
    goal_id: UUID

class ListAdminArbitrations(Contract):
    action: Literal["goal_admin_arbitrations"]
    resolved_limit: int = Field(default=16,ge=0,le=64,strict=True)


ADMIN_REQUEST=TypeAdapter(Annotated[
    PreviewGoalChange|ApproveGoalChange|ReadGoalReceipt|ListAdminGoals|ReadAdminGoal|ListAdminArbitrations,
    Field(discriminator="action")])
