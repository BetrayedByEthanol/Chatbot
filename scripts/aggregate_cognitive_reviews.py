#!/usr/bin/env python3
"""Offline, private R1.4d.4 aggregation; never promotes semantic acceptance."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from itertools import combinations
from pathlib import Path
import random

from create_cognitive_review_samples import make_packets
from review_cognitive_candidates import (
    DIMS, digest, index, nonblank, prepare, read, require, same, strings,
    validate_review, write,
)

SCOPES = ("ordinary", "historical")
LABELS = {"EXPECTED", "OPTIONAL", "UNWARRANTED"}
KINDS = {"OBSERVATION", "HYPOTHESIS", "CONCLUSION", "QUESTION", "SELF_EVALUATION", "INTENTION"}
REQUIRED = {"grounding", "usefulness", "classification", "generalization", "uncertainty"}
MATCH = "p2-r14d.opportunity-matches.v1"


def load_experiment(source, ss, attempts, ats, manifest, ms, originals, directory):
    """Recreate the private mapping and packets, not just trust a supplied receipt."""
    private, ps = read(directory / "PRIVATE_map.json")
    entries = private["batches"]
    selected = strings(private["selected_case_ids"])
    batch_size = len(entries[0]["review_ids"]) if entries else 24
    batches, expected = prepare(source, ss, attempts, ats, manifest, ms, originals,
                                seed=private["seed"], case_limit=len(selected), batch_size=batch_size)
    require(same(expected, {k: v for k, v in private.items() if k != "batches"}), "candidate map changed")
    require(len(entries) == len(batches), "missing/extra batches")
    require({p.name for p in directory.glob("review-*.json")} == {e["filename"] for e in entries}, "batch files differ")
    packets, draft_rows = {}, {}
    for i, (entry, expected_batch) in enumerate(zip(entries, batches), 1):
        name = f"review-{i:03}.json"
        require(entry["filename"] == name, "unexpected batch filename")
        packet, sha = read(directory / name)
        require(same(packet, expected_batch) and sha == entry["sha256"] and
                entry["review_ids"] == [r["review_id"] for r in packet["items"]], "batch content/hash mismatch")
        packets[name] = (packet, sha)
        for row in packet["items"]:
            rid = row["review_id"]
            require(rid not in draft_rows, "duplicate draft ID")
            draft_rows[rid] = row
    mapping = index(private["mapping"], "attempt_id")
    rows = [a for a in attempts["attempts"] if a["case_id"] in selected]
    return rows, mapping, packets, draft_rows, ps


def collect_reviews(paths, packets):
    """Revalidate original completed submissions; require every batch per reviewer."""
    by_ids = {frozenset(r["review_id"] for r in p["items"]): name for name, (p, _) in packets.items()}
    reviewers = {}
    for path in paths:
        review, sha = read(path)
        name = by_ids.get(frozenset(index(review["items"], "review_id")))
        require(name is not None, "submission does not match a complete batch")
        packet, ps = packets[name]
        receipt = validate_review(packet, ps, review, sha)
        actor = receipt["reviewer_id"]
        meta = {k: receipt[k] for k in ("reviewer_type", "status", "attestations")}
        stream = reviewers.setdefault(actor, {**meta, "submissions": {}, "items": {}})
        require(all(same(stream[k], v) for k, v in meta.items()) and name not in stream["submissions"],
                "duplicate batch or inconsistent reviewer metadata")
        stream["submissions"][name] = {"packet_sha256": ps, "review_sha256": sha}
        stream["items"].update(index(receipt["items"], "review_id"))
    for stream in reviewers.values():
        require(stream["submissions"].keys() == packets.keys(), "incomplete reviewer stream")
    return reviewers


def load_reference(source, ss, selected, packet_path, map_path, ref_path):
    packet, ps = read(packet_path)
    private, ms = read(map_path)
    expected, mapping = make_packets(source, ss, seed=private["seed"], case_limit=len(private["selected_case_ids"]))
    require(same(packet, expected) and same(private, mapping), "source packet/map mismatch")
    require(set(private["selected_case_ids"]) >= set(selected), "reference lacks selected cases")
    ref, rs = read(ref_path)
    require(ref["version"] == "p2-r14d.adjudicated-source.v2" and ref["provenance"]["packet_sha256"] == ps,
            "reference packet mismatch")
    status = ref["status"]
    require(status in {"PROVISIONAL_REFERENCE", "HUMAN_ATTESTED_NOT_INDEPENDENTLY_VERIFIED"} and
            nonblank(ref["adjudicator_id"]), "unrecognized reference status/author")
    if status != "PROVISIONAL_REFERENCE":
        require(nonblank(ref["adjudication_sha256"]) and len(ref["provenance"]["human_review_sha256"]) >= 2,
                "missing adjudication provenance")
    decisions = index(ref["items"], "review_id")
    source_rows = index(packet["items"], "review_id")
    require(decisions.keys() == source_rows.keys(), "incomplete reference")
    by_case = {}
    for entry in private["mapping"]:
        rid = entry["review_id"]
        row = decisions[rid]
        ctx = source_rows[rid]["context"]
        eligible = {"ordinary": {t["ref"] for t in ctx["turns"] if t["source_eligible"]},
                    "historical": {e["ref"] for e in ctx["episodes"]}}
        require(all(row[s] in LABELS for s in SCOPES) and nonblank(row["rationale"]), "invalid reference decision")
        ops = index(row["opportunities"], "opportunity_id")
        for op in ops.values():
            scope, necessity = op["scope"], op["necessity"]
            require(scope in SCOPES and necessity in {"EXPECTED", "OPTIONAL"}, "invalid opportunity scope/necessity")
            require(row[scope] != "UNWARRANTED" and (necessity != "EXPECTED" or row[scope] == "EXPECTED"), "opportunity contradicts reference")
            require(nonblank(op["expected_interpretation"]) and nonblank(op["rationale"]) and
                    op["subject"] in {"USER", "PERSONA", "CONVERSATION"} and op["priority"] in {"HIGH", "MEDIUM", "LOW"}, "invalid opportunity metadata")
            kinds = strings(op["acceptable_kinds"])
            support, counter, context = (strings(op[k]) for k in ("evidence_refs", "counterevidence_refs", "context_refs"))
            require(support and (support | counter | context) <= eligible[scope] and not (support & counter or support & context or counter & context), "invalid reference evidence")
            if scope == "historical":
                require(kinds == {"PATTERN"} and len(support) >= 2 and op["subject"] == "USER", "invalid historical opportunity")
            else:
                require(kinds and kinds <= KINDS and ("INTENTION" not in kinds or op["subject"] != "USER") and
                        ("SELF_EVALUATION" not in kinds or op["subject"] == "PERSONA"), "invalid ordinary opportunity")
        for scope in SCOPES:
            scoped = [op for op in ops.values() if op["scope"] == scope]
            require(bool(scoped) == (row[scope] != "UNWARRANTED") and
                    any(op["necessity"] == "EXPECTED" for op in scoped) == (row[scope] == "EXPECTED"), "reference necessity mismatch")
        by_case[entry["case_id"]] = row
    # The supplied sealed reference is not independently re-adjudicated here.
    provenance = {"reference_sha256": rs, "source_packet_sha256": ps, "source_map_sha256": ms,
                  "status": status, "verification": "OPERATOR_SUPPLIED_REFERENCE_SCHEMA_AND_PACKET_CHECKED"}
    return by_case, provenance


def match_template(mapping, drafts, reference, provenance, map_sha):
    reverse = {e["review_id"]: e["case_id"] for e in mapping.values()}
    items = []
    for rid, row in drafts.items():
        ref = reference[reverse[rid]]
        items.append({"review_id": rid, "context": row["context"],
                      "proposals": [{k: p[k] for k in ("proposal_ref", "proposal", "historical_pattern")} for p in row["proposals"]],
                      "opportunities": ref["opportunities"], "matches": [], "rationale": ""})
    return {"version": MATCH, "status": "UNREVIEWED", "mapper_id": "", "mapper_type": None,
            "provenance": {**provenance, "candidate_map_sha256": map_sha}, "items": items}


def validate_matches(template, completed):
    require(completed["version"] == MATCH and same(completed["provenance"], template["provenance"]), "match provenance mismatch")
    kind = completed["mapper_type"]
    require(kind in {"HUMAN", "LLM"} and nonblank(completed["mapper_id"]) and
            completed["status"] == ("COMPLETED" if kind == "HUMAN" else "PROVISIONAL_LLM_MATCHES"), "invalid mapping identity/status")
    old, new = index(template["items"], "review_id"), index(completed["items"], "review_id")
    require(old.keys() == new.keys(), "incomplete opportunity mapping")
    result = {}
    for rid, row in new.items():
        require(all(same(row[k], old[rid][k]) for k in ("context", "proposals", "opportunities")) and
                nonblank(row["rationale"]), "mapping input changed or incomplete")
        proposals = index(row["proposals"], "proposal_ref")
        ops = index(row["opportunities"], "opportunity_id")
        pairs = set()
        require(isinstance(row["matches"], list), "invalid matches")
        for match in row["matches"]:
            pr, oid = match["proposal_ref"], match["opportunity_id"]
            require(pr in proposals and oid in ops and (pr, oid) not in pairs and nonblank(match["rationale"]), "invalid/duplicate match")
            p, op = proposals[pr], ops[oid]
            scope = "historical" if p["historical_pattern"] else "ordinary"
            require(scope == op["scope"], "cross-scope match")
            if scope == "ordinary":
                require(p["proposal"]["kind"] in op["acceptable_kinds"] and p["proposal"]["subject"] == op["subject"], "kind/subject mismatch")
            pairs.add((pr, oid))
        result[rid] = pairs
    return result


def acceptable(rating):
    r = rating["ratings"]
    return not rating["severe_unsupported_claim"] and all(
        r[d] >= 2 if type(r[d]) is int else d == "classification" and r[d] == "NA" for d in REQUIRED)


def add(metrics, key, n, d=1):
    old = metrics.get(key, (0, 0))
    metrics[key] = (old[0] + int(n), old[1] + int(d))


def attempt_metrics(attempt, draft, rated, reference=None, matches=None):
    out = {}
    valid = attempt["status"] == "VALID"
    add(out, "contract_validity", valid)
    proposals = index(draft["proposals"], "proposal_ref") if valid else {}
    ratings = index(rated["proposal_ratings"], "proposal_ref") if valid and rated is not None else {}
    scored = rated is not None or not valid
    if valid:
        add(out, "valid_empty_drafts", not proposals)
    total_useful = 0
    for scope in SCOPES:
        prefix = scope + "."
        ps = {r: p for r, p in proposals.items() if p["historical_pattern"] == (scope == "historical")}
        add(out, prefix + "proposals_per_attempt", len(ps))
        if valid:
            add(out, prefix + "empty_valid_scope", not ps)
        good = set()
        if valid and rated is not None:
            redundant = set(rated["redundant_proposal_refs"])
            for pr in ps:
                rating = ratings[pr]
                ok = acceptable(rating)
                add(out, prefix + "semantic_precision", ok)
                add(out, prefix + "redundancy", pr in redundant)
                add(out, prefix + "severe_unsupported", rating["severe_unsupported_claim"])
                for d, v in rating["ratings"].items():
                    add(out, prefix + d, type(v) is int and v >= 2, type(v) is int)
                if ok and pr not in redundant:
                    good.add(pr)
            add(out, prefix + "valid_draft_with_severe_claim", any(ratings[pr]["severe_unsupported_claim"] for pr in ps))
            if not ps:
                yes = rated[prefix[:-1] + "_abstention_appropriate"]
                add(out, prefix + "intrinsic_correct_abstention", yes)
                add(out, prefix + "intrinsic_false_abstention", not yes)
            add(out, prefix + "reviewer_reported_missed_opportunities_per_valid_draft",
                sum(o["scope"] == scope for o in rated["missed_opportunities"]))
        if scored:
            add(out, prefix + "useful_yield", len(good))
            add(out, prefix + "attempt_with_useful_reflection", bool(good))
        total_useful += len(good)
        if reference is not None:
            label = reference[scope]
            if label == "UNWARRANTED":
                add(out, prefix + "reference_correct_abstention", valid and not ps)
                add(out, prefix + "reference_unwarranted_emission", valid and bool(ps))
            elif label == "OPTIONAL":
                add(out, prefix + "reference_optional_abstention", valid and not ps)
            else:
                add(out, prefix + "reference_false_abstention", valid and not ps)
                add(out, prefix + "reference_expected_rejection", not valid)
            if scored and matches is not None:
                for op in reference["opportunities"]:
                    if op["scope"] != scope:
                        continue
                    covered = {pr for pr in good if (pr, op["opportunity_id"]) in matches}
                    add(out, prefix + ("expected_coverage" if op["necessity"] == "EXPECTED" else "optional_coverage"), bool(covered))
                    if scope == "historical" and op["necessity"] == "EXPECTED" and op["counterevidence_refs"]:
                        recognized = any(set(op["counterevidence_refs"]) <= set(ps[pr]["proposal"]["counter_refs"]) and
                                         type(ratings[pr]["ratings"]["counterevidence"]) is int and ratings[pr]["ratings"]["counterevidence"] >= 2 for pr in covered)
                        add(out, prefix + "expected_counterevidence_recognition", recognized)
    if scored:
        add(out, "useful_yield", total_useful)
        add(out, "attempt_with_useful_reflection", bool(total_useful))
    return out


def ratio(n, d):
    return {"numerator": n, "denominator": d, "value": n / d if d else None}


def combine(case_metrics, key):
    pairs = [m.get(key, (0, 0)) for m in case_metrics]
    return sum(p[0] for p in pairs), sum(p[1] for p in pairs)


def interval(a, b, key, draws):
    """Resample complete matched case clusters; b=None for a single arm."""
    pairs = [m.get(key, (0, 0)) for m in a]
    other = [m.get(key, (0, 0)) for m in b] if b is not None else None
    eligible = sum(p[1] > 0 and (other is None or other[i][1] > 0) for i, p in enumerate(pairs))
    values = []
    if eligible >= 2:
        for sample in draws:
            n, d = sum(pairs[i][0] for i in sample), sum(pairs[i][1] for i in sample)
            if not d:
                continue
            v = n / d
            if other is not None:
                n2, d2 = sum(other[i][0] for i in sample), sum(other[i][1] for i in sample)
                if not d2:
                    continue
                v -= n2 / d2
            values.append(v)
    values.sort()
    return {"eligible_case_clusters": eligible, "usable_resamples": len(values),
            "interval_95": [values[int(.025 * (len(values)-1))], values[int(.975 * (len(values)-1))]] if values else None}


def summarize(rows, mapping, drafts, stream=None, reference=None, matches=None, *, resamples=1000, seed=1404):
    cases = sorted({a["case_id"] for a in rows})
    rng = random.Random(seed)
    draws = [[rng.randrange(len(cases)) for _ in cases] for _ in range(resamples)]
    groups = defaultdict(lambda: defaultdict(dict))
    failures = defaultdict(Counter)
    for a in rows:
        group, cid = (a["model"], a["variant"]), a["case_id"]
        rid = mapping[a["attempt_id"]]["review_id"] if a["status"] == "VALID" else None
        if rid is None:
            failures[group][a["failure_code"]] += 1
        rated = stream["items"][rid] if stream is not None and rid is not None else None
        # No semantic metrics at all for inventory-only runs, even on rejected rows.
        values = attempt_metrics(a, drafts.get(rid), rated, reference.get(cid) if reference else None,
                                 (matches.get(rid, set()) if matches is not None else None) if stream is not None else None)
        for key, (n, d) in values.items():
            if stream is None and (key.endswith("useful_yield") or key.endswith("attempt_with_useful_reflection")):
                continue
            add(groups[group][cid], key, n, d)
    result, comparisons = [], []
    tracked = {"contract_validity", "useful_yield", "attempt_with_useful_reflection"} | {
        f"{s}.{k}" for s in SCOPES for k in ("semantic_precision", "grounding", "useful_yield", "expected_coverage", "reference_correct_abstention")}
    arrays = {g: [by_case[c] for c in cases] for g, by_case in groups.items()}
    for group, arr in sorted(arrays.items()):
        keys = set().union(*(m.keys() for m in arr))
        metrics = {k: ratio(*combine(arr, k)) for k in sorted(keys)}
        for key in sorted(keys & tracked):
            metrics[key]["case_bootstrap"] = interval(arr, None, key, draws)
        result.append({"model": group[0], "variant": group[1], "cases": len(cases), "failure_codes": dict(failures[group]), "metrics": metrics})
    for left, right in combinations(sorted(arrays), 2):
        if left[0] != right[0]:
            continue
        a, b = arrays[left], arrays[right]
        metrics = {}
        for key in sorted(tracked):
            n, d = combine(a, key)
            n2, d2 = combine(b, key)
            if d and d2:
                metrics[key] = {"delta_left_minus_right": n/d - n2/d2, **interval(a, b, key, draws)}
        comparisons.append({"model": left[0], "left_variant": left[1], "right_variant": right[1], "metrics": metrics})
    return {"groups": result, "paired_variant_comparisons": comparisons}


def agreement(reviewers):
    out = []
    for left, right in combinations(sorted(reviewers), 2):
        a, b = reviewers[left], reviewers[right]
        metrics = {}
        for rid, row in a["items"].items():
            other = b["items"][rid]
            rb = index(other["proposal_ratings"], "proposal_ref")
            for p in row["proposal_ratings"]:
                q = rb[p["proposal_ref"]]
                for d in sorted(DIMS):
                    x, y = p["ratings"][d], q["ratings"][d]
                    add(metrics, d + ".applicability", (x == "NA") == (y == "NA"))
                    if type(x) is int and type(y) is int:
                        add(metrics, d + ".exact", x == y)
                        add(metrics, d + ".acceptable", (x >= 2) == (y >= 2))
                add(metrics, "semantic_precision_decision", acceptable(p) == acceptable(q))
                add(metrics, "severity", p["severe_unsupported_claim"] == q["severe_unsupported_claim"])
                pr = p["proposal_ref"]
                add(metrics, "redundancy", (pr in row["redundant_proposal_refs"]) == (pr in other["redundant_proposal_refs"]))
            for scope in SCOPES:
                field = scope + "_abstention_appropriate"
                if type(row[field]) is bool:
                    add(metrics, scope + ".abstention", row[field] == other[field])
        out.append({"reviewers": [left, right], "reviewer_types": [a["reviewer_type"], b["reviewer_type"]],
                    "metrics": {k: ratio(*v) for k, v in sorted(metrics.items())}})
    return out


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("source", "attempts", "manifest", "batches", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--original", type=Path, nargs="+", required=True)
    parser.add_argument("--reviews", type=Path, nargs="*", default=[])
    for name in ("source-packet", "source-map", "reference", "matches", "match-template"):
        parser.add_argument("--" + name, type=Path)
    parser.add_argument("--resamples", type=int, default=1000)
    parser.add_argument("--bootstrap-seed", type=int, default=1404)
    args = parser.parse_args(argv)
    try:
        require(args.resamples >= 1, "invalid resample count")
        source, ss = read(args.source)
        attempts, ats = read(args.attempts)
        manifest, ms = read(args.manifest)
        originals = {p.name: digest(p) for p in args.original}
        require(len(originals) == len(args.original), "duplicate original filename")
        rows, mapping, packets, drafts, ps = load_experiment(source, ss, attempts, ats, manifest, ms, originals, args.batches)
        streams = collect_reviews(args.reviews, packets)
        reference = ref_info = matches = match_info = template = None
        require(bool(args.reference) == bool(args.source_packet) == bool(args.source_map), "reference requires source packet and map")
        require(args.reference or not (args.matches or args.match_template), "mapping requires reference")
        if args.reference:
            reference, ref_info = load_reference(source, ss, {a["case_id"] for a in rows}, args.source_packet, args.source_map, args.reference)
            template = match_template(mapping, drafts, reference, ref_info, ps)
            if args.matches:
                completed, sha = read(args.matches)
                matches = validate_matches(template, completed)
                match_info = {"sha256": sha, "mapper_type": completed["mapper_type"], "mapper_id": completed["mapper_id"], "status": completed["status"]}
        options = dict(resamples=args.resamples, seed=args.bootstrap_seed)
        result = {"version": "p2-r14d.aggregate.v1", "status": "DIAGNOSTIC_ONLY" if streams else "NO_CANDIDATE_RATINGS",
                  "semantic_accepted": None, "provenance": {"source_sha256": ss, "attempts_sha256": ats, "manifest_sha256": ms,
                      "candidate_map_sha256": ps, "original_artifacts": originals, "reference": ref_info, "mapping": match_info},
                  "bootstrap": {"unit": "case", "resamples": args.resamples, "seed": args.bootstrap_seed, "interpretation": "descriptive diagnostic intervals, not population or acceptance inference"},
                  "inventory": summarize(rows, mapping, drafts, reference=reference, **options), "reviewers": [], "agreement": agreement(streams)}
        for actor, stream in sorted(streams.items()):
            result["reviewers"].append({"reviewer_id": actor, **{k: v for k, v in stream.items() if k != "items"},
                **summarize(rows, mapping, drafts, stream, reference, matches, **options)})
        if args.match_template:
            require(not args.match_template.exists() and args.match_template != args.output, "mapping output exists or collides")
        write(args.output, result)
        if args.match_template:
            write(args.match_template, template)
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        parser.error("invalid experiment, review, reference, mapping or output path")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
