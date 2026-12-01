#!/usr/bin/env python3
"""Matched synthetic Cognitive grounding/selectivity probe through the structured path.

No database, model repair calls, automatic semantic scores or owner admission.
Only explicitly synthetic inputs; keep reports, seeds and maps private.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import subprocess
from time import perf_counter
from urllib.request import urlopen
from uuid import NAMESPACE_URL, uuid4, uuid5

from create_cognitive_review_samples import project_case, project_draft
from review_cognitive_candidates import digest, index, prepare, require, validate_inventory, write

DEFAULT_CASES = ("R14-01", "R14-21", "R14-22", "R14-28",
                 "R14-30", "R14-33", "R14-37", "R14-40")
MODELS = ("qwen2.5:7b", "qwen3.5:9b")
DEFAULT_VARIANTS = ("G", "H", "I")
VARIANTS = (*DEFAULT_VARIANTS, "J", "K")
SCHEDULE_VERSION = "crossed-rotation.v2"


def sha_json(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                     separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def select_source(source, case_ids):
    require(source["version"] == "p2-r14d.source-cases.v1" and source["synthetic"] is True,
            "only explicitly synthetic source cases are supported")
    cases = index(source["cases"], "id")
    require(bool(case_ids) and len(set(case_ids)) == len(case_ids)
            and set(case_ids) <= cases.keys(), "unknown or duplicate diagnostic case")
    selected = [cases[cid] for cid in case_ids]
    for case in selected:
        ctx = project_case(case)
        turns, episodes = ctx["turns"], ctx["episodes"]
        require(1 <= len(turns) <= 16 and len(episodes) <= 6, "source range exceeds probe limits")
        require([t["ref"] for t in turns] == [f"T{i+1}" for i in range(len(turns))]
                and [e["ref"] for e in episodes] == [f"E{i+1}" for i in range(len(episodes))],
                "source aliases must be sequential")
        require(all(len(t["user"] or "") <= 12000 for t in turns),
                "user text exceeds ingress limit")
        for e in episodes:
            datetime.fromisoformat(e["date"])
    return {**source, "split": "r14c1-targeted-diagnostic",
            "annotation_status": "UNLABELED_DIAGNOSTIC", "cases": selected}


def work_for(case):
    from persona_agent.cognitive_contracts import CognitiveWork
    from persona_agent.meta_episodic_contracts import PatternEpisode

    def uid(key):
        return uuid5(NAMESPACE_URL, f"persona/r14c1/{case['id']}/{key}")

    ctx = project_case(case)
    turns = tuple({"turn_id": uid(t["ref"]), "sequence": n,
                   "source_eligible": t["source_eligible"],
                   "input_text": t["user"] or "", "response_text": t["assistant"],
                   "delivery_status": "DELIVERED" if t["source_eligible"] else None}
                  for n, t in enumerate(ctx["turns"], 1))
    episodes = tuple(PatternEpisode(
        uid(e["ref"]), uid("conversation-" + e["ref"]), uid("source-" + e["ref"]),
        datetime.fromisoformat(e["date"]).replace(tzinfo=timezone.utc),
        e["topic"], "User reported: " + e["quote"], e["quote"], sha_json(e))
        for e in ctx["episodes"])
    return CognitiveWork(operation_id=uid("operation"), user_id=uid("user"),
                         instance_id=uid("instance"), conversation_id=uid("conversation"),
                         expected_generation=1, start_sequence=1, end_sequence=len(turns),
                         source_digest=sha_json(ctx), turns=turns, pattern_candidates=episodes)


def matched_requests(case, variants=DEFAULT_VARIANTS):
    from persona_agent.cognitive_engine import _messages
    from persona_agent.cognitive_inference import structured_request

    work = work_for(case)
    messages = _messages(work, span_wire=True)
    # Construct both exact controls even if only one is selected. Verify the
    # matched evidence independently of the I projection and schema.
    requested = set(variants) | {"G", "H"}
    if "K" in requested:
        requested.add("J")
    if "J" in requested:
        requested.add("I")
    requests = {v: structured_request(work, messages, guidance_variant=v)
                for v in VARIANTS if v in requested}
    g, h = requests["G"], requests["H"]
    require(g.schema == h.schema and g.messages[1:] == h.messages[1:]
            and g.spans == h.spans and g.turns == h.turns and g.episodes == h.episodes
            and g.eligible_turns == h.eligible_turns and g.messages[0] != h.messages[0],
            "G/H must differ only in system guidance")
    if "I" in requests:
        scoped = requests["I"]
        require(scoped.spans == h.spans and scoped.turns == h.turns
                and scoped.episodes == h.episodes and scoped.eligible_turns == h.eligible_turns,
                "I must use the identical eligible evidence catalog")
        expected_turns = json.loads(h.messages[-1].content)
        expected_spans = []
        for turn in expected_turns:
            expected_spans.extend({**span, "turn_id": turn["turn_id"]}
                                  for span in turn.pop("evidence_spans", []))
            if turn["turn_id"] not in h.eligible_turns:
                turn["user"] = ""
                turn["assistant"] = None
        actual = json.loads(scoped.messages[-1].content)
        require(actual == {"conversation_context_only": expected_turns,
                           "current_claim_evidence": {"speaker": "USER",
                               "allowed_output": "proposals", "spans": expected_spans}},
                "I changed eligible conversation evidence")
        require(len(scoped.messages) == len(h.messages), "I changed message count")
        if work.pattern_candidates:
            expected_history = {"evidence_scope": "patterns_only",
                                **json.loads(h.messages[-2].content)}
            require(json.loads(scoped.messages[-2].content) == expected_history,
                    "I changed historical evidence")
        require(scoped.schema != h.schema and scoped.messages[0] != h.messages[0],
                "I must exercise the scoped wire and guidance")
    if "J" in requests:
        from persona_agent.cognitive_wire import I_GUIDANCE, J_GUIDANCE

        control, candidate = requests["I"], requests["J"]
        require(candidate.messages[0].content == control.messages[0].content.replace(
                    I_GUIDANCE, J_GUIDANCE)
                and candidate.messages[0] != control.messages[0],
                "I/J must differ only in selection guidance")
        require(json.dumps(candidate.schema) == json.dumps(control.schema)
                and candidate.messages[1:] == control.messages[1:]
                and candidate.spans == control.spans and candidate.turns == control.turns
                and candidate.episodes == control.episodes
                and candidate.eligible_turns == control.eligible_turns,
                "J changed scoped wire or evidence")
    if "K" in requests:
        from copy import deepcopy
        from persona_agent.cognitive_pattern_wire import (
            K_HISTORY_GUIDANCE, OLD_HISTORY_GUIDANCE, OLD_PATTERN_FIELDS, NEW_PATTERN_FIELDS,
        )

        control, candidate = requests["J"], requests["K"]
        require(candidate.messages[1:] == control.messages[1:]
                and candidate.spans == control.spans and candidate.turns == control.turns
                and candidate.episodes == control.episodes
                and candidate.eligible_turns == control.eligible_turns,
                "K changed supplied evidence")
        if len(control.episodes) < 2:
            require(candidate.messages == control.messages
                    and json.dumps(candidate.schema) == json.dumps(control.schema),
                    "K must be identical to J when historical patterns are unavailable")
        else:
            expected_system = control.messages[0].content.replace(
                OLD_PATTERN_FIELDS, NEW_PATTERN_FIELDS).replace(
                OLD_HISTORY_GUIDANCE, K_HISTORY_GUIDANCE).replace(
                "For patterns, supporting_episode_ids and counter_episode_ids copy E-number identifiers ",
                "For patterns, episode_roles keys are exactly the E-number identifiers ",
            )
            require(candidate.messages[0].content == expected_system
                    and candidate.messages[0] != control.messages[0],
                    "K changed more than historical guidance")
            before, after = deepcopy(control.schema), deepcopy(candidate.schema)
            old_pattern = before["$defs"].pop("PatternProposal")
            new_pattern = after["$defs"].pop("PatternProposal")
            require(json.dumps(before) == json.dumps(after)
                    and new_pattern != old_pattern,
                    "K changed nonhistorical schema")
            require(list(new_pattern["properties"]["episode_roles"]["properties"]) == list(candidate.episodes),
                    "K role schema must cover every supplied episode")
    return work, {v: requests[v] for v in variants}


def ordered_block(models, variants, block):
    """Cross model position and arm order using independent rotation periods.

    Over len(models)*len(variants) blocks, each arm is first once at
    every model position for each model. Alternate direction each full
    cycle to balance preceding arms. Short runs retain residual imbalance.
    """
    def rotate(items, offset):
        items = tuple(items)
        offset %= len(items)
        return items[offset:] + items[:offset]

    model_order = rotate(models, block)
    arm_block = block // len(models)
    base_arms = tuple(variants)
    if (arm_block // len(variants)) % 2:
        base_arms = base_arms[::-1]
    return tuple((model, rotate(base_arms, arm_block + models.index(model)))
                 for model in model_order)


def canonical_export(draft, request, context):
    turns = {value: key for key, value in request.turns.items()}
    episodes = {value: key for key, value in request.episodes.items()}
    proposals, patterns = [], []
    for p in draft.proposals:
        value = p.model_dump(mode="json")
        value["source_ref"] = turns[value.pop("source_turn_id")]
        proposals.append(value)
    for p in draft.patterns:
        value = p.model_dump(mode="json")
        value["supporting_refs"] = [episodes[x] for x in value.pop("supporting_episode_ids")]
        value["counter_refs"] = [episodes[x] for x in value.pop("counter_episode_ids")]
        patterns.append(value)
    result = {"proposals": proposals, "patterns": patterns}
    project_draft(result, context)
    return result


def run_attempt(case, work, request, model, variant, repeat, url, timeout, *, gateway_factory=None):
    from persona_agent.cognitive_contracts import InvalidCognitiveProposal
    from persona_agent.conversation_contracts import ModelUnavailable
    from persona_agent.cognitive_engine import _parse, _checked
    from persona_agent.cognitive_inference import COGNITIVE_MAX_TOKENS, resolve_draft
    from persona_agent.model_gateway import OllamaChatGateway

    row = {"attempt_id": uuid4().hex, "case_id": case["id"], "model": model,
           "variant": variant, "repeat": repeat}
    diagnostic = {**row, "calls": 0, "schema_sha256": sha_json(request.schema),
                  "ordered_schema_sha256": hashlib.sha256(json.dumps(request.schema).encode()).hexdigest(),
                  "source_context_sha256": sha_json(project_case(case)),
                  "system_sha256": hashlib.sha256(request.messages[0].content.encode()).hexdigest(),
                  "evidence_sha256": sha_json([m.content for m in request.messages[1:]])}

    def observe(payload):
        diagnostic["calls"] += 1
        require(payload["format"] == request.schema
                and payload["options"]["num_predict"] == COGNITIVE_MAX_TOKENS
                and payload["model"] == model
                and payload["messages"] == [{"role": m.role, "content": m.content} for m in request.messages],
                "unexpected outbound request")
        diagnostic["request_sha256"] = sha_json(payload)
        # Reconstruct the Ollama gateway's JSON serialization from the
        # detached request observer, retaining property order for I.
        diagnostic["ordered_request_sha256"] = hashlib.sha256(json.dumps(payload).encode()).hexdigest()
        diagnostic["request"] = payload

    def response(text, structured):
        require(structured is True, "probe must use structured inference")
        diagnostic["response"] = text
        diagnostic["response_sha256"] = hashlib.sha256(text.encode()).hexdigest()

    gateway = (gateway_factory or OllamaChatGateway)(
        model=model, base_url=url, timeout_seconds=timeout,
        request_observer=observe, response_observer=response)
    start = perf_counter()
    try:
        reply = gateway.generate_structured(request.messages, schema=request.schema,
                                            max_tokens=COGNITIVE_MAX_TOKENS)
        draft = _parse(resolve_draft(reply.text, request, work))
        _checked(work, draft)
        row.update(status="VALID", **canonical_export(draft, request, project_case(case)))
    except (InvalidCognitiveProposal, ModelUnavailable) as exc:
        code = getattr(exc, "code", None)
        row.update(status="REJECTED", failure_code=getattr(code, "value", None) or type(exc).__name__)
    diagnostic["elapsed_ms"] = round((perf_counter() - start) * 1000, 3)
    require(diagnostic["calls"] == 1, "expected exactly one outbound inference")
    diagnostic["outcome"] = row["status"]
    if row["status"] == "REJECTED":
        diagnostic["failure_code"] = row["failure_code"]
    return row, diagnostic


def model_metadata(url, models):
    def get(path):
        with urlopen(url.rstrip("/") + path, timeout=10) as response:
            return json.load(response)
    tags = get("/api/tags")["models"]
    digests = {}
    for model in models:
        entry = next((e for e in tags if model in (e.get("name"), e.get("model"))), None)
        require(entry is not None and bool(entry.get("digest")), f"exact installed model missing: {model}")
        digests[model] = entry["digest"]
    return {"version": get("/api/version")["version"], "digests": digests}


def checkout():
    root = Path(__file__).resolve().parents[1]
    def git(*args):
        return subprocess.check_output(["git", "-C", str(root), *args], text=True).strip()
    require(not git("status", "--porcelain", "--untracked-files=no"), "tracked checkout is dirty")
    return git("rev-parse", "HEAD")


def export(output, original_bytes, source, rows, report, models, repeats, seed, batch_size, *,
           variants=("G", "H")):
    output.mkdir(mode=0o700, parents=True, exist_ok=False)
    original = output / "original-source.json"
    with original.open("xb") as f:
        f.write(original_bytes)
    source_path = output / "normalized-source.json"
    attempts_path = output / "normalized-attempts.json"
    report_path = output / "probe-report.json"
    manifest_path = output / "inventory.json"
    write(source_path, source)
    source_sha = digest(source_path)
    attempts = {"version": "p2-r14d.normalized-attempts.v1",
                "source_sha256": source_sha, "attempts": rows}
    write(attempts_path, attempts)
    attempts_sha = digest(attempts_path)
    report.update(original_source_sha256=digest(original), source_sha256=source_sha,
                  attempts_sha256=attempts_sha)
    write(report_path, report)
    originals = {p.name: digest(p) for p in (original, report_path)}
    counts = dict(attempts=len(rows), valid=sum(r["status"] == "VALID" for r in rows),
                  rejected=sum(r["status"] == "REJECTED" for r in rows),
                  ordinary_proposals=sum(len(r.get("proposals", [])) for r in rows),
                  historical_patterns=sum(len(r.get("patterns", [])) for r in rows))
    manifest = {"version": "p2-r14d.attempt-inventory.v1",
                "experiment_id": report["experiment_id"],
                "source_sha256": source_sha, "attempts_sha256": attempts_sha,
                "original_artifacts": originals, "case_ids": [c["id"] for c in source["cases"]],
                "models": list(models), "variants": list(variants),
                "repeats": list(range(1, repeats+1)), "counts": counts}
    validate_inventory(source, source_sha, attempts, attempts_sha, manifest, originals)
    write(manifest_path, manifest)
    packets, private = prepare(source, source_sha, attempts, attempts_sha, manifest,
                               digest(manifest_path), originals, seed=seed, batch_size=batch_size)
    directory = output / "batches"
    directory.mkdir(mode=0o700)
    private["batches"] = []
    for n, packet in enumerate(packets, 1):
        path = directory / f"review-{n:03}.json"
        write(path, packet)
        private["batches"].append({"filename": path.name, "sha256": digest(path),
                                   "review_ids": [r["review_id"] for r in packet["items"]]})
    write(directory / "PRIVATE_map.json", private)
    return counts


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--models", nargs="+", default=MODELS)
    parser.add_argument("--cases", nargs="+", default=DEFAULT_CASES)
    parser.add_argument("--variants", nargs="+", choices=VARIANTS, default=DEFAULT_VARIANTS)
    parser.add_argument("--repeats", type=int, choices=range(1, 6), default=2)
    parser.add_argument("--seed", type=int, required=True, help="private review blinding seed")
    parser.add_argument("--batch-size", type=int, default=12)
    parser.add_argument("--ollama-url", default="http://127.0.0.1:11434")
    parser.add_argument("--timeout", type=float, default=25.0)
    args = parser.parse_args(argv)
    require(not args.output_dir.exists(), "choose a new output directory")
    require(0 < args.timeout <= 300 and args.batch_size > 0, "invalid timeout or batch size")
    require(len(set(args.models)) == len(args.models), "duplicate model tag")
    require(len(args.variants) >= 2 and len(set(args.variants)) == len(args.variants),
            "select at least two distinct variants")
    original_bytes = args.source.read_bytes()
    source = select_source(json.loads(original_bytes), args.cases)
    revision = checkout()
    models = model_metadata(args.ollama_url, args.models)
    rows, diagnostics = [], []
    for n, case in enumerate(source["cases"]):
        work, requests = matched_requests(case, args.variants)
        for repeat in range(1, args.repeats + 1):
            block = n * args.repeats + repeat - 1
            for m, (model, arms) in enumerate(ordered_block(args.models, args.variants, block)):
                for position, variant in enumerate(arms):
                    row, details = run_attempt(case, work, requests[variant], model,
                                               variant, repeat, args.ollama_url, args.timeout)
                    details.update(block=block, model_position=m, arm_position=position,
                                   call_index=len(diagnostics))
                    rows.append(row)
                    diagnostics.append(details)
                    print(case["id"], model, variant, repeat, row["status"], flush=True)
    require(checkout() == revision and model_metadata(args.ollama_url, args.models) == models,
            "checkout or model metadata changed during experiment")
    report = {"version": "p2-r14c1.grounding-probe.v2", "experiment_id": uuid4().hex,
              "schedule_version": SCHEDULE_VERSION, "variants": list(args.variants),
              "repeats": args.repeats,
              "revision": revision, "ollama": models, "timeout": args.timeout,
              "status": "DIAGNOSTIC_ONLY", "semantic_accepted": None,
              "attempts": diagnostics, "runner_sha256": digest(Path(__file__))}
    counts = export(args.output_dir, original_bytes, source, rows, report,
                    args.models, args.repeats, args.seed, args.batch_size,
                    variants=args.variants)
    print(json.dumps(counts, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
