"""P3-01 approved-goal and alternative-strategy contracts (v2.5 §21).

Goal -> Subgoal -> Strategy -> Procedure -> Task -> Operation remains distinct.
This increment provides user-authorized goal/strategy state and progress
evidence only. It does not define or execute procedures or automatically
declare real-world user actions verified.
"""
import hashlib
import json
from datetime import date,datetime
from typing import Literal
from uuid import UUID
from pydantic import BaseModel,ConfigDict,Field,model_validator,field_validator,model_serializer

from .planning_input_contracts import PlanningInput,PlanningInputKind

GoalHorizon=Literal["SHORT","MEDIUM","LONG","OPEN"]
GoalStatus=Literal["ACTIVE","PAUSED","ABANDONED","ACHIEVED"]
EvidenceKind=Literal["UNCLASSIFIED","PROGRESS","OBSTACLE","SUCCESS_REPORTED"]


class GoalUserCommand(BaseModel):
    model_config=ConfigDict(extra="forbid",frozen=True)
    instance_id:UUID
    expected_generation:int=Field(ge=1)
    idempotency_key:str=Field(min_length=1,max_length=128)
    conversation_id:UUID
    evidence_turn_id:UUID
    evidence_quote:str=Field(min_length=1,max_length=300)
    # Required for goal creation, status changes and strategy selection.
    approval_turn_id:UUID|None=None

    @field_validator("evidence_quote")
    @classmethod
    def quote_not_blank(cls,value:str)->str:
        if not value.strip():
            raise ValueError("goal evidence quote is blank")
        return value


class SetPlanningInputCommand(GoalUserCommand):
    """Explicit approval of planning evidence, not a Task or execution grant."""
    planning_input:PlanningInput
    expected_revision:int=Field(ge=0)


class PlanningInputResult(BaseModel):
    model_config=ConfigDict(extra="forbid",frozen=True)
    kind:PlanningInputKind
    subject_id:UUID
    revision:int=Field(ge=1)
    event_id:UUID
    replayed:bool=False
    dispatch_authorized:Literal[False]=False


class GoalDefinition(BaseModel):
    model_config=ConfigDict(extra="forbid",frozen=True)
    goal_id:UUID
    parent_goal_id:UUID|None=None
    expected_parent_version:int|None=Field(default=None,ge=1)
    title:str=Field(min_length=1,max_length=120)
    desired_outcome:str=Field(min_length=1,max_length=600)
    success_criterion:str=Field(min_length=1,max_length=600)
    horizon:GoalHorizon
    target_at:datetime|None=None
    evaluation_start_at:datetime|None=None
    evaluation_end_at:datetime|None=None

    @model_validator(mode="after")
    def validate_hierarchy(self):
        if (self.parent_goal_id is None)!=(self.expected_parent_version is None):
            raise ValueError("subgoals require their parent's expected version")
        if self.parent_goal_id==self.goal_id:
            raise ValueError("a goal cannot be its own subgoal")
        for at in (self.target_at,self.evaluation_start_at,self.evaluation_end_at):
            if at is not None and (at.tzinfo is None or at.utcoffset() is None):
                raise ValueError("goal dates must include an explicit timezone")
        if (self.evaluation_start_at is not None
            and self.evaluation_end_at is not None
            and self.evaluation_end_at<=self.evaluation_start_at):
            raise ValueError("goal evaluation window must increase")
        if not all(x.strip() for x in (
            self.title,self.desired_outcome,self.success_criterion
        )):
            raise ValueError("goal title/outcome/success criterion cannot be blank")
        return self


class CreateGoalCommand(GoalUserCommand,GoalDefinition):
    pass


class SetGoalStatusCommand(GoalUserCommand):
    goal_id:UUID
    expected_goal_version:int=Field(ge=1)
    new_status:Literal["ACTIVE","PAUSED","ABANDONED"]


GoalRelationshipKind=Literal["RELATED","DEPENDS_ON"]


class SetGoalRelationshipCommand(GoalUserCommand):
    """Explicit planning link, not a parent edge or an execution grant.

    DEPENDS_ON is directed: goal_id depends on other_goal_id.
    RELATED is symmetric. Both endpoint versions and the exact edge
    revision are pinned in the separate user approval.
    """
    goal_id:UUID
    other_goal_id:UUID
    expected_goal_version:int=Field(ge=1)
    expected_other_goal_version:int=Field(ge=1)
    relationship_kind:GoalRelationshipKind
    action:Literal["ADD","REMOVE"]
    expected_relationship_version:int=Field(ge=0)

    @model_validator(mode="after")
    def distinct_endpoints(self):
        if self.goal_id==self.other_goal_id:
            raise ValueError("Goal relationship endpoints must differ")
        if self.action=="REMOVE" and self.expected_relationship_version==0:
            raise ValueError("removal requires an existing relationship revision")
        return self


