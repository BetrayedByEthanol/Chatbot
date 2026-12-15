"""ADM-6A: process-local level control, not a persona configuration owner.

The same-UID supervisor is the sole writer. Audit is a bounded runtime
journal, not a durable configuration receipt. No new retention obligation.
"""
from collections import deque
from datetime import datetime, timezone
from typing import Literal
from uuid import UUID, uuid4

from pydantic import Field, StrictBool

from .diagnostics import DiagnosticBuffer, Severity
from .local_worker import WORKERS
from .worker_control_contracts import Contract, RegisteredRole, REVISION_PATTERN

Level=Literal["TRACE","DEBUG","INFO","WARNING","ERROR"]
Outcome=Literal["APPLIED","NO_CHANGE","STALE","BLOCKED","UNSUPPORTED"]
AUDIT_LIMIT=32


class LevelChange(Contract):
    expected_epoch: UUID
    expected_revision: str = Field(strict=True,pattern=REVISION_PATTERN)
    level: Level


class LevelRequest(LevelChange):
    confirmed: StrictBool

    def change(self):
        return LevelChange.model_validate(self.model_dump(exclude={"confirmed"}))


class LevelAudit(Contract):
    sequence: str
    recorded_at: datetime
    previous_level: Level | None
    requested_level: Level
    effective_level: Level | None
    revision: str
    outcome: Outcome
    authority: Literal["SAME_UID_OPERATOR"]="SAME_UID_OPERATOR"


class WorkerLevel(RegisteredRole):
    configured: StrictBool
    live_adjustment: Literal["UNSUPPORTED"]="UNSUPPORTED"
    effective_level: None = None


class LevelSnapshot(Contract):
    epoch: UUID
    revision: str = Field(pattern=REVISION_PATTERN)
    effective_level: Level | None
    application_control: Literal["SUPPORTED","UNSUPPORTED","DRAINING"]
    workers: list[WorkerLevel] = Field(max_length=len(WORKERS))
    audit: list[LevelAudit] = Field(max_length=AUDIT_LIMIT)
    audit_truncated: StrictBool
    audit_persistence: Literal["RUNTIME_LIFETIME"]="RUNTIME_LIFETIME"
    raw_content_enabled: Literal[False]=False


class LevelResult(Contract):
    outcome: Literal["APPLIED","NO_CHANGE","STALE","BLOCKED","UNSUPPORTED","BUSY","UNKNOWN","UNAVAILABLE"]
    snapshot: LevelSnapshot | None


class RuntimeDiagnosticLevels:
    """Only invoked by the serial supervisor control loop.

    Level readback is the actual buffer threshold under its own short
    mutex. No database or file IO, worker restart or collection opt-in.
    """
    def __init__(self,buffer,workers):
        self._buffer=buffer if type(buffer) is DiagnosticBuffer else None
        self._workers=tuple(workers)
        self._epoch=uuid4()
        self._revision=0
        self._sequence=0
        self._audit=deque(maxlen=AUDIT_LIMIT)

    def _level(self):
        return self._buffer.minimum_level.name if self._buffer is not None else None

    def snapshot(self,*,draining=False):
        return LevelSnapshot(epoch=self._epoch,revision=str(self._revision),effective_level=self._level(),
            application_control="UNSUPPORTED" if self._buffer is None else "DRAINING" if draining else "SUPPORTED",
            workers=[WorkerLevel(role=role,configured=role in self._workers) for role in WORKERS],
            audit=list(self._audit),audit_truncated=self._sequence>len(self._audit))

    def apply(self,change,*,draining=False):
        if type(change) is not LevelChange:
            raise ValueError("invalid level change")
        before=self._level()
        if change.expected_epoch!=self._epoch or change.expected_revision!=str(self._revision):
            outcome="STALE"
        elif draining:
            outcome="BLOCKED"
        elif self._buffer is None:
            outcome="UNSUPPORTED"
        elif before==change.level:
            outcome="NO_CHANGE"
        else:
            self._buffer.set_minimum_level(Severity[change.level])
            self._revision+=1
            outcome="APPLIED"
        self._sequence+=1
        self._audit.append(LevelAudit(sequence=str(self._sequence),recorded_at=datetime.now(timezone.utc),
            previous_level=before,requested_level=change.level,effective_level=self._level(),
            revision=str(self._revision),outcome=outcome))
        return LevelResult(outcome=outcome,snapshot=self.snapshot(draining=draining))
