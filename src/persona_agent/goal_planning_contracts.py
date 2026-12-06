"""Bounded Goal planning coverage, separate from objective achievement."""
from typing import Literal
from uuid import UUID

from pydantic import BaseModel,ConfigDict,Field

from .goal_contracts import GoalDependencyReadinessView,GoalStatus

ContributionState=Literal["UNREVIEWED","CURRENT","RETIRED","REASSESSMENT_REQUIRED",
                          "DELEGATED_CURRENT","DELEGATED_UNVERIFIED"]
PlanningState=Literal["INACTIVE","ALIGNMENT_REVIEW","PREREQUISITE_BLOCKED",
    "OUTSIDE_APPROVED_WINDOW","EVIDENCE_REVIEW","PENDING_REVIEW","EXISTING_WORK_REVIEW",
    "DEPTH_LIMIT","BUDGET_EXHAUSTED","CONTRIBUTION_REVIEW",
    "REVIEW_SUBPLAN","REVIEW_REMAINING_OBJECTIVE","REVIEW_LEAF","RETIRED_CONTRIBUTION"]
CoverageDecision=Literal["SUFFICIENT_FOR_NOW","ADDITIONAL_BRANCH_NEEDED"]


class GoalPlanBranch(BaseModel):
    model_config=ConfigDict(extra="forbid",frozen=True)
    goal_id:UUID
    goal_version:int=Field(ge=1)
    desired_outcome:str
    success_criterion:str
    status:GoalStatus
    contribution_state:ContributionState
    contribution_review_id:UUID|None=None
    alignment_reason:str
    planning_state:PlanningState
    existing_work:bool
    pending_review:bool
    has_children:bool
    subplan_review_state:Literal["UNREVIEWED","REASSESSMENT_REQUIRED",
                                 "CURRENT_SUFFICIENT","CURRENT_GAP"]|None=None
    subplan_review_id:UUID|None=None
    subplan_snapshot_sha256:str|None=Field(default=None,pattern=r"^[0-9a-f]{64}$")


class GoalPlanSnapshot(BaseModel):
    model_config=ConfigDict(extra="forbid",frozen=True)
    goal_id:UUID
    goal_version:int=Field(ge=1)
    desired_outcome:str
    success_criterion:str
    lineage:dict[str,int]
    alignment_reason:str
    dependency:GoalDependencyReadinessView
    branches:tuple[GoalPlanBranch,...]=Field(max_length=12)
    child_slots_remaining:int=Field(ge=0,le=12)
    latest_parent_report_id:UUID|None=None
    parent_report_state:Literal["NO_REPORT","CURRENT","REASSESSMENT_REQUIRED"]
    existing_work:bool
    pending_review:bool
    next_review:PlanningState
    additional_branch_candidate:bool
    reviewable:bool
    # This projection never asserts or derives parent achievement.
    parent_outcome_assessed:Literal[False]=False
    dispatch_authorized:Literal[False]=False


class GoalPlanView(BaseModel):
    model_config=ConfigDict(extra="forbid",frozen=True)
    snapshot:GoalPlanSnapshot
    snapshot_sha256:str=Field(pattern=r"^[0-9a-f]{64}$")
    latest_review_id:UUID|None=None
    review_state:Literal["UNREVIEWED","CURRENT","REASSESSMENT_REQUIRED"]
    accepted_coverage_decision:CoverageDecision|None=None
    accepted_reason:str|None=None
    dispatch_authorized:Literal[False]=False