class GoalRelationshipView(BaseModel):
    model_config=ConfigDict(extra="forbid",frozen=True)
    relationship_id:UUID
    goal_id:UUID
    other_goal_id:UUID
    relationship_kind:GoalRelationshipKind
    status:Literal["ACTIVE","REMOVED"]
    version:int=Field(ge=1)
    goal_version:int=Field(ge=1)
    other_goal_version:int=Field(ge=1)
    source_conversation_id:UUID
    source_turn_id:UUID
    approval_turn_id:UUID
    event_id:UUID
    evidence_status:Literal["CURRENT","REASSESSMENT_REQUIRED"]
    # The edge view alone is not an executable prerequisite gate.
    # Admission must re-evaluate the whole reachable graph transactionally.
    execution_gate:Literal[False]=False


GoalDependencyState=Literal["NO_PREREQUISITES","SATISFIED","WAITING","REASSESSMENT_REQUIRED"]


class GoalPrerequisiteView(BaseModel):
    """Local achievement of one reachable prerequisite, not a transitive grant."""
    model_config=ConfigDict(extra="forbid",frozen=True)
    goal_id:UUID
    goal_version:int=Field(ge=1)
    status:GoalStatus
    state:Literal["SATISFIED","WAITING","REASSESSMENT_REQUIRED"]
    reason:Literal["CURRENT_ACHIEVEMENT","UNFINISHED","ABANDONED",
                   "SOURCE_UNVERIFIED","ACHIEVEMENT_UNVERIFIED"]
    closure_id:UUID|None=None
    assessment_id:UUID|None=None
    epistemic_status:Literal["USER_CONFIRMED","INDEPENDENTLY_VERIFIED","UNKNOWN"]="UNKNOWN"


class GoalDependencyReadinessView(BaseModel):
    """Point-in-time planning projection, never authorization or a status change."""
    model_config=ConfigDict(extra="forbid",frozen=True)
    goal_id:UUID
    goal_version:int=Field(ge=1)
    goal_status:GoalStatus
    state:GoalDependencyState
    reason:Literal["NO_PREREQUISITES","ALL_PREREQUISITES_SATISFIED",
                   "PREREQUISITE_UNFINISHED","PREREQUISITE_REASSESSMENT",
                   "RELATIONSHIP_REASSESSMENT","GOAL_ORIGIN_UNVERIFIED"]
    relationships:tuple[GoalRelationshipView,...]=()
    prerequisites:tuple[GoalPrerequisiteView,...]=()
    dispatch_authorized:Literal[False]=False


class RecordGoalEvidenceCommand(GoalUserCommand):
    goal_id:UUID
    expected_goal_version:int=Field(ge=1)
    evidence_kind:EvidenceKind
    evidence_id:UUID


class RecordMethodObstacleCommand(RecordGoalEvidenceCommand):
    """Explicitly approved obstacle limited to one revised Goal-linked private method.

    The scope is the whole variant, not an inferred Task/run/step or a
    declaration that the approved Goal's objective has changed.
    """
    evidence_kind:Literal["OBSTACLE"]="OBSTACLE"
    variant_id:UUID
    expected_variant_revision:int=Field(ge=2)


class GoalOutcomeWindow(BaseModel):
    """Closed observation window (source timestamps, end exclusive)."""
    model_config=ConfigDict(extra="forbid",frozen=True)
    start_at:datetime
    end_at:datetime

    @model_validator(mode="after")
    def ordered(self):
        for value in (self.start_at,self.end_at):
            if value.tzinfo is None or value.utcoffset() is None:
                raise ValueError("outcome window requires explicit timezone")
        if self.end_at<=self.start_at:
            raise ValueError("outcome window must increase")
        return self


class GoalAgentCompletionPin(BaseModel):
    model_config=ConfigDict(extra="forbid",frozen=True)
    task_id:UUID
    completion_id:UUID


GoalOutcomeDisposition=Literal["MET","NOT_MET","UNKNOWN"]
GoalOutcomeBasis=Literal["USER_REPORTS","VERIFIED_AGENT_TASK","INSUFFICIENT_EVIDENCE","RECURRING_USER_COUNT"]


class RecurringMetricOccurrencePin(BaseModel):
    """Exact owner-projected occurrence, including ineligible historical work."""
    model_config=ConfigDict(extra="forbid",frozen=True)
    ordinal:int=Field(ge=1,le=12)
    task_id:UUID
    task_version:int=Field(ge=1)
    task_status:str
    evidence_state:Literal["NONE","USER_REPORTED","USER_CONFIRMED","REQUIRES_REASSESSMENT",
                           "OUTSIDE_WINDOW","DUPLICATE_SOURCE"]
    report_id:UUID|None=None
    source_turn_id:UUID|None=None
    confirmation_id:UUID|None=None

    @model_validator(mode="after")
    def evidence_shape(self):
        if self.evidence_state in ("USER_REPORTED","USER_CONFIRMED"):
            if self.report_id is None or self.source_turn_id is None:
                raise ValueError("eligible occurrence requires exact report and source")
            if self.evidence_state=="USER_CONFIRMED" and self.confirmation_id is None:
                raise ValueError("confirmed occurrence requires exact confirmation")
        return self


