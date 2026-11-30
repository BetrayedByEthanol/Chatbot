#!/usr/bin/env python3
"""Offline candidate review preparation and validation; no automatic semantic labels."""
from __future__ import annotations

import argparse
import hashlib
import itertools
import json
from pathlib import Path

VERSION = "p2-r14d.candidate-review.v2"
MANIFEST = "p2-r14d.attempt-inventory.v1"
DIMS = {"grounding", "usefulness", "novelty", "classification", "generalization",
        "uncertainty", "actionability", "counterevidence"}
ATTEST = {"independent_review", "no_generator_identity_seen", "no_other_ratings_seen"}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def nonblank(v):
    return isinstance(v, str) and bool(v.strip())


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def read(path):
    raw = Path(path).read_bytes()
    return json.loads(raw), hashlib.sha256(raw).hexdigest()


def write(path, obj):
    with Path(path).open("x", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2, allow_nan=False)
        f.write("\n")


def index(rows, key):
    require(isinstance(rows, list), "expected list")
    result = {}
    for row in rows:
        ident = row[key]
        require(nonblank(ident) and ident not in result, "missing/duplicate identifier")
        result[ident] = row
    return result


def strings(values):
    require(isinstance(values, list) and all(nonblank(x) for x in values), "invalid string list")
    require(len(set(values)) == len(values), "duplicate list member")
    return set(values)


def validate_inventory(source, source_sha, attempts, attempts_sha, manifest, original_hashes):
    """Check a coordinator-supplied inventory, not the unknown raw report schema."""
    require(source["version"] == "p2-r14d.source-cases.v1" and source["synthetic"] is True,
            "expected synthetic source")
    require(attempts["version"] == "p2-r14d.normalized-attempts.v1" and attempts["source_sha256"] == source_sha,
            "attempt/source mismatch")
    require(manifest["version"] == MANIFEST and nonblank(manifest["experiment_id"]), "invalid inventory version/identity")
    require(manifest["source_sha256"] == source_sha and manifest["attempts_sha256"] == attempts_sha,
            "inventory hash mismatch")
    require(bool(original_hashes) and manifest["original_artifacts"] == original_hashes, "original artifact hash mismatch")
    cases = strings(manifest["case_ids"])
    models, variants = strings(manifest["models"]), strings(manifest["variants"])
    repeats = manifest["repeats"]
    require(isinstance(repeats, list) and repeats and all(type(r) is int and r >= 1 for r in repeats)
            and len(set(repeats)) == len(repeats), "invalid repeat inventory")
    require(cases and models and variants and cases == set(index(source["cases"], "id")), "invalid case/model/variant inventory")
    expected = set(itertools.product(cases, models, variants, repeats))
    counts = dict(attempts=0, valid=0, rejected=0, ordinary_proposals=0, historical_patterns=0)
    seen = set()
    for a in index(attempts["attempts"], "attempt_id").values():
        key = (a["case_id"], a["model"], a["variant"], a["repeat"])
        require(type(a["repeat"]) is int and key in expected and key not in seen, "unexpected/duplicate matched group")
        seen.add(key)
        counts["attempts"] += 1
        if a["status"] == "VALID":
            require(isinstance(a["proposals"], list) and isinstance(a["patterns"], list), "invalid canonical draft export")
            counts["valid"] += 1
            counts["ordinary_proposals"] += len(a["proposals"])
            counts["historical_patterns"] += len(a["patterns"])
        else:
            require(a["status"] == "REJECTED" and nonblank(a["failure_code"])
                    and a.get("proposals") is None and a.get("patterns") is None, "invalid rejected attempt")
            counts["rejected"] += 1
    require(seen == expected, "missing matched groups")
    declared = manifest["counts"]
    require(set(declared) == set(counts) and all(type(v) is int for v in declared.values())
            and counts == declared, "inventory count mismatch")
    return counts


def prepare(source, source_sha, attempts, attempts_sha, manifest, manifest_sha, original_hashes,
            *, seed, case_limit=None, batch_size=24):
    from create_cognitive_review_samples import make_packets

    counts = validate_inventory(source, source_sha, attempts, attempts_sha, manifest, original_hashes)
    require(type(batch_size) is int and batch_size > 0, "invalid batch size")
    packet, private = make_packets(source, source_sha, seed=seed, case_limit=case_limit,
                                   attempts=attempts, attempts_sha=attempts_sha)
    items = packet.pop("items")
    packet["version"] = VERSION
    batches = [{**packet, "items": items[i:i+batch_size]} for i in range(0, len(items), batch_size)]
    private.update(version="p2-r14d.candidate-review-map.v2", manifest_sha256=manifest_sha,
                   original_artifacts=original_hashes, inventory_counts=counts,
                   origin_status="NORMALIZED_OPERATOR_EXPORT_NOT_RAW_ADAPTER_VERIFIED")
    return batches, private


def same(a, b):
    # JSON serialization also distinguishes booleans from integers.
    return json.dumps(a, sort_keys=True, ensure_ascii=False, allow_nan=False) == json.dumps(b, sort_keys=True, ensure_ascii=False, allow_nan=False)


