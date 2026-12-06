"""P3-F1.2a: bounded Task criterion qualification, not completion authority."""
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class TextStatisticsCriterion(BaseModel):
    """The first supported, explicitly approved deterministic task criterion.

    Render into CreateTaskCommand.completion_criterion before user approval.
    There is no parsing or reinterpretation of arbitrary existing task text.
    """
    model_config = ConfigDict(frozen=True, extra="forbid")
    kind: Literal["TEXT_STATISTICS_V1"] = "TEXT_STATISTICS_V1"
    input_text: str = Field(min_length=1, max_length=600)
    max_words: int = Field(ge=1, le=20, strict=True)

    @field_validator("input_text")
    @classmethod
    def canonical_input(cls, text: str) -> str:
        if not text.strip() or text != text.strip() or "\x00" in text:
            raise ValueError("criterion input must be nonblank canonical text")
        return text

    def render(self) -> str:
        return (
            f"Return exact text.statistics.v1 output with max_words={self.max_words} "
            f"for the following input:\n{self.input_text}"
        )


class ResearchReferenceCriterion(BaseModel):
    """Registered reference retrieval criterion, not source quality or effectiveness."""
    model_config = ConfigDict(frozen=True,extra="forbid")
    kind: Literal["CROSSREF_REFERENCES_V1"] = "CROSSREF_REFERENCES_V1"
    query: str = Field(min_length=2,max_length=100)

    @field_validator("query")
    @classmethod
    def canonical_query(cls,value):
        if not value.strip() or value!=value.strip() or any(ord(c)<32 or ord(c)==127 for c in value):
            raise ValueError("criterion query must be canonical")
        return value

    def render(self)->str:
        from .external_research_contracts import RESEARCH_TASK_CRITERION
        return RESEARCH_TASK_CRITERION


class ReadAgentTaskOutcome(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    instance_id: UUID
    task_id: UUID
    operation_id: UUID
    criterion: TextStatisticsCriterion | ResearchReferenceCriterion


class PrerequisiteEvidencePin(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    task_id: UUID
    confirmation_id: UUID


class AgentTaskEvidencePin(BaseModel):
    """Point-in-time evidence, never a permission or a commit token."""
    model_config = ConfigDict(frozen=True, extra="forbid")
    goal_id: UUID
    task_version: int = Field(ge=1)
    operation_version: int = Field(ge=0)
    claim_generation: int = Field(ge=1)
    run_id: UUID
    run_version: int = Field(ge=1)
    step_event_id: UUID
    step_version: int = Field(ge=1)
    selection_generation: int = Field(ge=1)
    memory_revision: int = Field(ge=0)
    criterion_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    result_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    prerequisites: tuple[PrerequisiteEvidencePin, ...] = ()


class ResearchTaskEvidencePin(BaseModel):
    """Exact completed provider attempt, with no ProcedureRun identity."""
    model_config=ConfigDict(frozen=True,extra="forbid")
    goal_id:UUID
    task_version:int=Field(ge=1)
    operation_version:int=Field(ge=0)
    claim_generation:int=Field(ge=1)
    selection_generation:int=Field(ge=1)
    memory_revision:int=Field(ge=0)
    criterion_sha256:str=Field(pattern=r"^[0-9a-f]{64}$")
    result_sha256:str=Field(pattern=r"^[0-9a-f]{64}$")
    query_sha256:str=Field(pattern=r"^[0-9a-f]{64}$")
    reference_count:int=Field(ge=0,le=4)


OutcomeReason = Literal[
    "CRITERION_MATCHED", "OUTPUT_MISMATCH", "UNSUPPORTED_TASK",
    "UNSUPPORTED_CRITERION", "OPERATION_NOT_COMPLETED", "RESULT_NOT_RECONCILED",
    "RESULT_NOT_CURRENT", "INPUT_NOT_APPROVED", "PREREQUISITES_CHANGED",
    "SOURCE_STALE",
]


class AgentTaskOutcomeAssessment(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    task_id: UUID
    operation_id: UUID
    disposition: Literal["MATCHED", "MISMATCH", "UNKNOWN"]
    reason: OutcomeReason
    proof: AgentTaskEvidencePin | ResearchTaskEvidencePin | None = None
    # Deliberately cannot be interpreted as a Task completion or dispatch grant.
    task_completion_changed: Literal[False] = False
    dispatch_authorized: Literal[False] = False

    @model_validator(mode="after")
    def consistent(self):
        if self.disposition == "MATCHED":
            valid = self.reason == "CRITERION_MATCHED" and self.proof is not None
        elif self.disposition == "MISMATCH":
            valid = self.reason == "OUTPUT_MISMATCH" and self.proof is not None
        else:
            valid = self.proof is None and self.reason not in (
                "CRITERION_MATCHED", "OUTPUT_MISMATCH",
            )
        if isinstance(self.proof,ResearchTaskEvidencePin):
            valid=valid and ((self.disposition=="MATCHED")==bool(self.proof.reference_count))
        if not valid:
            raise ValueError("outcome disposition, reason and evidence disagree")
        return self

class AcceptAgentTaskOutcome(ReadAgentTaskOutcome):
    """Internal owner command; does not accept a caller-supplied assessment."""
    expected_task_version: int = Field(ge=1)
    expected_generation: int = Field(ge=1)
    idempotency_key: str = Field(min_length=1, max_length=128)


class AgentTaskCompletionResult(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    task_id: UUID
    completion_id: UUID
    version: int = Field(ge=2)
    event_id: UUID
    status: Literal["AGENT_VERIFIED"] = "AGENT_VERIFIED"
    replayed: bool = False