class RecurringMetricSnapshot(BaseModel):
    """Stable evidence identity; excludes volatile read time and Goal version."""
    model_config=ConfigDict(extra="forbid",frozen=True)
    metric_version:Literal["recurring.user.count.v1"]="recurring.user.count.v1"
    goal_id:UUID
    objective_sha256:str=Field(pattern=r"^[0-9a-f]{64}$")
    criterion_sha256:str=Field(pattern=r"^[0-9a-f]{64}$")
    verb:str=Field(min_length=1,max_length=40)
    unit:str=Field(min_length=1,max_length=80)
    period:Literal["day","week","month"]
    target:int=Field(ge=1,le=12)
    calendar_timezone:Literal["UTC","Europe/Berlin"]
    window_start:date
    window_end:date
    window:GoalOutcomeWindow
    partial_initial_cycle:bool
    origin_event_ids:tuple[UUID,...]=Field(min_length=1,max_length=6)
    occurrences:tuple[RecurringMetricOccurrencePin,...]=Field(default=(),max_length=12)
    direct_report_ids:tuple[UUID,...]=Field(default=(),max_length=16)
    reported_count:int=Field(ge=0,le=12)
    confirmed_count:int=Field(ge=0,le=12)
    independently_verified_count:Literal[0]=0
    disposition:Literal["MET","UNKNOWN"]

    @model_validator(mode="after")
    def consistent_count(self):
        if (len(self.occurrences)>self.target
            or [r.ordinal for r in self.occurrences]!=list(range(1,len(self.occurrences)+1))
            or len({r.task_id for r in self.occurrences})!=len(self.occurrences)
            or len(set(self.origin_event_ids))!=len(self.origin_event_ids)
            or len(set(self.direct_report_ids))!=len(self.direct_report_ids)):
            raise ValueError("inconsistent recurring inventory")
        eligible=[r for r in self.occurrences if r.evidence_state in ("USER_REPORTED","USER_CONFIRMED")]
        confirmed=sum(r.evidence_state=="USER_CONFIRMED" for r in eligible)
        if (len({r.source_turn_id for r in eligible})!=len(eligible)
            or len({r.report_id for r in eligible})!=len(eligible)
            or self.reported_count!=len(eligible) or self.confirmed_count!=confirmed):
            raise ValueError("inconsistent recurring evidence counts")
        # A separate review approves the assessment, not an unconfirmed
        # occurrence. Direct reports may disagree; do not infer relevance.
        expected="MET" if confirmed==self.target and not self.direct_report_ids else "UNKNOWN"
        if self.disposition!=expected:
            raise ValueError("recurring disposition must follow eligible evidence")
        from .goal_cycle_contracts import cycle_bounds,cycle_instants
        if (cycle_bounds(self.period,self.window_start)!=(self.window_start,self.window_end)
            or cycle_instants(self.window_start,self.window_end,self.calendar_timezone)
                !=(self.window.start_at,self.window.end_at)):
            raise ValueError("recurring assessment requires exact canonical cycle")
        return self

    def digest(self)->str:
        encoded=json.dumps(self.model_dump(mode="json"),sort_keys=True,separators=(",",":"))
        return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


class RecurringMetricCandidate(BaseModel):
    model_config=ConfigDict(extra="forbid",frozen=True)
    goal_id:UUID
    goal_version:int=Field(ge=1)
    window:GoalOutcomeWindow
    observed_at:datetime
    previous_assessment_id:UUID|None=None
    state:Literal["OPEN","REVIEWABLE","UNAVAILABLE"]
    reason:str
    snapshot:RecurringMetricSnapshot|None=None
    snapshot_sha256:str|None=None
    dispatch_authorized:Literal[False]=False


class ReviewGoalOutcomeCommand(GoalUserCommand):
    """Exact separate user approval of one Goal-owned assessment.

    This is not a request to change Goal lifecycle, Task state, or strategy.
    The verifier must derive independent evidence from owner records.
    """
    goal_id:UUID
    expected_goal_version:int=Field(ge=1)
    window:GoalOutcomeWindow
    disposition:GoalOutcomeDisposition
    basis:Literal["USER_REPORTS","VERIFIED_AGENT_TASK","INSUFFICIENT_EVIDENCE"]
    report_ids:tuple[UUID,...]=Field(default=(),max_length=16)
    agent_completion:GoalAgentCompletionPin|None=None
    expected_previous_assessment_id:UUID|None=None

    @model_validator(mode="after")
    def evidence_shape(self):
        if len(set(self.report_ids))!=len(self.report_ids):
            raise ValueError("duplicate goal evidence pins")
        if self.basis=="RECURRING_USER_COUNT":
            if self.disposition=="NOT_MET" or self.agent_completion is not None:
                raise ValueError("recurring count cannot infer failure or independent verification")
        elif self.basis=="VERIFIED_AGENT_TASK":
            if self.disposition!="MET" or self.agent_completion is None or self.report_ids:
                raise ValueError("independent result requires exact one-time criterion and Task pin")
        elif self.basis=="USER_REPORTS":
            if self.disposition=="UNKNOWN" or not self.report_ids or self.agent_completion is not None:
                raise ValueError("reported outcome requires user evidence and explicit assessment")
        elif self.disposition!="UNKNOWN" or self.agent_completion is not None:
            raise ValueError("insufficient evidence is unknown, not failure")
        return self


