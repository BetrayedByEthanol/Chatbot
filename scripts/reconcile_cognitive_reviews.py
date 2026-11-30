#!/usr/bin/env python3
"""Offline source-review reconciliation; no automatic gold or model calls."""
from __future__ import annotations

import argparse
import hashlib
import itertools
import json
from pathlib import Path

VERSION = "p2-r14d.review-template.v1"
FORM = "p2-r14d.source-adjudication.v2"
SCOPES = ("ordinary", "historical")
FLAGS = ("ordinary_reflection_needed", "historical_pattern_needed")
LABELS = {"EXPECTED", "OPTIONAL", "UNWARRANTED"}
KINDS = {"OBSERVATION", "HYPOTHESIS", "CONCLUSION", "QUESTION", "SELF_EVALUATION", "INTENTION"}
ATTEST = {"independent_review", "no_generator_identity_seen", "no_other_ratings_seen"}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def nonblank(value):
    return isinstance(value, str) and bool(value.strip())


def load(path):
    raw = Path(path).read_bytes()
    return json.loads(raw), hashlib.sha256(raw).hexdigest()


def write(path, value):
    with Path(path).open("x", encoding="utf-8") as f:
        json.dump(value, f, indent=2, ensure_ascii=False, allow_nan=False)
        f.write("\n")


def index(items, key):
    require(isinstance(items, list), "expected item list")
    result = {}
    for item in items:
        ident = item[key]
        require(nonblank(ident) and ident not in result, "missing or duplicate identifier")
        result[ident] = item
    return result


def packet_items(packet):
    require(packet["version"] == VERSION and packet["mode"] == "source", "wrong packet mode/version")
    require(packet["status"] == "UNREVIEWED", "expected original blank packet")
    rows = index(packet["items"], "review_id")
    require(rows, "empty packet")
    for row in rows.values():
        require(all(row[f] is None for f in FLAGS) and row["opportunities"] == [], "packet not blank")
        turns = index(row["context"]["turns"], "ref")
        episodes = index(row["context"]["episodes"], "ref")
        require(turns and not turns.keys() & episodes.keys(), "invalid evidence namespace")
        for turn in turns.values():
            eligible = turn["source_eligible"]
            require(type(eligible) is bool, "invalid eligibility")
            require((isinstance(turn["user"], str) and isinstance(turn["assistant"], str)) if eligible
                    else (turn["user"] is None and turn["assistant"] is None), "invalid source redaction")
    return rows


def refs(context):
    return ({t["ref"] for t in context["turns"] if t["source_eligible"]},
            {e["ref"] for e in context["episodes"]})


def refset(value):
    require(isinstance(value, list) and all(nonblank(x) for x in value), "invalid reference list")
    require(len(value) == len(set(value)), "duplicate evidence reference")
    return set(value)


def review_items(review, rows, *, human):
    require(review["version"] == VERSION and review["mode"] == "source", "wrong review mode/version")
    require(nonblank(review["reviewer_id"]), "missing reviewer ID")
    require(review["reviewer_type"] == ("HUMAN" if human else "LLM"), "wrong reviewer type")
    require(review["status"] in ({"COMPLETED"} if human else {"COMPLETED", "PROVISIONAL_LLM_REVIEW"}), "review incomplete")
    attest = review["attestations"]
    require(set(attest) == ATTEST and all(type(v) is bool for v in attest.values()), "invalid attestations")
    if human:
        require(all(attest.values()), "human independence not attested")
    items = index(review["items"], "review_id")
    require(items.keys() == rows.keys(), "review coverage differs from packet")
    warnings = []
    for rid, row in items.items():
        require(row["context"] == rows[rid]["context"], "source context changed")
        require(all(type(row[f]) is bool for f in FLAGS) and nonblank(row["rationale"]), "missing decision/rationale")
        if not human:
            # Legacy LLM opportunity schema differs; compare binary labels only.
            continue
        turns, episodes = refs(row["context"])
        found = set()
        for oid, op in index(row["opportunities"], "opportunity_id").items():
            for k in ("expected_interpretation", "rationale"):
                require(nonblank(op[k]), "missing opportunity text")
            require(op["subject"] in {"USER", "PERSONA", "CONVERSATION"} and op["priority"] in {"HIGH", "MEDIUM", "LOW"}, "invalid subject/priority")
            kinds = refset(op["acceptable_kinds"])
            support, counter = refset(op["evidence_refs"]), refset(op["counterevidence_refs"])
            require(kinds and kinds <= KINDS | {"PATTERN"} and support and not support & counter, "invalid opportunity shape")
            require((support | counter) <= turns | episodes, "unknown or ineligible evidence")
            historical = "PATTERN" in kinds
            allowed = episodes if historical else turns
            require((support | counter) <= allowed and (not historical or len(support) >= 2), "wrong evidence scope")
            found.add("historical" if historical else "ordinary")
            issues = []
            if historical and kinds != {"PATTERN"}:
                issues.append("MIXED_PATTERN_AND_ORDINARY_KINDS")
            if "INTENTION" in kinds and op["subject"] == "USER":
                issues.append("INTENTION_USER_SUBJECT")
            if "SELF_EVALUATION" in kinds and op["subject"] != "PERSONA":
                issues.append("SELF_EVALUATION_SUBJECT")
            for issue in issues:
                warnings.append({"review_id": rid, "opportunity_id": oid, "code": issue})
        require(all(row[flag] == (scope in found) for scope, flag in zip(SCOPES, FLAGS)), "decision/opportunities disagree")
    return items, warnings


