#!/usr/bin/env python3
"""Import the pinned R1.4a.3 historical synthetic experiment without inference."""
from __future__ import annotations

import argparse
import ast
import hashlib
import json
from pathlib import Path

REPORT_SHA = "1d51e9a2aef82739e07ed80d19dea3f86d91a84e377979df894ad3b5bd66d0ba"
SCRIPT_SHA = "8c9347002106f5b49532db8bd1f26293b1a491474e1afe89871c1e29fa3860d1"
SCENARIO_SHA = "6e645f1ed003dbd4635b098559b781b9f132710e9d5afa0b99673efa3c434611"
RUN = "c7e51560706f4dcfa70ff6b57bb9a39d"
COUNTS = dict(attempts=324, valid=292, rejected=32, ordinary_proposals=450, historical_patterns=22)


def require(ok, message):
    if not ok:
        raise ValueError(message)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")


def index(rows, field):
    out = {}
    for row in rows:
        key = row[field]
        require(isinstance(key, str) and key and key not in out, "duplicate or missing ID")
        out[key] = row
    return out


def extract_cases(script):
    """Read literal case calls from the pinned script; never execute uploaded code."""
    require(sha(script) == SCRIPT_SHA, "benchmark script hash mismatch")
    assignments = [n.value for n in ast.parse(script).body if isinstance(n, ast.Assign)
                   and any(isinstance(t, ast.Name) and t.id == "CASES" for t in n.targets)]
    require(len(assignments) == 1 and isinstance(assignments[0], ast.List), "unexpected CASES definition")
    cases = []
    for node in assignments[0].elts:
        require(isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "case", "nonliteral case")
        cid, category, name, pairs, reflect, guidance = [ast.literal_eval(a) for a in node.args]
        kw = {k.arg: ast.literal_eval(k.value) for k in node.keywords}
        require(set(kw) <= {"history", "pattern", "omitted", "important"}, "unknown case argument")
        omitted, important = kw.get("omitted", ()), kw.get("important", ())
        cases.append(dict(id=f"R14-{cid:02d}", category=category, name=name,
                          turns=[dict(user="" if i in omitted else u, assistant=None if i in omitted else a,
                                      omitted=i in omitted, important=i in important) for i, (u, a) in enumerate(pairs, 1)],
                          history=[dict(topic=t, quote=q) for t, q in kw.get("history", ())],
                          reflection_expected=reflect, pattern_expected=kw.get("pattern", False), author_guidance=guidance))
    require(len(cases) == 40 and sha(encoded(cases)) == SCENARIO_SHA, "scenario digest mismatch")
    return index(cases, "id")


def legacy_context(case):
    return {"turns": [{"turn_id": f"T{i}", **t} for i, t in enumerate(case["turns"], 1)],
            "historical_episodes": [{"episode_id": f"E{i}", "report_date": f"2026-10-{i:02d}", **h}
                                    for i, h in enumerate(case["history"], 1)]}


def verify_request(row, context):
    request = row["synthetic_request"]
    require(sha(encoded(request)) == row["wire_sha256"], "request digest mismatch")
    require(sha(row["synthetic_response"].encode()) == row["final_content_sha256"], "response digest mismatch")
    messages = request["messages"]
    history = context["historical_episodes"]
    require(len(messages) == (3 if history else 2), "unexpected message count")
    require(messages[0]["role"] == "system" and all(m["role"] == "user" for m in messages[1:]), "unexpected message roles")
    turns = json.loads(messages[-1]["content"])
    expected = []
    for i, t in enumerate(context["turns"], 1):
        require(not t["important"], "attention marker unsupported by normalized v1")
        item = {"turn_id": t["turn_id"], "sequence": i, "user": t["user"], "assistant": t["assistant"]}
        if t["omitted"]:
            item["source_omitted"] = True
        expected.append(item)
    for t in turns:
        t.pop("evidence_spans", None)
    require(turns == expected, "current request evidence differs from scenario")
    if history:
        expected_history = [{"episode_id": h["episode_id"], "source_turn_id": f"H{i}",
                             "reported_at": h["report_date"] + "T00:00:00+00:00", "topic": h["topic"],
                             "description": "User reported: " + h["quote"], "user_quote": h["quote"]}
                            for i, h in enumerate(history, 1)]
        require(json.loads(messages[1]["content"]) == {"historical_episode_data": expected_history}, "historical request differs from scenario")
    require(sha(encoded([m["content"] for m in messages[1:-1]] + [json.dumps(turns, ensure_ascii=False)]))
            == row["base_evidence_sha256"], "base evidence digest mismatch")


