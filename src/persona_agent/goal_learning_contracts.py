"""Personal, attributable learning recommendations; never execution authority."""
from typing import Literal
from uuid import UUID

from pydantic import BaseModel,ConfigDict,Field

from .goal_contracts import (
    GoalOutcomeBasis,GoalOutcomeDisposition,GoalOutcomeWindow,StrategyEffectivenessView,
)
from .procedure_learning_contracts import FailureCause,ReportedOutcome

LearningAction=Literal["NO_ACTIVE_GOAL","REVIEW_CANDIDATES","REASSESS_EVIDENCE",
    "REVIEW_MORE_EVIDENCE","REVIEW_ALTERNATIVES","DIAGNOSE_BARRIERS",
    "REVIEW_PROCEDURES","COLLECT_EVIDENCE","CONTINUE_OBSERVATION"]
MethodReviewAction=Literal["ASSESS_OUTCOME","REASSESS_STALE_EVIDENCE","NO_CHANGE",
    "CHECK_INPUTS","CHECK_ENVIRONMENT","COMPLETE_REQUIRED_ACTION","REVIEW_SUCCESS_CRITERIA",
    "DIAGNOSE_STABLE_METHOD","CLARIFY_CAUSE","DIAGNOSE_METHOD_MISMATCH",
    "CONSIDER_PARAMETER_CHANGE","CONSIDER_PRIVATE_VARIANT","CONSIDER_ALTERNATIVE_METHOD",
    "MIXED_EXPERIENCE_REVIEW"]

class LearningGoalPin(BaseModel):
    model_config=ConfigDict(extra="forbid",frozen=True)
    goal_id:UUID
    version:int=Field(ge=1)

class LearningOutcomeObservation(BaseModel):
    model_config=ConfigDict(extra="forbid",frozen=True)
    assessment_id:UUID
    window:GoalOutcomeWindow
    state:Literal["CURRENT","REQUIRES_REASSESSMENT","HISTORICAL_INTERVAL"]
    disposition:GoalOutcomeDisposition="UNKNOWN"
    basis:GoalOutcomeBasis|None=None
    strategy_review_id:UUID|None=None


class LearningRunObservation(BaseModel):
    model_config=ConfigDict(extra="forbid",frozen=True)
    run_id:UUID
    run_version:int=Field(ge=1)
    variant_id:UUID
    variant_revision:int=Field(ge=1)
    current_variant_revision:int=Field(ge=1)
    template_id:UUID
    template_version:int=Field(ge=1)
    policy:Literal["STABLE","PARAMETERIZED","ADAPTIVE"]
    parameter_names:tuple[str,...]=()
    evaluation_id:UUID|None=None
    state:Literal["CURRENT","STALE","UNEVALUATED","HISTORICAL_REVISION","HISTORICAL_INTERVAL"]
    source_turn_id:UUID|None=None
    step_evidence_present:bool=False
    outcome:ReportedOutcome|None=None
    failure_cause:FailureCause|None=None

class MethodExperienceReview(BaseModel):
    model_config=ConfigDict(extra="forbid",frozen=True)
    variant_id:UUID
    variant_revision:int=Field(ge=1)
    template_id:UUID
    template_version:int=Field(ge=1)
    policy:Literal["STABLE","PARAMETERIZED","ADAPTIVE"]
    evaluation_ids:tuple[UUID,...]
    reported_success_count:int=Field(ge=0)
    reported_failure_count:int=Field(ge=0)
    incomplete_count:int=Field(ge=0)
    unknown_count:int=Field(ge=0)
    repeated_failure_causes:tuple[FailureCause,...]=()
    next_review:MethodReviewAction
    independently_verified_effectiveness:Literal[False]=False

class LearningWindowCoverage(BaseModel):
    """Explicit local coverage, never a selection-wide effectiveness claim."""
    model_config=ConfigDict(extra="forbid",frozen=True)
    window:GoalOutcomeWindow
    earlier_interval_unassessed:bool
    later_interval_unassessed:Literal[True]=True
    # Historical pointer only; currentness is not asserted.
    outside_adverse_review_id:UUID|None=None
    outside_adverse_window:GoalOutcomeWindow|None=None
    memory_revision:int=Field(ge=0)
    selection_history_complete:Literal[False]=False


class GoalLearningSnapshot(BaseModel):
    model_config=ConfigDict(extra="forbid",frozen=True)
    goal_id:UUID
    goal_version:int=Field(ge=1)
    lineage:tuple[LearningGoalPin,...]
    selection_id:UUID|None=None
    strategy_id:UUID|None=None
    selection_current:bool=False
    outcome_observations:tuple[LearningOutcomeObservation,...]=()
    strategy_reviews:tuple[StrategyEffectivenessView,...]=()
    procedure_observations:tuple[LearningRunObservation,...]=()
    methods:tuple[MethodExperienceReview,...]=()
    truncated:bool=False
    stale_evidence:bool=False
    adverse_feedback_present:bool=False
    pending_feedback_review:bool=False
    recommendation:LearningAction
    coverage:LearningWindowCoverage|None=None
    reviewable:bool=False
    independently_verified_effectiveness:Literal[False]=False

class GoalLearningView(BaseModel):
    model_config=ConfigDict(extra="forbid",frozen=True)
    snapshot:GoalLearningSnapshot
    snapshot_sha256:str=Field(pattern=r"^[0-9a-f]{64}$")
    latest_learning_id:UUID|None=None
    review_state:Literal["UNREVIEWED","ACCEPTED","REJECTED","REASSESSMENT_REQUIRED"]
    accepted_recommendation:LearningAction|None=None
    goal_changed:Literal[False]=False
    strategy_changed:Literal[False]=False
    method_changed:Literal[False]=False
    dispatch_authorized:Literal[False]=False
