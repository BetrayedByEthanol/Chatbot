#!/usr/bin/env python3
"""Offline ADM evaluation. Reuses existing scenario and terminal harnesses."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
from uuid import uuid4

from psycopg.conninfo import make_conninfo

from persona_agent.admin_evaluation import (
    CaseResult, EvaluationRequest, EvaluationResult, ROOT, SUITES,
    evidence_root, isolated_environment, write_private,
)
from persona_agent.local_runtime import _lock
from persona_agent.local_transport import runtime_directory
from compare_persona_models import (
    build_command, compare, private_json, read_summary, variant,
)
from persona_agent.natural_dialogue_review import packet_from_bundle, rating_template
from persona_agent.scenario_validation import validate_scenario

OLLAMA = "http://127.0.0.1:11434"


def projected(case_id, model, mode, evidence, raw):
    """Fixed metadata only; no prompts, transcripts, error text or private paths."""
    raw = raw if evidence == "VERIFIED" else {}
    return CaseResult(
        case_id=case_id, model=model, mode=mode, evidence=evidence,
        contract_passed=raw.get("contract_passed"),
        behavioral_checks_passed=raw.get("behavioral_checks_passed"),
        delivered=raw.get("delivered_message_count"), timed=raw.get("timed_message_count"),
        median_ms=raw.get("median_response_ms"), p95_ms=raw.get("p95_response_ms"),
        mean_words=raw.get("avg_reply_words"),
        review_status=raw.get("review_status", "NOT_RUN" if evidence == "NOT_RUN" else "NO_PACKET"),
    )


class DisposablePostgres:
    def __init__(self):
        self.project = "persona-adm-" + uuid4().hex
        self.env = isolated_environment(os.environ)
        self.env["E2E_POSTGRES_PASSWORD"] = secrets.token_urlsafe(32)
        # No .env.e2e, inherited DSN, remote Docker context or browser URL.
        self.command = ["docker", "--host", "unix:///var/run/docker.sock", "compose",
            "--env-file", "/dev/null", "-f", str(ROOT / "compose.terminal-review.yaml"),
            "-p", self.project]

    def run(self, args, *, capture=False):
        return subprocess.run(self.command + args, cwd=ROOT, env=self.env,
            stdin=subprocess.DEVNULL, capture_output=capture, text=True,
            timeout=180, check=True)

    def start(self):
        self.run(["up", "-d", "--wait"])
        address = self.run(["port", "postgres", "5432"], capture=True).stdout.strip()
        match = re.fullmatch(r"127\.0\.0\.1:([0-9]{1,5})", address)
        if not match or not 1 <= int(match.group(1)) <= 65535:
            raise RuntimeError("unverified isolated PostgreSQL port")
        return make_conninfo("", user="postgres", dbname="postgres", host="127.0.0.1",
            port=match.group(1), password=self.env["E2E_POSTGRES_PASSWORD"])

    def close(self):
        self.run(["down", "-v", "--remove-orphans"])

    def recovery(self):
        print("Evidence or teardown unconfirmed; inspect retained Compose project:",
              self.project, file=sys.stderr, flush=True)
        print("Use E2E_POSTGRES_PASSWORD=recovery-only docker --host unix:///var/run/docker.sock compose "
              "--env-file /dev/null -f compose.terminal-review.yaml -p "
              + self.project + " ps; remove only after evidence recovery.", file=sys.stderr)


def single(request, job, fd, env):
    alias = "case_01"
    if (job / "cancel").exists():
        return EvaluationResult(state="CANCELLED", cases=[
            projected(alias, request.models[0], request.mode, "NOT_RUN", {})]), True
    source = validate_scenario(json.loads((ROOT / SUITES[request.suite]).read_text()))
    scenario = job / "case_01.scenario.json"
    private_json(scenario, variant(source, request.mode))
    bundle = job / "case_01.zip"
    command = build_command(request.mode, request.models[0], scenario, bundle,
                            OLLAMA, True, request.thinking)
    code = subprocess.run(command + ["--cancel-file", str(job / "cancel")],
        cwd=ROOT, env=env, pass_fds=(fd,), check=False).returncode
    raw = read_summary(bundle)
    verified = code in (0, 1)
    raw["review_status"] = "NO_PACKET"
    if (code == 0 and raw["contract_passed"] and raw["behavioral_checks_passed"] is not False
            and not raw["error_count"]):
        packet = packet_from_bundle(bundle)
        private_json(job / "case_01.review.json", packet)
        for slot in ("a", "b"):
            private_json(job / f"case_01.reviewer_{slot}.json",
                         rating_template(packet, f"reviewer_{slot}"))
        raw["review_status"] = "AWAITING_INDEPENDENT_HUMAN_REVIEW"
    row = projected(alias, request.models[0], request.mode, "VERIFIED", raw)
    state = ("UNKNOWN" if not verified else "CANCELLED" if raw["cancelled"]
             else "COMPLETED" if code == 0 and raw["contract_passed"]
             and raw["behavioral_checks_passed"] is not False and not raw["error_count"]
             else "FAILED")
    return EvaluationResult(state=state, cases=[row],
        reason="NONE" if verified else "INFRASTRUCTURE_OR_EVIDENCE_UNCONFIRMED"), verified


def comparison(request, job, fd, env):
    destination = job / "comparison"
    # Existing direct E2E mode provisions a separate database per model/mode
    # pair. Its DSN is ONLY the invocation-owned temporary local server.
    code = compare(["--models", ",".join(request.models), "--scenario",
        str(ROOT / SUITES[request.suite]), "--mode", request.mode,
        "--thinking", request.thinking, "--output-dir", str(destination),
        "--ollama-url", OLLAMA, "--direct"],
        cancel_file=job / "cancel", owner_lock_fd=fd, child_env=env)
    summary = json.loads((destination / "summary.json").read_text())
    mapping = json.loads((destination / "PRIVATE_model_map.json").read_text())["mapping"]
    actual = {row["case_id"]: row for row in summary["results"]}
    rows = []
    for alias in summary["case_order"]:
        identity = mapping[alias]
        raw = actual.get(alias, {})
        rows.append(projected(alias, identity["model"], identity["mode"],
            raw.get("evidence_status", "NOT_RUN"), raw))
    # A missing/invalid bundle or unconfirmed database cleanup forbids
    # volume deletion even when another case completed successfully.
    verified = all(row.get("evidence_status") == "VERIFIED" and row["exit_code"] in (0, 1)
                   for row in actual.values())
    cancelled = summary.get("cancelled", False) or any(row.get("cancelled") for row in actual.values())
    if summary["not_run_case_ids"] and not cancelled:
        verified = False
    state = ("UNKNOWN" if not verified else "CANCELLED" if cancelled
             else "COMPLETED" if code == 0 else "FAILED")
    return EvaluationResult(state=state, cases=rows,
        reason="NONE" if verified else "INFRASTRUCTURE_OR_EVIDENCE_UNCONFIRMED"), verified


def execute(job, fd):
    postgres = DisposablePostgres()
    result = EvaluationResult(state="UNKNOWN", reason="INFRASTRUCTURE_OR_EVIDENCE_UNCONFIRMED")
    try:
        request = EvaluationRequest.model_validate_json((job / "request.json").read_bytes())
        if not request.confirmed:
            raise ValueError("unconfirmed evaluation")
        env = isolated_environment(os.environ)
        env["PERSONA_E2E_ADMIN_DSN"] = postgres.start()
        result, safe = (single if len(request.models) == 1 else comparison)(request, job, fd, env)
        if safe:
            postgres.close()
        else:
            postgres.recovery()
    except Exception as exc:
        # Private runner log only. The API publishes a fixed unknown outcome.
        print("Evaluation infrastructure failure:", type(exc).__name__, file=sys.stderr)
        postgres.recovery()
        result = EvaluationResult(state="UNKNOWN", cases=result.cases,
                                  reason="INFRASTRUCTURE_OR_EVIDENCE_UNCONFIRMED")
    write_private(job / "dashboard-result.json", result.model_dump_json())
    return {"COMPLETED": 0, "FAILED": 1, "CANCELLED": 130, "UNKNOWN": 2}[result.state]


def terminal(mode, model, directory):
    from persona_agent.admin_evaluation import MODEL_PATTERN
    if not MODEL_PATTERN.fullmatch(model) or ".." in model:
        raise ValueError("invalid model identifier")
    fd = _lock(runtime_directory(directory, create=True))
    postgres = DisposablePostgres()
    try:
        job = evidence_root(ROOT) / str(uuid4())
        job.mkdir(mode=0o700)
        env = isolated_environment(os.environ)
        env["PERSONA_E2E_ADMIN_DSN"] = postgres.start()
        report = job / ("review.jsonl" if mode == "human" else "goal.json")
        marker = job / "publication.status"
        code = subprocess.run([sys.executable, str(ROOT / "scripts" / "terminal_review_harness.py"),
            mode, "--model", model, "--ollama-url", OLLAMA, "--output", str(report),
            "--publication-status-file", str(marker)], cwd=ROOT, env=env,
            pass_fds=(fd,), check=False).returncode
        if code == 0 and marker.read_text().strip() == "PUBLISHED":
            postgres.close()
        else:
            postgres.recovery()
        print("Private evidence:", job, flush=True)
        return code
    except BaseException:
        postgres.recovery()
        raise
    finally:
        os.close(fd)


def main():
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("--job", type=Path)
    parser.add_argument("--owner-lock-fd", type=int)
    parser.add_argument("--terminal-mode", choices=("human", "goal-creation"))
    parser.add_argument("--model")
    parser.add_argument("--runtime-dir")
    args = parser.parse_args()
    os.umask(0o077)
    if args.job is not None:
        if args.owner_lock_fd is None or args.terminal_mode or args.model or args.runtime_dir:
            parser.error("invalid trusted runner invocation")
        os.fstat(args.owner_lock_fd)
        return execute(args.job, args.owner_lock_fd)
    if not args.terminal_mode or not args.model or args.owner_lock_fd is not None:
        parser.error("choose a terminal mode and model")
    return terminal(args.terminal_mode, args.model, args.runtime_dir)


if __name__ == "__main__":
    raise SystemExit(main())