class ReviewRecurringGoalOutcomeCommand(ReviewGoalOutcomeCommand):
    """Exact snapshot review; existing direct-report approval shape unchanged."""
    basis:Literal["RECURRING_USER_COUNT"]="RECURRING_USER_COUNT"
    snapshot_sha256:str=Field(pattern=r"^[0-9a-f]{64}$")


class ReadGoalOutcome(BaseModel):
    model_config=ConfigDict(extra="forbid",frozen=True)
    instance_id:UUID
    goal_id:UUID
    window:GoalOutcomeWindow


class GoalOutcomeView(BaseModel):
    model_config=ConfigDict(extra="forbid",frozen=True)
    goal_id:UUID
    goal_version:int=Field(ge=1)
    goal_status:GoalStatus
    window:GoalOutcomeWindow
    assessment_id:UUID|None=None
    recorded_disposition:GoalOutcomeDisposition|None=None
    disposition:GoalOutcomeDisposition="UNKNOWN"
    epistemic_status:Literal["USER_CONFIRMED","INDEPENDENTLY_VERIFIED","UNKNOWN"]="UNKNOWN"
    state:Literal["NO_ASSESSMENT","CURRENT","REQUIRES_REASSESSMENT"]
    report_ids:tuple[UUID,...]=()
    agent_completion:GoalAgentCompletionPin|None=None
    recurring_metric:RecurringMetricSnapshot|None=None
    recurring_metric_sha256:str|None=None
    recurring_metric_recorded_at:datetime|None=None
    goal_completion_changed:Literal[False]=False
    dispatch_authorized:Literal[False]=False

    @model_serializer(mode="wrap")
    def serialize_outcome(self,handler):
        data=handler(self)
        for field in ("recurring_metric","recurring_metric_sha256","recurring_metric_recorded_at"):
            if getattr(self,field) is None:
                data.pop(field,None)
        return data


class DeclareOneTimeGoalCommand(GoalUserCommand):
    """Explicitly classify the existing approved objective as one-time.

    No inferred classification, objective edit, or execution authority.
    """
    goal_id:UUID
    expected_goal_version:int=Field(ge=1)
    completion_policy:Literal["ONE_TIME"]="ONE_TIME"


class CloseAchievedGoalCommand(GoalUserCommand):
    goal_id:UUID
    expected_goal_version:int=Field(ge=1)
    assessment_id:UUID


class ReopenAchievedGoalCommand(GoalUserCommand):
    goal_id:UUID
    expected_goal_version:int=Field(ge=1)
    closure_id:UUID
    reason:str=Field(min_length=10,max_length=600)

    @field_validator("reason")
    @classmethod
    def substantive(cls,value):
        if len(value.strip())<10:
            raise ValueError("reopening requires a substantive reason")
        return value


class GoalLifecycleView(BaseModel):
    model_config=ConfigDict(extra="forbid",frozen=True)
    goal_id:UUID
    goal_version:int=Field(ge=1)
    status:GoalStatus
    completion_policy:Literal["UNSPECIFIED","ONE_TIME"]="UNSPECIFIED"
    declaration_current:bool=False
    closure_id:UUID|None=None
    assessment_id:UUID|None=None
    effective_achievement:bool=False
    epistemic_status:Literal["USER_CONFIRMED","INDEPENDENTLY_VERIFIED","UNKNOWN"]="UNKNOWN"
    needs_reassessment:bool=False
    dispatch_authorized:Literal[False]=False


class ProposeGoalStrategyCommand(GoalUserCommand):
    goal_id:UUID
    strategy_id:UUID
    title:str=Field(min_length=1,max_length=120)
    approach:str=Field(min_length=1,max_length=600)
    suitability_note:str=Field(min_length=1,max_length=400)

    @model_validator(mode="after")
    def nonblank(self):
        if not all(s.strip() for s in (
            self.title,self.approach,self.suitability_note
        )):
            raise ValueError("strategy fields cannot be blank")
        return self


class StrategySourcePin(BaseModel):
    model_config=ConfigDict(extra="forbid",frozen=True)
    document_id:UUID
    version:int=Field(ge=1)
    position:int=Field(ge=1)
    content_sha256:str=Field(pattern=r"^[0-9a-f]{64}$")


