"""Opt-in local offline evaluation adapter, not a persona scheduler.

One child owns the existing runtime ownership lock. Only synthetic, fixed
workloads run against a freshly provisioned local test database.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
from threading import Lock
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictStr, model_validator

from .local_runtime import _lock
from .local_transport import LocalUnavailable, runtime_directory

MODEL_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:/-]{0,127}\Z")
SUITES = {
    "dialogue": "scenarios/persona_model_comparison_v1.json",
    "preference": "scenarios/preference_recall_v1.json",
}
ROOT = Path(__file__).resolve().parents[2]


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)


class EvaluationRequest(Contract):
    request_id: UUID
    suite: Literal["dialogue", "preference"]
    models: list[StrictStr] = Field(min_length=1, max_length=5)
    mode: Literal["model-only", "full", "both"]
    thinking: Literal["default", "on", "off"] = "default"
    confirmed: StrictBool

    @model_validator(mode="after")
    def validate_models(self):
        if (len(set(self.models)) != len(self.models)
                or any(not MODEL_PATTERN.fullmatch(m) or ".." in m for m in self.models)
                or (len(self.models) == 1 and self.mode == "both")):
            raise ValueError("invalid bounded model inventory")
        return self


class CancelRequest(Contract):
    run_id: UUID
    confirmed: StrictBool


class CaseResult(Contract):
    case_id: str = Field(pattern=r"^case_[0-9]{2}$")
    model: str = Field(min_length=1, max_length=128)
    mode: Literal["model-only", "full"]
    evidence: Literal["VERIFIED", "MISSING", "INVALID", "NOT_RUN"]
    contract_passed: StrictBool | None = None
    behavioral_checks_passed: StrictBool | None = None
    delivered: int | None = Field(default=None, ge=0)
    timed: int | None = Field(default=None, ge=0)
    median_ms: float | None = Field(default=None, ge=0)
    p95_ms: float | None = Field(default=None, ge=0)
    mean_words: float | None = Field(default=None, ge=0)
    review_status: Literal["NO_PACKET", "AWAITING_INDEPENDENT_HUMAN_REVIEW",
                           "REVIEW_INCOMPLETE_OR_INVALID", "INDEPENDENT_REVIEW_COMPLETE",
                           "REQUIRES_ADJUDICATION", "REVIEW_PACKET_MISSING",
                           "REVIEW_PACKET_INVALID", "NOT_RUN"] = "NO_PACKET"


class EvaluationResult(Contract):
    state: Literal["COMPLETED", "FAILED", "CANCELLED", "UNKNOWN"]
    cases: list[CaseResult] = Field(default_factory=list, max_length=10)
    reason: Literal["NONE", "INFRASTRUCTURE_OR_EVIDENCE_UNCONFIRMED"] = "NONE"


class EvaluationView(Contract):
    enabled: bool
    run_id: UUID | None = None
    state: Literal["IDLE", "RUNNING", "CANCEL_REQUESTED", "COMPLETED",
                   "FAILED", "CANCELLED", "UNKNOWN"] = "IDLE"
    request: EvaluationRequest | None = None
    cases: list[CaseResult] = Field(default_factory=list, max_length=10)
    reason: Literal["NONE", "INFRASTRUCTURE_OR_EVIDENCE_UNCONFIRMED"] = "NONE"


def isolated_environment(source):
    """Do not propagate application/inspection/registry DBs or model secrets."""
    fixed = {"PATH", "HOME", "USER", "LOGNAME", "LANG", "TERM",
             "VIRTUAL_ENV", "XDG_RUNTIME_DIR", "SYSTEMROOT"}
    return {k: v for k, v in source.items() if k in fixed or k.startswith("LC_")}


def private_directory(path: Path, *, private=True):
    path.mkdir(mode=0o700, exist_ok=True)
    s = path.lstat()
    if (not stat.S_ISDIR(s.st_mode) or s.st_uid != os.getuid()
            or s.st_mode & (0o077 if private else 0o022)):
        raise LocalUnavailable("unsafe evaluation artifact directory")
    return path


def evidence_root(root: Path):
    # Source checkout is a trusted local configuration, not browser input.
    return private_directory(private_directory(root / "artifacts", private=False)
                             / "adm-evaluation")


def write_private(path: Path, content: str):
    with path.open("x", encoding="utf-8") as stream:
        os.chmod(path, 0o600)
        stream.write(content)
        stream.flush()
        os.fsync(stream.fileno())


class EvaluationController:
    """An explicitly enabled local process facade; no durable persona commands.

    The child and its inference descendants inherit the supervisor lock.
    Dashboard exit does not terminate a test or restart the persona runtime.
    """
    def __init__(self, directory, *, root=ROOT, env=None):
        self.directory = runtime_directory(directory, create=True)
        self.root = Path(root).resolve()
        self.env = isolated_environment(os.environ if env is None else env)
        self._mutex = Lock()
        self._process = None
        self._request = None
        self._job = None

    def _view(self):
        if self._process is None:
            return EvaluationView(enabled=True)
        common = dict(enabled=True, run_id=self._request.request_id,
                      request=self._request)
        code = self._process.poll()
        if code is None:
            return EvaluationView(**common, state="CANCEL_REQUESTED"
                if (self._job / "cancel").exists() else "RUNNING")
        try:
            path = self._job / "dashboard-result.json"
            if path.stat().st_size > 65536:
                raise ValueError("oversized evaluation result")
            result = EvaluationResult.model_validate_json(path.read_bytes())
            expected_code = {"COMPLETED": 0, "FAILED": 1, "CANCELLED": 130, "UNKNOWN": 2}
            if code != expected_code[result.state]:
                raise ValueError("process and result disagree")
            return EvaluationView(**common, **result.model_dump())
        except (OSError, ValueError):
            return EvaluationView(**common, state="UNKNOWN",
                reason="INFRASTRUCTURE_OR_EVIDENCE_UNCONFIRMED")

    def status(self):
        with self._mutex:
            return self._view()

    def start(self, request: EvaluationRequest):
        if not request.confirmed:
            raise PermissionError("confirmation required")
        with self._mutex:
            if self._request is not None and self._request.request_id == request.request_id:
                if self._request != request:
                    raise ValueError("request identifier reused")
                return self._view()
            if self._process is not None and self._process.poll() is None:
                raise BlockingIOError("another evaluation is active")
            fd = _lock(self.directory)
            try:
                root = evidence_root(self.root)
                job = root / str(request.request_id)
                job.mkdir(mode=0o700)  # Existing run IDs are never overwritten.
                write_private(job / "request.json", request.model_dump_json())
                log = job / "runner.log"
                with log.open("xb") as stream:
                    os.chmod(log, 0o600)
                    child = subprocess.Popen(
                        [sys.executable, str(self.root / "scripts" / "adm_behavioral_run.py"),
                         "--job", str(job), "--owner-lock-fd", str(fd)],
                        cwd=self.root, env=self.env, stdin=subprocess.DEVNULL,
                        stdout=stream, stderr=subprocess.STDOUT, close_fds=True,
                        pass_fds=(fd,), start_new_session=True,
                    )
                self._process, self._request, self._job = child, request, job
                return self._view()
            finally:
                # The child retains this same open file description.
                os.close(fd)

    def cancel(self, request: CancelRequest):
        if not request.confirmed:
            raise PermissionError("confirmation required")
        with self._mutex:
            if self._request is None or self._request.request_id != request.run_id:
                raise ValueError("unknown run")
            if self._process.poll() is None:
                try:
                    write_private(self._job / "cancel", "CANCEL_REQUESTED\n")
                except FileExistsError:
                    pass
            return self._view()
