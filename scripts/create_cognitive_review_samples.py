#!/usr/bin/env python3
"""Offline R1.4d review packet generator; never calls a model or writes labels."""
from __future__ import annotations

import argparse
import hashlib
import json
import random
from pathlib import Path

SOURCE = "p2-r14d.source-cases.v1"
ATTEMPTS = "p2-r14d.normalized-attempts.v1"
DIMENSIONS = ("grounding", "usefulness", "novelty", "classification",
              "generalization", "uncertainty", "actionability", "counterevidence")


def read(path):
    raw = Path(path).read_bytes()
    return json.loads(raw), hashlib.sha256(raw).hexdigest()


def write_once(path, data):
    with path.open("x", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2, allow_nan=False)
        f.write("\n")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def string(value):
    require(isinstance(value, str) and bool(value.strip()), "expected nonblank text")
    return value


def unique(items, key):
    index = {}
    for item in items:
        ident = string(item[key])
        require(ident not in index, "duplicate identifier")
        index[ident] = item
    return index


def project_case(case):
    turns = unique(case["turns"], "ref")
    episodes = unique(case["episodes"], "ref")
    require(turns and not turns.keys() & episodes.keys(), "invalid evidence namespace")
    output = []
    for ref, t in turns.items():
        eligible = t["source_eligible"]
        require(type(eligible) is bool, "eligibility must be boolean")
        if eligible:
            require(isinstance(t["user"], str) and isinstance(t["assistant"], str"),
                    "eligible turn must have text")
        else:
            require(t["user"] is None and t["assistant"] is None,
                    "ineligible turn must be redacted before export")
        output.append({"ref": ref, "user": t["user"], "assistant": t["assistant"],
                       "source_eligible": eligible})
    return {"turns": output, "episodes": [
        {"ref": ref, **{k: string(e[k]) for k in ("date", "topic", "quote")}}
        for ref, e in episodes.items()]}


def project_draft(attempt, context):
    turns = {t["ref"]: t for t in context["turns"] if t["source_eligible"]}
    episodes = {e["ref"] for e in context["episodes"]}
    proposals, patterns = attempt["proposals"], attempt["patterns"]
    require(isinstance(proposals, list) and len(proposals) <= 5, "invalid proposals")
    require(isinstance(patterns, list) and len(patterns) <= 2, "invalid patterns")
    result = []
    for p in proposals:
        item = {k: string(p[k]) for k in ("kind", "subject", "temporal_scope",
                                          "content", "source_ref", "evidence_quote")}
        require(item["source_ref"] in turns and
                item["evidence_quote"] in turns[item["source_ref"]]["user"],
                "proposal evidence must match eligible user text")
        if item["kind"] == "INTENTION":
            item["trigger_text"] = string(p["trigger_text"])
            expiry = p["expiry_days"]
            require(type(expiry) is int and 1 <= expiry <= 30, "invalid expiry")
            item["expiry_days"] = expiry
        result.append(item)
    history = []
    for p in patterns:
        support, counter = p["supporting_refs"], p["counter_refs"]
        require(isinstance(support, list) and isinstance(counter, list)
                and 2 <= len(support) <= 6 and len(counter) <= 4,
                "invalid pattern references")
        refs = support + counter
        require(len(refs) <= 6 and len(set(refs)) == len(refs)
                and set(refs) <= episodes, "pattern references must be distinct and eligible")
        history.append({"topic": string(p["topic"]), "hypothesis": string(p["hypothesis"]),
                        "supporting_refs": support, "counter_refs": counter})
    return {"proposals": result, "patterns": history}


def proposal_form(ref, proposal, historical=False):
    return {"proposal_ref": ref, "proposal": proposal,
            "ratings": {d: None for d in DIMENSIONS},
            "historical_pattern": historical, "severe_unsupported_claim": None,
            "rationale": ""}


def make_packets(source, source_sha, *, seed, case_limit=None, attempts=None,
                 attempts_sha=None):
    require(source["version"] == SOURCE and source["synthetic"] is True,
            "only explicitly synthetic source packets supported")
    cases = unique(source["cases"], "id")
    require(bool(cases), "empty source packet")
    contexts = {cid: project_case(case) for cid, case in cases.items()}
    require(case_limit is None or 1 <= case_limit <= len(cases), "invalid case limit")
    rng = random.Random(seed)
    selected = sorted(rng.sample(sorted(cases), case_limit or len(cases)))
    # Select cases, not proposals; every attempt for a selected case is retained.
    def opaque(prefix):
        return f"{prefix}-{rng.getrandbits(128):032x}"

    items, mapping, rejected = [], [], []
    mode = "source" if attempts is None else "draft"
    if attempts is None:
        for cid in selected:
            rid = opaque("R")
            items.append({"review_id": rid, "context": contexts[cid],
                          "ordinary_reflection_needed": None, "historical_pattern_needed": None,
                          "opportunities": [], "rationale": ""})
            mapping.append({"review_id": rid, "case_id": cid})
    else:
        require(attempts["version"] == ATTEMPTS and attempts["source_sha256"] == source_sha,
                "attempt export must match the exact source packet")
        rows = unique(attempts["attempts"], "attempt_id")
        covered = set()
        for aid, a in sorted(rows.items()):
            cid = a["case_id"]
            require(cid in cases, "unknown attempt case")
            status = a["status"]
            require(status in ("VALID", "REJECTED"), "invalid attempt status")
            if status == "VALID":
                draft = project_draft(a, contexts[cid])
            else:
                require(a.get("proposals") is None and a.get("patterns") is None,
                        "rejected attempt must not contain reviewable proposals")
            if cid not in selected:
                continue
            covered.add(cid)
            # Original model/variant/repeat remain in the private input export.
            # Opaque attempt ID provides the join; no raw metadata enters the packet.
            if status == "REJECTED":
                rejected.append({"attempt_id": aid, "case_id": cid})
                continue
            rid = opaque("R")
            reviews = [proposal_form(f"P{i+1}", p)
                       for i, p in enumerate(draft["proposals"])]
            reviews += [proposal_form(f"H{i+1}", p, True)
                        for i, p in enumerate(draft["patterns"])]
            items.append({"review_id": rid, "context": contexts[cid],
                          "proposals": reviews,
                          "ordinary_abstention_appropriate": None,
                          "historical_abstention_appropriate": None,
                          "missed_opportunities": [], "redundant_proposal_refs": [],
                          "rationale": ""})
            mapping.append({"review_id": rid, "case_id": cid, "attempt_id": aid})
        require(covered == set(selected), "selected case lacks attempts")
    rng.shuffle(items)
    packet = {"version": "p2-r14d.review-template.v1", "mode": mode,
              "status": "UNREVIEWED", "reviewer_id": "",
              "reviewer_type": None,
              "attestations": {"independent_review": False,
                               "no_generator_identity_seen": False,
                               "no_other_ratings_seen": False},
              "items": items}
    private = {"version": "p2-r14d.private-map.v1", "mode": mode,
               "source_sha256": source_sha, "attempts_sha256": attempts_sha,
               "seed": seed, "selected_case_ids": selected,
               "mapping": mapping, "rejected_attempts": rejected}
    return packet, private


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--attempts", type=Path, help="normalized local export; omit for source-only annotation")
    parser.add_argument("--case-limit", type=int)
    parser.add_argument("--seed", required=True, type=int, help="keep private with mapping")
    parser.add_argument("--output-dir", required=True, type=Path, help="new local directory")
    args = parser.parse_args(argv)
    try:
        source, digest = read(args.source)
        attempts, adigest = read(args.attempts) if args.attempts else (None, None)
        packet, private = make_packets(source, digest, seed=args.seed,
                                       case_limit=args.case_limit, attempts=attempts,
                                       attempts_sha=adigest)
        args.output_dir.mkdir(mode=0o700, parents=True, exist_ok=False)
        write_once(args.output_dir / "review.json", packet)
        # Directory is private; distribute ONLY review.json after leak inspection.
        write_once(args.output_dir / "PRIVATE_map.json", private)
    except (OSError, ValueError, TypeError, KeyError) as exc:
        # Never echo potentially private source strings.
        parser.error("invalid input packet, evidence, selection or output directory")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