class ResearchGoalStrategiesCommand(GoalUserCommand):
    """Explicit local read-only research, never an external tool grant."""
    goal_id:UUID
    expected_goal_version:int=Field(ge=1)
    query:str=Field(min_length=2,max_length=100)

    @field_validator("query")
    @classmethod
    def bounded_query(cls,value):
        if not value.strip() or any(ord(c)<32 or ord(c)==127 for c in value):
            raise ValueError("invalid research query")
        return value


class ProposeResearchStrategyCommand(ProposeGoalStrategyCommand):
    expected_goal_version:int=Field(ge=1)
    research:ResearchGoalStrategiesCommand
    sources:tuple[StrategySourcePin,...]=Field(min_length=1,max_length=4)
    limitations:str=Field(min_length=10,max_length=600)

    @model_validator(mode="after")
    def research_scope(self):
        if (self.instance_id!=self.research.instance_id
                or self.expected_generation!=self.research.expected_generation
                or self.goal_id!=self.research.goal_id
                or self.expected_goal_version!=self.research.expected_goal_version):
            raise ValueError("research and strategy scope differ")
        if len(set((p.document_id,p.version,p.position) for p in self.sources))!=len(self.sources):
            raise ValueError("duplicate research source")
        if not self.limitations.strip():
            raise ValueError("strategy limitations cannot be blank")
        return self


class ResearchExternalStrategiesCommand(ResearchGoalStrategiesCommand):
    """Explicit approval discloses only this query to the fixed provider."""
    research_id:UUID
    provider:Literal["CROSSREF"]="CROSSREF"


class ResearchGoalTaskCommand(ResearchExternalStrategiesCommand):
    """Separate consent for one approved Goal-derived reference discovery Task.

    Context stays local. The exact query is the only provider disclosure.
    """
    task_id:UUID
    expected_task_version:int=Field(ge=1)
    context_review:str=Field(min_length=10,max_length=600)

    @field_validator("context_review")
    @classmethod
    def reviewed_context(cls,value):
        if len(value.strip())<10 or any(ord(c)<32 or ord(c)==127 for c in value):
            raise ValueError("research task needs a substantive local context review")
        return value


class ExternalResearchPin(BaseModel):
    model_config=ConfigDict(extra="forbid",frozen=True)
    research_id:UUID
    claim_generation:int=Field(ge=1)
    ordinal:int=Field(ge=1,le=4)
    content_sha256:str=Field(pattern=r"^[0-9a-f]{64}$")


class ProposeExternalResearchStrategyCommand(ProposeGoalStrategyCommand):
    expected_goal_version:int=Field(ge=1)
    research_id:UUID
    external_sources:tuple[ExternalResearchPin,...]=Field(min_length=1,max_length=4)
    limitations:str=Field(min_length=10,max_length=600)

    @model_validator(mode="after")
    def scope(self):
        if (any(p.research_id!=self.research_id for p in self.external_sources)
                or len({p.claim_generation for p in self.external_sources})!=1
                or len({p.ordinal for p in self.external_sources})!=len(self.external_sources)
                or not self.limitations.strip()):
            raise ValueError("invalid external research pins or limitations")
        return self


class ResearchSynthesisCommand(GoalUserCommand):
    """Approve a specific source retrieval and bounded model input."""
    synthesis_id:UUID
    goal_id:UUID
    expected_goal_version:int=Field(ge=1)
    reference:ExternalResearchPin
    pmcid:str=Field(pattern=r"^PMC[0-9]{1,12}$")
    objective:str=Field(min_length=1,max_length=600)
    success_criterion:str=Field(min_length=1,max_length=600)
    context:str=Field(max_length=600)
    model_id:str=Field(min_length=1,max_length=128)
    provider:Literal["EUROPE_PMC"]="EUROPE_PMC"

    @field_validator("objective","success_criterion","context","model_id")
    @classmethod
    def bounded_input(cls,value):
        if any(ord(c)<32 or ord(c)==127 for c in value):
            raise ValueError("invalid synthesis input")
        return value

    @model_validator(mode="after")
    def nonblank_context(self):
        if not all(s.strip() for s in (self.objective,self.success_criterion,self.model_id)):
            raise ValueError("synthesis objective, criterion and model must be nonblank")
        return self


class ProposeSynthesizedStrategyCommand(ProposeExternalResearchStrategyCommand):
    """Exact reviewed draft, not authority to generate or execute a method."""
    synthesis_id:UUID
    synthesis_generation:int=Field(ge=1)
    synthesis_sha256:str=Field(pattern=r"^[0-9a-f]{64}$")
    review_note:str=Field(min_length=10,max_length=400)

    @model_validator(mode="after")
    def reviewed_source(self):
        if len(self.external_sources)!=1 or not self.review_note.strip():
            raise ValueError("synthesis review requires one exact source and substantive review")
        return self


class SelectGoalStrategyCommand(GoalUserCommand):
    goal_id:UUID
    strategy_id:UUID
    expected_goal_version:int=Field(ge=1)