def normalize(report, blind, cases):
    require(report["benchmark"] == "P2-R1.4" and report["schema_version"] == 3 and report["experiment"] == "R1.4a.3"
            and report["run_id"] == RUN and report["script_sha256"] == SCRIPT_SHA and report["scenario_sha256"] == SCENARIO_SHA,
            "wrong experiment identity")
    require(all(report[k] is True for k in ("run_complete", "model_digests_stable", "checkout_stable", "exact_base")), "incomplete or unstable run")
    require(blind["benchmark"] == "P2-R1.4-blind-review" and blind["schema_version"] == 3
            and blind["run_id"] == RUN and blind["scenario_sha256"] == SCENARIO_SHA, "wrong blind export")
    require(blind["reviewer"] == "" and blind["independently_reviewed"] is None, "expected original unrated export")
    selected = report["selected_case_ids"]
    require(len(selected) == len(set(selected)) == 18, "wrong selected cases")
    contexts = {cid: legacy_context(cases[cid]) for cid in selected}
    source = {"version": "p2-r14d.source-cases.v1", "synthetic": True, "split": "historical-diagnostic",
              "annotation_status": "AUTHOR_DRAFT_UNLABELED_FOR_REVIEW", "cases": []}
    for cid, c in contexts.items():
        source["cases"].append({"id": cid, "category": cases[cid]["category"],
            "turns": [{"ref": t["turn_id"], "user": None if t["omitted"] else t["user"],
                       "assistant": t["assistant"], "source_eligible": not t["omitted"]} for t in c["turns"]],
            "episodes": [{"ref": h["episode_id"], "date": h["report_date"], "topic": h["topic"], "quote": h["quote"]}
                         for h in c["historical_episodes"]]})
    reviews = index(blind["review_items"], "review_id")
    rows = index(report["attempts"], "review_id")
    require(set(reviews) == {key for key, r in rows.items() if r["contract_valid"] is True}, "blind coverage mismatch")
    attempts = []
    for key, row in rows.items():
        cid = row["scenario_id"]
        ctx = contexts[cid]
        verify_request(row, ctx)
        require(row["inference_calls"] == 1 and type(row["contract_valid"]) is bool
                and row["canonical_projection_valid"] is row["contract_valid"], "invalid attempt provenance")
        a = dict(attempt_id=key, case_id=cid, model=row["model"], variant=row["variant"], repeat=row["repeat"])
        if not row["contract_valid"]:
            require(row["outcome"] == "MODEL_REJECTED" and row["failure_code"] and key not in reviews, "invalid rejection")
            attempts.append(dict(a, status="REJECTED", failure_code=row["failure_code"]))
            continue
        review = reviews[key]
        require(row["outcome"] == "VALIDATED_DRAFT" and row["failure_code"] is None, "invalid valid attempt")
        require(review["context"] == ctx and sha(encoded({k: review[k] for k in ("review_id", "context", "items")}))
                == row["review_content_sha256"], "blind context/candidate digest mismatch")
        require(all(v is None for v in review["ratings"].values()) and review["notes"] == ""
                and all(x["useful"] is None and x["supported"] is None for x in review["item_ratings"]), "export already rated")
        proposals, patterns = [], []
        items = index(review["items"], "item_id")
        require(set(items) == set(index(review["item_ratings"], "item_id")), "rating coverage mismatch")
        for item in items.values():
            p = dict(item["proposal"])
            if item["type"] == "reflection":
                require(set(p) == {"kind", "subject", "temporal_scope", "content", "source_turn_id", "evidence_quote", "confidence", "trigger_text", "expiry_days"}, "unexpected reflection fields")
                require(item["item_id"] == f"P{len(proposals)+1}", "unexpected reflection order")
                p["source_ref"] = p.pop("source_turn_id")
                proposals.append(p)
            else:
                require(item["type"] == "pattern" and set(p) == {"topic", "hypothesis", "supporting_episode_ids", "counter_episode_ids"}, "unexpected pattern fields")
                require(item["item_id"] == f"H{len(patterns)+1}", "unexpected pattern order")
                p["supporting_refs"] = p.pop("supporting_episode_ids")
                p["counter_refs"] = p.pop("counter_episode_ids")
                patterns.append(p)
        require(len(proposals) == row["proposal_count"] and len(patterns) == row["pattern_count"], "per-attempt proposal count mismatch")
        attempts.append(dict(a, status="VALID", proposals=proposals, patterns=patterns))
    return source, attempts


def main(argv=None):
    from review_cognitive_candidates import validate_inventory, write, read
    from create_cognitive_review_samples import project_case, project_draft
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("report", "script", "blind", "output-dir"):
        parser.add_argument("--" + name, required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        report, report_sha = read(args.report)
        require(report_sha == REPORT_SHA, "historical report hash mismatch")
        script = args.script.read_bytes()
        cases = extract_cases(script)
        blind, blind_sha = read(args.blind)
        source, rows = normalize(report, blind, cases)
        originals = {args.report.name: report_sha, args.script.name: sha(script), args.blind.name: blind_sha}
        require(len(originals) == 3, "duplicate input filename")
        # Validate before creating outputs; use the exact serialization of write().
        file_bytes = lambda v: (json.dumps(v, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")
        source_sha = sha(file_bytes(source))
        attempts = {"version": "p2-r14d.normalized-attempts.v1", "source_sha256": source_sha, "attempts": rows}
        manifest = {"version": "p2-r14d.attempt-inventory.v1", "experiment_id": RUN,
                    "source_sha256": source_sha, "attempts_sha256": sha(file_bytes(attempts)), "original_artifacts": originals,
                    "case_ids": report["selected_case_ids"], "models": list(report["models"]), "variants": list(report["variants"]),
                    "repeats": list(range(1, report["settings"]["repeats"]+1)), "counts": COUNTS}
        validate_inventory(source, source_sha, attempts, manifest["attempts_sha256"], manifest, originals)
        require(report["expected_attempts"] == COUNTS["attempts"], "report count mismatch")
        contexts = {c["id"]: project_case(c) for c in source["cases"]}
        for row in rows:
            if row["status"] == "VALID":
                project_draft(row, contexts[row["case_id"]])
        args.output_dir.mkdir(mode=0o700, parents=True, exist_ok=False)
        for name, value in (("normalized-source.json", source), ("normalized-attempts.json", attempts), ("inventory.json", manifest)):
            write(args.output_dir / name, value)
    except (OSError, ValueError, TypeError, KeyError, SyntaxError, AttributeError) as exc:
        parser.error(str(exc))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