def validate_review(packet, packet_sha, review, review_sha):
    require(packet["version"] == review["version"] == VERSION and packet["mode"] == review["mode"] == "draft"
            and packet["status"] == "UNREVIEWED", "invalid packet/version/mode")
    actor, kind = review["reviewer_id"], review["reviewer_type"]
    require(nonblank(actor) and kind in {"HUMAN", "LLM"}, "invalid reviewer identity/type")
    require(review["status"] == ("COMPLETED" if kind == "HUMAN" else "PROVISIONAL_LLM_REVIEW"), "incorrect completion status")
    attest = review["attestations"]
    require(set(attest) == ATTEST and all(type(v) is bool for v in attest.values()), "invalid attestations")
    if kind == "HUMAN":
        require(all(attest.values()), "human independence not attested")
    old, new = index(packet["items"], "review_id"), index(review["items"], "review_id")
    require(old and old.keys() == new.keys(), "missing/extra draft reviews")
    decisions = []
    for rid, row in old.items():
        rated = new[rid]
        require(same(row["context"], rated["context"]), "source context changed")
        a, b = index(row["proposals"], "proposal_ref"), index(rated["proposals"], "proposal_ref")
        require(a.keys() == b.keys(), "missing/extra proposals")
        present = {"ordinary": False, "historical": False}
        proposal_ratings = []
        for ref, p in a.items():
            q = b[ref]
            historical = p["historical_pattern"]
            require(type(historical) is bool and same(historical, q["historical_pattern"])
                    and same(p["proposal"], q["proposal"]), "candidate changed")
            require(set(p["ratings"]) == DIMS and all(v is None for v in p["ratings"].values())
                    and p["severe_unsupported_claim"] is None, "original proposal not blank")
            present["historical" if historical else "ordinary"] = True
            ratings = q["ratings"]
            require(set(ratings) == DIMS, "missing/extra rating dimensions")
            na = {"actionability", "counterevidence"} | ({"classification"} if historical else set())
            for d, v in ratings.items():
                require((type(v) is int and 0 <= v <= 3) or (v == "NA" and d in na), "invalid rating")
            require(type(q["severe_unsupported_claim"]) is bool and nonblank(q["rationale"]), "missing severity/rationale")
            proposal_ratings.append({k: q[k] for k in ("proposal_ref", "ratings", "severe_unsupported_claim", "rationale")})
        for scope, has_output in present.items():
            field = f"{scope}_abstention_appropriate"
            require(row[field] is None and (rated[field] == "NA" if has_output else type(rated[field]) is bool), "invalid abstention assessment")
        require(strings(rated["redundant_proposal_refs"]) <= set(a), "unknown redundant proposal")
        eligible = {"ordinary": {t["ref"] for t in row["context"]["turns"] if t["source_eligible"]},
                    "historical": {e["ref"] for e in row["context"]["episodes"]}}
        missed = rated["missed_opportunities"]
        require(isinstance(missed, list), "invalid missed opportunity list")
        for op in missed:
            scope = op["scope"]
            require(scope in eligible and nonblank(op["expected_interpretation"]) and nonblank(op["rationale"]), "invalid missed opportunity")
            evidence = strings(op["evidence_refs"])
            require(evidence <= eligible[scope] and len(evidence) >= (2 if scope == "historical" else 1), "ineligible missed opportunity evidence")
        require(nonblank(rated["rationale"]), "missing draft rationale")
        decisions.append({"review_id": rid, "proposal_ratings": proposal_ratings,
                          **{k: rated[k] for k in ("ordinary_abstention_appropriate", "historical_abstention_appropriate",
                              "missed_opportunities", "redundant_proposal_refs", "rationale")}})
    return {"version": "p2-r14d.validated-candidate-review.v2",
            "status": "HUMAN_ATTESTED_NOT_ADJUDICATED" if kind == "HUMAN" else "PROVISIONAL_LLM_REVIEW",
            "packet_sha256": packet_sha, "review_sha256": review_sha, "reviewer_id": actor,
            "reviewer_type": kind, "attestations": attest, "items": decisions}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest="action", required=True)
    p = subs.add_parser("prepare")
    for name in ("source", "attempts", "manifest", "output-dir"):
        p.add_argument("--" + name, required=True, type=Path)
    p.add_argument("--original", required=True, nargs="+", type=Path)
    p.add_argument("--seed", required=True, type=int)
    p.add_argument("--case-limit", type=int)
    p.add_argument("--batch-size", type=int, default=24)
    v = subs.add_parser("validate")
    for name in ("packet", "review", "output"):
        v.add_argument("--" + name, required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        if args.action == "prepare":
            source, ssha = read(args.source)
            attempts, asha = read(args.attempts)
            manifest, msha = read(args.manifest)
            originals = {p.name: digest(p) for p in args.original}
            require(len(originals) == len(args.original), "duplicate original filename")
            batches, private = prepare(source, ssha, attempts, asha, manifest, msha, originals,
                                       seed=args.seed, case_limit=args.case_limit, batch_size=args.batch_size)
            args.output_dir.mkdir(mode=0o700, parents=True, exist_ok=False)
            private["batches"] = []
            for i, batch in enumerate(batches, 1):
                path = args.output_dir / f"review-{i:03}.json"
                write(path, batch)
                private["batches"].append({"filename": path.name, "sha256": digest(path),
                                           "review_ids": [r["review_id"] for r in batch["items"]]})
            write(args.output_dir / "PRIVATE_map.json", private)
        else:
            packet, psha = read(args.packet)
            review, rsha = read(args.review)
            write(args.output, validate_review(packet, psha, review, rsha))
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        parser.error("invalid inventory, source, candidate review or output path")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