class ReviewResearchSuitabilityCommand(GoalUserCommand):
    """Authenticated contextual judgment, not verified safety or effectiveness."""
    goal_id:UUID
    strategy_id:UUID
    expected_goal_version:int=Field(ge=1)
    snapshot_sha256:str=Field(pattern=r"^[0-9a-f]{64}$")
    expected_previous_review_id:UUID|None=None
    decision:Literal["CONSIDER","DEFER","REJECT"]
    context:str=Field(min_length=10,max_length=400)
    relevance:str=Field(min_length=10,max_length=400)
    evidence_limits:str=Field(min_length=10,max_length=400)
    risks:str=Field(min_length=10,max_length=400)
    feasibility:str=Field(min_length=10,max_length=400)
    alternatives:str=Field(min_length=10,max_length=400)

    @field_validator("context","relevance","evidence_limits","risks","feasibility","alternatives")
    @classmethod
    def substantive(cls,value):
        if len(value.strip())<10 or any(ord(c)<32 or ord(c)==127 for c in value):
            raise ValueError("suitability review requires substantive single-line notes")
        return value


StrategyFeedback=Literal["NOT_REPORTED","HELPFUL","MIXED","UNHELPFUL","DISCOMFORT"]
StrategyBarrier=Literal["UNKNOWN","NONE","IMPLEMENTATION_BARRIER","CONTEXT_CONSTRAINT",
                        "PREFERENCE_MISMATCH","METHOD_LIMITATION","ADVERSE_EXPERIENCE"]
StrategyReviewAction=Literal["COLLECT_EVIDENCE","CONTINUE_OBSERVATION","DIAGNOSE_BARRIERS",
    "REVIEW_ALTERNATIVES","REASSESS_EVIDENCE","REVIEW_CANDIDATES","NO_ACTIVE_GOAL"]


class ReviewStrategyEffectivenessCommand(GoalUserCommand):
    """User-reviewed association, never independent causal effectiveness."""
    goal_id:UUID
    expected_goal_version:int=Field(ge=1)
    selection_id:UUID
    strategy_id:UUID
    window:GoalOutcomeWindow
    outcome_assessment_id:UUID
    feedback:StrategyFeedback="NOT_REPORTED"
    barrier:StrategyBarrier="UNKNOWN"
    expected_previous_review_id:UUID|None=None

    @model_validator(mode="after")
    def feedback_shape(self):
        if self.feedback=="NOT_REPORTED" and self.barrier!="UNKNOWN":
            raise ValueError("unreported feedback cannot establish a barrier")
        if self.feedback=="HELPFUL" and self.barrier not in ("NONE","UNKNOWN"):
            raise ValueError("mixed or adverse feedback requires explicit classification")
        if self.feedback in ("MIXED","UNHELPFUL","DISCOMFORT") and self.barrier=="NONE":
            raise ValueError("negative feedback must not imply absence of barriers")
        return self


class ReviewGoalLearningCommand(GoalUserCommand):
    """Review a bounded evidence snapshot, not an adaptation or execution grant."""
    goal_id:UUID
    expected_goal_version:int=Field(ge=1)
    selection_id:UUID
    snapshot_sha256:str=Field(pattern=r"^[0-9a-f]{64}$")
    decision:Literal["ACCEPT","REJECT"]
    expected_previous_learning_id:UUID|None=None
    review_window:GoalOutcomeWindow|None=None

    @model_serializer(mode="wrap")
    def serialize_learning_review(self,handler):
        # Preserve pre-F7.2 receipt fingerprints and approval challenges.
        data=handler(self)
        if self.review_window is None:
            data.pop("review_window",None)
        return data


class StrategySelectionView(BaseModel):
    model_config=ConfigDict(extra="forbid",frozen=True)
    selection_id:UUID
    strategy_id:UUID
    selected_at:datetime
    superseded_at:datetime|None=None
    state:Literal["SELECTED","SUPERSEDED"]
    evidence_current:bool


class StrategyEffectivenessView(BaseModel):
    model_config=ConfigDict(extra="forbid",frozen=True)
    review_id:UUID
    selection_id:UUID
    strategy_id:UUID
    outcome_assessment_id:UUID
    window:GoalOutcomeWindow
    state:Literal["CURRENT","REQUIRES_REASSESSMENT"]
    outcome:GoalOutcomeDisposition="UNKNOWN"
    outcome_basis:GoalOutcomeBasis|None=None
    feedback:StrategyFeedback="NOT_REPORTED"
    barrier:StrategyBarrier="UNKNOWN"
    next_review:StrategyReviewAction
    independently_verified_effectiveness:Literal[False]=False


