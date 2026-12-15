"""ADM-B6: fixed deployment-local worker control protocol.

The existing supervisor alone interprets these commands. Neither a worker
setting nor an acknowledgment grants persona execution or operation authority.
"""
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StrictBool, field_validator

from .local_worker import WORKERS

WorkerAction = Literal["enable", "disable", "restart"]
WorkerState = Literal[
    "RUNNING", "WAITING", "BACKOFF", "RESTART_LIMIT", "SPAWN_FAILED",
    "DRAINING", "RESTART_PENDING", "DRAIN_TIMEOUT", "DISABLED",
    "NOT_CONFIGURED", "SUPERVISOR_DRAINING",
]
WorkerOutcome = Literal[
    "ACCEPTED", "NO_CHANGE", "STALE", "BLOCKED", "SIGNAL_FAILED",
    "BUSY", "UNKNOWN", "UNAVAILABLE",
]
DRAIN_SECONDS = 10
REVISION_PATTERN = r"^(0|[1-9][0-9]{0,18})$"


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)


class RegisteredRole(Contract):
    role: str = Field(strict=True)

    @field_validator("role")
    @classmethod
    def registered(cls, value):
        if value not in WORKERS:
            raise ValueError("unregistered worker")
        return value


class WorkerChange(RegisteredRole):
    action: WorkerAction
    expected_epoch: UUID
    expected_revision: str = Field(strict=True, pattern=REVISION_PATTERN)


class WorkerActionRequest(WorkerChange):
    confirmed: StrictBool

    def change(self):
        return WorkerChange.model_validate(self.model_dump(exclude={"confirmed"}))


class WorkerView(RegisteredRole):
    configured: StrictBool
    enabled: StrictBool
    revision: str = Field(strict=True, pattern=REVISION_PATTERN)
    state: WorkerState
    process_alive: StrictBool
    last_drain_timed_out: StrictBool = False
    drain_remaining_seconds: float | None = Field(default=None, ge=0, le=DRAIN_SECONDS)
    retry_after_seconds: float | None = Field(default=None, ge=0, le=60)
    # This is the existing supervisor's rolling start-attempt count, not
    # a counter of operation retries, failures, or successful executions.
    recent_start_attempts: int = Field(strict=True, ge=0, le=5)


class WorkerSnapshot(Contract):
    epoch: UUID
    workers: list[WorkerView] = Field(max_length=len(WORKERS))

    @field_validator("workers")
    @classmethod
    def all_registered_once(cls, values):
        if len(values) != len(WORKERS) or {v.role for v in values} != set(WORKERS):
            raise ValueError("incomplete or duplicate worker snapshot")
        return values
