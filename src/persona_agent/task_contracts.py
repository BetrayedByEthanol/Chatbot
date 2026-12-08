"""Phase 3 P3-02: bounded task DAG and evidence/actionability contracts.

A task describes work and evidence requirements, not an executable operation.
No task can be verified by advice, prediction, or its own user report.
"""
import hashlib
import json
from datetime import date, datetime
from typing import Literal
from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field, model_validator, field_validator, model_serializer

Executor = Literal["USER", "AGENT"]
TaskStatus = Literal["PLANNED", "USER_REPORTED_DONE", "USER_CONFIRMED", "NEEDS_REVIEW", "CANCELLED", "AGENT_VERIFIED"]
EvidencePolicy = Literal["USER_CONFIRMATION", "OPERATION_RESULT"]
PriorityRule = Literal[
    "PREFER_OVER", "CLEAR_PREFERENCE", "SUSPEND", "RESUME",
    "SET_DEADLINE", "CLEAR_DEADLINE", "RUN_AFTER", "CLEAR_RUN_AFTER",
    "ONLY", "CLEAR_ONLY",
]

class TaskUserCommand(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    instance_id: UUID
    expected_generation: int = Field(ge=1)
    idempotency_key: str = Field(min_length=1, max_length=128)
    conversation_id: UUID
    evidence_turn_id: UUID
    evidence_quote: str = Field(min_length=1, max_length=300)
    approval_turn_id: UUID | None = None

    @field_validator('evidence_quote')
    @classmethod
    def nonempty_quote(cls, value: str) -> str:
        if not value.strip():
            raise ValueError('source quote must not be blank')
        return value

class CreateTaskCommand(TaskUserCommand):
    task_id: UUID
    goal_id: UUID
    expected_goal_version: int = Field(ge=1)
    title: str = Field(min_length=1, max_length=160)
    action_description: str = Field(min_length=1, max_length=800)
    completion_criterion: str = Field(min_length=1, max_length=800)
    evidence_requirement: str = Field(min_length=1, max_length=800)
    executor: Executor
    capability: str | None = Field(default=None, min_length=1, max_length=120)

    @model_validator(mode="after")
    def validate_task(self):
        if not all(x.strip() for x in (self.title, self.action_description, self.completion_criterion, self.evidence_requirement)):
            raise ValueError("task descriptions must not be blank")
        if self.executor == "AGENT" and not self.capability:
            raise ValueError("agent task needs a declared capability")
        if self.executor == "USER" and self.capability is not None:
            raise ValueError("user task cannot declare an agent capability")
        return self

class CreateGoalDrivenResearchTaskCommand(CreateTaskCommand):
    """Explicit approval of an owner-derived research proposal, never disclosure."""
    proposal_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    query: str = Field(min_length=2,max_length=100)

    @field_validator("query")
    @classmethod
    def canonical_query(cls,value):
        if not value.strip() or value!=value.strip() or any(ord(c)<32 or ord(c)==127 for c in value):
            raise ValueError("research query must be canonical")
        return value


class CreateRecurringTaskCommand(CreateTaskCommand):
    """Explicit approval of one owner-derived occurrence in a UTC cycle."""
    window_start: date
    window_end: date
    ordinal: int = Field(ge=1,le=12)

    @model_validator(mode="after")
    def recurring_scope(self):
        if self.executor!="USER" or self.capability is not None:
            raise ValueError("recurring occurrence is a user action only")
        if self.window_end<=self.window_start:
            raise ValueError("recurring cycle must increase")
        return self


class AddTaskDependencyCommand(TaskUserCommand):
    task_id: UUID
    prerequisite_task_id: UUID
    expected_goal_version: int = Field(ge=1)

    @model_validator(mode="after")
    def no_self_edge(self):
        if self.task_id == self.prerequisite_task_id:
            raise ValueError("task cannot depend on itself")
        return self

class CancelTaskCommand(TaskUserCommand):
    task_id: UUID
    expected_task_version: int = Field(ge=1)


class ConfirmCancellationProvenanceCommand(TaskUserCommand):
    """Re-attest legacy cancellation source without executing it again.

    Fresh evidence_turn_id and approval_turn_id form the two authenticated
    turns required for a new source attestation. original_source_turn_id
    remains the historical turn that the P4 epoch must reconcile.
    """
    task_id: UUID
    expected_task_version: int = Field(ge=1)
    original_cancel_event_id: UUID
    original_conversation_id: UUID
    original_source_turn_id: UUID


class ReportTaskOutcomeCommand(TaskUserCommand):
    task_id: UUID
    expected_task_version: int = Field(ge=1)
    report: Literal["DONE", "OBSTACLE"]

class ConfirmUserTaskCommand(TaskUserCommand):
    task_id: UUID
    expected_task_version: int = Field(ge=1)
    report_id: UUID


class CorrectTaskOutcomeCommand(TaskUserCommand):
    """Supersede the latest report or current confirmation; do not erase evidence."""

    task_id: UUID
    expected_task_version: int = Field(ge=1)
    superseded_report_id: UUID | None = None
    superseded_confirmation_id: UUID | None = None
    reason: str = Field(min_length=10, max_length=800)

    @model_validator(mode="after")
    def exactly_one_target(self):
        if (self.superseded_report_id is None) == (
            self.superseded_confirmation_id is None
        ):
            raise ValueError("correction requires exactly one report or confirmation")
        if not self.reason.strip() or len(self.reason.strip()) < 10:
            raise ValueError("correction requires a substantive reason")
        return self


class ReopenVerifiedAgentTaskCommand(TaskUserCommand):
    """Correct the exact accepted result and explicitly request replanning.

    Reopening is not a new operation grant; a fresh run and approval are
    required. Historical evidence and dependent pins remain unchanged.
    """
    task_id: UUID
    expected_task_version: int = Field(ge=1)
    completion_id: UUID
    reason: str = Field(min_length=10, max_length=800)

    @field_validator("reason")
    @classmethod
    def substantive(cls, value: str) -> str:
        if len(value.strip()) < 10:
            raise ValueError("reopening requires a substantive reason")
        return value


class SetTaskPriorityCommand(TaskUserCommand):
    task_id: UUID
    expected_task_version: int = Field(ge=1)
    rule: PriorityRule
    other_task_id: UUID | None = None
    deadline: datetime | None = None

    @model_validator(mode="after")
    def rule_args(self):
        if self.rule in ("PREFER_OVER", "RUN_AFTER"):
            if self.other_task_id is None or self.other_task_id == self.task_id or self.deadline is not None:
                raise ValueError("relative priority needs distinct other task only")
        elif self.rule == "SET_DEADLINE":
            if self.deadline is None or self.other_task_id is not None or self.deadline.tzinfo is None or self.deadline.utcoffset() is None:
                raise ValueError("deadline must be timezone-aware and standalone")
        elif self.other_task_id is not None or self.deadline is not None:
            raise ValueError("standalone priority changes cannot carry deadline or other task")
        return self

class TaskCommandResult(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    task_id: UUID
    version: int
    event_id: UUID
    action: Literal["TASK_CREATED", "DEPENDENCY_ADDED", "OUTCOME_REPORTED", "USER_COMPLETION_CONFIRMED", "OUTCOME_CORRECTED", "PRIORITY_SET", "TASK_CANCELLED", "CANCELLATION_PROVENANCE_CONFIRMED", "AGENT_COMPLETION_REOPENED"]
    report_id: UUID | None = None
    confirmation_id: UUID | None = None
    correction_id: UUID | None = None
    replayed: bool = False

class TaskRecurringWindow(BaseModel):
    """Existing immutable slot instants; not an ordinary-task scheduling rule."""
    model_config = ConfigDict(extra="forbid", frozen=True)
    start_at: datetime
    end_at: datetime
    calendar_timezone: Literal["UTC", "Europe/Berlin"]

    @model_validator(mode="after")
    def valid_window(self):
        if (self.start_at.utcoffset() is None or self.end_at.utcoffset() is None
            or self.end_at <= self.start_at):
            raise ValueError("invalid recurring task window")
        return self


class TaskView(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    task_id: UUID
    goal_id: UUID
    title: str
    action_description: str
    executor: Executor
    evidence_policy: EvidencePolicy
    completion_criterion: str
    evidence_requirement: str
    capability: str | None
    status: TaskStatus
    version: int
    actionable: bool
    blockers: tuple[str, ...]
    prerequisite_ids: tuple[UUID, ...]
    preferred_over: tuple[UUID, ...]
    run_after: tuple[UUID, ...]
    deadline: datetime | None
    exclusive_only: bool = False
    recurring_window: TaskRecurringWindow | None = None

    @model_serializer(mode="wrap")
    def serialize_view(self, handler):
        # Ordinary Task planning snapshot digests retain their existing shape.
        data = handler(self)
        if self.recurring_window is None:
            data.pop("recurring_window", None)
        return data

    # Includes transitive prerequisites: a corrected ancestor invalidates
    # descendant readiness without rewriting anyone else's confirmation.
    unmet_dependencies: tuple[UUID, ...] = ()
    effective_completion: bool = False
    completion_id: UUID | None = None
    independently_verified: bool = False
    needs_reassessment: bool = False
    # Readiness does not authorize tool execution; P0 still rejects task_id.
    dispatch_authorized: Literal[False] = False

def task_approval_phrase(command: TaskUserCommand) -> str:
    """A separate user turn confirms this exact action-specific payload."""
    payload = command.model_dump(mode="json", exclude={
        "approval_turn_id", "idempotency_key", "expected_generation"
    })
    encoded = json.dumps({"action": type(command).__name__, "payload": payload},
                         sort_keys=True, separators=(",", ":")).encode()
    return "APPROVE TASK CHANGE " + hashlib.sha256(encoded).hexdigest()[:24].upper()