class GoalStrategyEffectivenessView(BaseModel):
    model_config=ConfigDict(extra="forbid",frozen=True)
    goal_id:UUID
    goal_version:int=Field(ge=1)
    selected_strategy_id:UUID|None=None
    selected_selection_id:UUID|None=None
    selections:tuple[StrategySelectionView,...]=()
    reviews:tuple[StrategyEffectivenessView,...]=()
    history_truncated:bool=False
    next_review:StrategyReviewAction
    recommendation_review_id:UUID|None=None
    pending_feedback_review:bool=False
    alternative_candidate_ids:tuple[UUID,...]=()
    alternatives_truncated:bool=False
    strategy_changed:Literal[False]=False
    dispatch_authorized:Literal[False]=False


GoalConflictKind=Literal["RESOURCE","OUTCOME","DEADLINE","AUTHORIZATION"]
GoalArbitrationDecision=Literal["REVIEW_REQUIRED","PREFER","RESOLVED"]
GoalArbitrationState=Literal["REVIEW_REQUIRED","PREFERENCE_CURRENT","RESOLVED",
    "REASSESSMENT_REQUIRED","INACTIVE","EXPIRED","DEADLINE_REVIEW","CONFLICT_REVIEW"]


class GoalArbitrationDefinition(BaseModel):
    model_config=ConfigDict(extra="forbid",frozen=True)
    """Explicit pairwise assessment; preference is nonexclusive and not authority."""
    goal_id:UUID
    other_goal_id:UUID
    expected_goal_version:int=Field(ge=1)
    expected_other_goal_version:int=Field(ge=1)
    conflict_kind:GoalConflictKind
    decision:GoalArbitrationDecision
    preferred_goal_id:UUID|None=None
    expires_at:datetime|None=None
    expected_revision:int=Field(ge=0)

    @model_validator(mode="after")
    def arbitration_shape(self):
        if self.goal_id==self.other_goal_id:
            raise ValueError("arbitration requires distinct Goals")
        if self.decision=="PREFER":
            if self.conflict_kind!="RESOURCE" or self.preferred_goal_id not in (
                self.goal_id,self.other_goal_id
            ):
                raise ValueError("only a resource conflict admits a pairwise preference")
        elif self.preferred_goal_id is not None or self.expires_at is not None:
            raise ValueError("only a preference carries a preferred Goal or expiry")
        if self.decision=="RESOLVED" and self.expected_revision==0:
            raise ValueError("resolution requires an existing conflict")
        if self.expires_at is not None and (
            self.expires_at.tzinfo is None or self.expires_at.utcoffset() is None
        ):
            raise ValueError("preference expiry requires explicit timezone")
        return self


class SetGoalArbitrationCommand(GoalUserCommand,GoalArbitrationDefinition):
    pass


class GoalArbitrationView(BaseModel):
    model_config=ConfigDict(extra="forbid",frozen=True)
    arbitration_id:UUID
    goal_id:UUID
    other_goal_id:UUID
    goal_version:int=Field(ge=1)
    other_goal_version:int=Field(ge=1)
    conflict_kind:GoalConflictKind
    recorded_decision:GoalArbitrationDecision
    revision:int=Field(ge=1)
    state:GoalArbitrationState
    preferred_goal_id:UUID|None=None
    expires_at:datetime|None=None
    event_id:UUID
    clarification_required:bool
    exclusive:Literal[False]=False
    dispatch_authorized:Literal[False]=False


class GoalArbitrationList(BaseModel):
    model_config=ConfigDict(extra="forbid",frozen=True)
    entries:tuple[GoalArbitrationView,...]=()
    truncated:bool=False


class ReviewGoalContributionCommand(GoalUserCommand):
    """Explicit child contribution review, supplementary to original delegation."""
    parent_goal_id:UUID
    child_goal_id:UUID
    expected_parent_version:int=Field(ge=1)
    expected_child_version:int=Field(ge=1)
    expected_previous_review_id:UUID|None=None
    decision:Literal["ACCEPT","RETIRE"]
    reason:str=Field(min_length=1,max_length=400)
    parent_quote:str|None=Field(default=None,min_length=1,max_length=600)
    child_quote:str|None=Field(default=None,min_length=1,max_length=600)
    parent_evidence_ids:tuple[UUID,...]=Field(default=(),max_length=3)

    @model_validator(mode="after")
    def contribution_shape(self):
        if self.parent_goal_id==self.child_goal_id or not self.reason.strip():
            raise ValueError("contribution requires distinct Goals and reason")
        if len(set(self.parent_evidence_ids))!=len(self.parent_evidence_ids):
            raise ValueError("duplicate contribution evidence")
        if self.decision=="ACCEPT":
            if not self.parent_quote or not self.parent_quote.strip() or not self.child_quote or not self.child_quote.strip():
                raise ValueError("accepted contribution requires exact objective quotes")
        elif self.expected_previous_review_id is None or self.parent_quote is not None or self.child_quote is not None or self.parent_evidence_ids:
            raise ValueError("retirement requires an existing review and no positive proof")
        return self