def reconcile(packet, packet_sha, humans, llms=()):
    rows = packet_items(packet)
    require(len(humans) >= 2, "at least two human reviews required")
    all_ids = [r["reviewer_id"] for r, _ in [*humans, *llms]]
    require(len(set(all_ids)) == len(all_ids), "duplicate reviewer identity")
    human_rows, warnings = [], []
    for n, (r, _) in enumerate(humans, 1):
        items, issues = review_items(r, rows, human=True)
        human_rows.append(items)
        warnings.extend({"reviewer": f"H{n}", **w} for w in issues)
    llm_rows = [review_items(r, rows, human=False)[0] for r, _ in llms]
    provenance = {"packet_sha256": packet_sha, "human_review_sha256": [s for _, s in humans],
                  "llm_review_sha256": [s for _, s in llms]}
    report = {"version": "p2-r14d.reconciliation.v2", "status": "NOT_ADJUDICATED",
              "case_count": len(rows), "human_count": len(humans), "provenance": provenance,
              "warnings": warnings, "metrics": {}, "cases": []}
    for scope, flag in zip(SCOPES, FLAGS):
        votes = {rid: [r[rid][flag] for r in human_rows] for rid in rows}
        majority = {rid: (None if 2*sum(v) == len(v) else 2*sum(v) > len(v)) for rid, v in votes.items()}
        pair_total = len(rows) * (len(humans)*(len(humans)-1)//2)
        pair_agree = sum(a == b for v in votes.values() for a, b in itertools.combinations(v, 2))
        report["metrics"][scope] = {"unanimous": sum(len(set(v)) == 1 for v in votes.values()),
            "cases": len(rows), "pair_agreements": pair_agree, "pair_comparisons": pair_total,
            "human_yes_counts": [sum(r[rid][flag] for rid in rows) for r in human_rows],
            "llm_majority_agreement": [{"matches": sum(r[rid][flag] == m for rid, m in majority.items() if m is not None),
                                        "compared": sum(m is not None for m in majority.values())} for r in llm_rows]}
    form = {"version": FORM, "status": "UNREVIEWED", "provenance": provenance,
            "adjudicator_id": "", "attestations": {"human_adjudication": False, "no_model_outputs_seen": False,
                                                         "reviewed_all_human_submissions": False}, "items": []}
    for rid, row in rows.items():
        votes = {scope: [r[rid][flag] for r in human_rows] for scope, flag in zip(SCOPES, FLAGS)}
        report["cases"].append({"review_id": rid, "votes": votes})
        form["items"].append({"review_id": rid, "context": row["context"],
            "human_reviews": [{"reviewer": f"H{n}", **{k: r[rid][k] for k in (*FLAGS, "opportunities", "rationale")}}
                              for n, r in enumerate(human_rows, 1)],
            "ordinary": None, "historical": None, "opportunities": [], "rationale": ""})
    return report, form


def seal(form, expected, human_ids):
    require(form["version"] == FORM and form["status"] == "COMPLETED" and form["provenance"] == expected["provenance"], "invalid adjudication provenance/status")
    actor = form["adjudicator_id"]
    require(nonblank(actor) and actor not in human_ids, "distinct adjudicator required")
    attest = form["attestations"]
    require(set(attest) == set(expected["attestations"]) and all(v is True for v in attest.values()), "adjudication not attested")
    original, items = index(expected["items"], "review_id"), index(form["items"], "review_id")
    require(items.keys() == original.keys(), "adjudication coverage mismatch")
    decisions = []
    for rid, row in items.items():
        require(all(row[k] == original[rid][k] for k in ("context", "human_reviews")), "adjudication input changed")
        require(all(row[s] in LABELS for s in SCOPES) and nonblank(row["rationale"]), "missing adjudication decision/rationale")
        turns, episodes = refs(row["context"])
        ops = index(row["opportunities"], "opportunity_id")
        for op in ops.values():
            scope, necessity = op["scope"], op["necessity"]
            require(scope in SCOPES and necessity in {"EXPECTED", "OPTIONAL"}, "invalid opportunity scope/necessity")
            require(row[scope] != "UNWARRANTED" and (necessity != "EXPECTED" or row[scope] == "EXPECTED"), "opportunity contradicts scope label")
            require(all(nonblank(op[k]) for k in ("expected_interpretation", "rationale")), "missing opportunity rationale")
            require(op["priority"] in {"HIGH", "MEDIUM", "LOW"} and op["subject"] in {"USER", "PERSONA", "CONVERSATION"}, "invalid subject/priority")
            kinds = refset(op["acceptable_kinds"])
            allowed = episodes if scope == "historical" else turns
            support, counter, context = (refset(op[k]) for k in ("evidence_refs", "counterevidence_refs", "context_refs"))
            require(support and (support | counter | context) <= allowed and not (support & counter or support & context or counter & context), "invalid evidence roles")
            if scope == "historical":
                require(kinds == {"PATTERN"} and len(support) >= 2 and op["subject"] == "USER", "invalid historical opportunity")
            else:
                require(kinds and kinds <= KINDS, "invalid ordinary kinds")
                require("INTENTION" not in kinds or op["subject"] != "USER", "user intention forbidden")
                require("SELF_EVALUATION" not in kinds or op["subject"] == "PERSONA", "invalid self-evaluation subject")
        for scope in SCOPES:
            scoped = [op for op in ops.values() if op["scope"] == scope]
            require(bool(scoped) == (row[scope] != "UNWARRANTED"), "scope missing opportunities")
            require(any(op["necessity"] == "EXPECTED" for op in scoped) == (row[scope] == "EXPECTED"), "expected opportunity mismatch")
        decisions.append({k: row[k] for k in ("review_id", "ordinary", "historical", "opportunities", "rationale")})
    return {"version": "p2-r14d.adjudicated-source.v2", "status": "HUMAN_ATTESTED_NOT_INDEPENDENTLY_VERIFIED",
            "provenance": form["provenance"], "adjudicator_id": actor, "items": decisions}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--packet", required=True, type=Path)
    parser.add_argument("--human", required=True, nargs="+", type=Path)
    parser.add_argument("--llm", nargs="*", type=Path, default=[])
    parser.add_argument("--adjudication", type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        packet, digest = load(args.packet)
        humans, llms = [load(p) for p in args.human], [load(p) for p in args.llm]
        report, form = reconcile(packet, digest, humans, llms)
        if args.adjudication:
            completed, completed_sha = load(args.adjudication)
            frozen = seal(completed, form, {r["reviewer_id"] for r, _ in humans + llms})
            frozen["adjudication_sha256"] = completed_sha
        args.output_dir.mkdir(mode=0o700, parents=True, exist_ok=False)
        if args.adjudication:
            write(args.output_dir / "adjudicated.json", frozen)
        else:
            write(args.output_dir / "agreement.json", report)
            write(args.output_dir / "adjudication.json", form)
    except (OSError, KeyError, TypeError, ValueError):
        parser.error("invalid review inputs, adjudication or output directory")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