class ReviewGoalPlanCommand(GoalUserCommand):
    """Accept an exact bounded planning assessment, not an execution grant."""
    goal_id:UUID
    expected_goal_version:int=Field(ge=1)
    expected_previous_review_id:UUID|None=None
    snapshot_sha256:str=Field(pattern=r"^[0-9a-f]{64}$")
    decision:Literal["SUFFICIENT_FOR_NOW","ADDITIONAL_BRANCH_NEEDED"]
    reason:str=Field(min_length=1,max_length=400)
    expansion_context_sha256:str|None=Field(default=None,pattern=r"^[0-9a-f]{64}$")

    @model_serializer(mode="wrap")
    def serialize_review(self,handler):
        data=handler(self)
        if self.expansion_context_sha256 is None:
            data.pop("expansion_context_sha256",None)
        return data

    @field_validator("reason")
    @classmethod
    def reason_not_blank(cls,value):
        if not value.strip():
            raise ValueError("planning review requires a reason")
        return value


class GoalCommandResult(BaseModel):
    model_config=ConfigDict(extra="forbid",frozen=True)
    goal_id:UUID
    goal_version:int=Field(ge=1)
    event_id:UUID
    action:Literal[
        "GOAL_CREATED","STATUS_CHANGED","EVIDENCE_RECORDED",
        "STRATEGY_PROPOSED","STRATEGY_SELECTED","OUTCOME_REVIEWED","EXTERNAL_RESEARCH_STAGED","RESEARCH_SYNTHESIS_STAGED",
        "ONE_TIME_DECLARED","GOAL_ACHIEVED","GOAL_REOPENED",
        "RELATIONSHIP_ADDED","RELATIONSHIP_REMOVED","STRATEGY_EFFECTIVENESS_REVIEWED","GOAL_ARBITRATION_RECORDED","GOAL_LEARNING_REVIEWED",
        "GOAL_CONTRIBUTION_REVIEWED","GOAL_PLAN_REVIEWED","RESEARCH_SUITABILITY_REVIEWED",
    ]
    entity_id:UUID
    replayed:bool=False


class GoalView(BaseModel):
    model_config=ConfigDict(extra="forbid",frozen=True)
    goal_id:UUID
    parent_goal_id:UUID|None
    depth:int=Field(ge=0,le=5)
    title:str
    desired_outcome:str
    success_criterion:str
    horizon:GoalHorizon
    target_at:datetime|None=None
    evaluation_start_at:datetime|None=None
    evaluation_end_at:datetime|None=None
    status:GoalStatus
    completion_policy:Literal["UNSPECIFIED","ONE_TIME"]="UNSPECIFIED"
    related_group_id:UUID|None=None
    related_position:int|None=Field(default=None,ge=1,le=4)
    creation_authority:Literal["USER_APPROVED","DELEGATED_MILESTONE","DELEGATED_VERIFIED","DELEGATED_REVIEWED"]="USER_APPROVED"
    version:int=Field(ge=1)
    selected_strategy_id:UUID|None
    evidence_count:int=Field(ge=0)


class StrategyView(BaseModel):
    model_config=ConfigDict(extra="forbid",frozen=True)
    strategy_id:UUID
    goal_id:UUID
    title:str
    approach:str
    suitability_note:str
    status:Literal["CANDIDATE"]


class EvidenceView(BaseModel):
    model_config=ConfigDict(extra="forbid",frozen=True)
    evidence_id:UUID
    goal_id:UUID
    kind:EvidenceKind
    epistemic_status:Literal["USER_REPORTED"]="USER_REPORTED"
    classification_status:Literal["UNREVIEWED"]="UNREVIEWED"
    source_turn_id:UUID
    source_quote:str

def goal_action_approval_phrase(command:GoalUserCommand)->str:
    """Generate a separate, exact user approval challenge for a proposed action.

    The digest binds the target, expected version, original evidence, and
    action-specific payload. Retry and selection metadata are excluded.
    """
    if not isinstance(command,(
        CreateGoalCommand,SetGoalStatusCommand,SelectGoalStrategyCommand,SetPlanningInputCommand,
        RecordMethodObstacleCommand,ResearchGoalStrategiesCommand,ResearchSynthesisCommand,ProposeResearchStrategyCommand,ProposeExternalResearchStrategyCommand,ReviewGoalOutcomeCommand,
        DeclareOneTimeGoalCommand,CloseAchievedGoalCommand,ReopenAchievedGoalCommand,
        SetGoalRelationshipCommand,ReviewStrategyEffectivenessCommand,SetGoalArbitrationCommand,
        ReviewGoalLearningCommand,ReviewGoalContributionCommand,ReviewGoalPlanCommand,ReviewResearchSuitabilityCommand,
    )):
        raise ValueError("action does not require approval")
    payload=command.model_dump(
        mode="json",
        exclude={"approval_turn_id","idempotency_key","expected_generation"},
    )
    encoded=json.dumps(
        {"command_type":type(command).__name__,"payload":payload},
        sort_keys=True,separators=(",",":"),
    ).encode("utf-8")
    return "APPROVE GOAL CHANGE "+hashlib.sha256(encoded).hexdigest()[:24].upper()
