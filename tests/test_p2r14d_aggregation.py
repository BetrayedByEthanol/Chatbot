"""Synthetic offline aggregation tests; no actual benchmark labels."""
from copy import deepcopy
import importlib.util
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
spec = importlib.util.spec_from_file_location("candidate_tests", Path(__file__).with_name("test_p2r14d_candidate_review.py"))
candidate_tests = importlib.util.module_from_spec(spec)
spec.loader.exec_module(candidate_tests)


@pytest.fixture
def agg(monkeypatch):
    monkeypatch.syspath_prepend(str(SCRIPTS))
    import aggregate_cognitive_reviews as m
    return m


@pytest.fixture
def experiment(agg, tmp_path):
    source, attempts, manifest, _ = candidate_tests.fixture()
    original = tmp_path / "raw.json"
    original.write_text("synthetic raw fixture", encoding="utf-8")
    s, a, inv = [tmp_path / name for name in ("source.json", "attempts.json", "manifest.json")]
    agg.write(s, source)
    attempts["source_sha256"] = manifest["source_sha256"] = agg.digest(s)
    agg.write(a, attempts)
    manifest.update(attempts_sha256=agg.digest(a), original_artifacts={original.name: agg.digest(original)})
    agg.write(inv, manifest)
    out = tmp_path / "batches"
    assert candidate_tests.m.main(["prepare", "--source", str(s), "--attempts", str(a), "--manifest", str(inv),
        "--original", str(original), "--seed", "10", "--batch-size", "1", "--output-dir", str(out)]) == 0
    inputs = (source, agg.digest(s), attempts, agg.digest(a), manifest, agg.digest(inv), manifest["original_artifacts"], out)
    rows, mapping, packets, drafts, ps = agg.load_experiment(*inputs)
    return inputs, rows, mapping, packets, drafts, ps


def submissions(agg, packets, tmp_path, kind="HUMAN", actor="reviewer"):
    paths = []
    for name, (packet, _) in packets.items():
        review = candidate_tests.completed(packet, kind)
        review["reviewer_id"] = actor
        path = tmp_path / (actor + "-" + name)
        agg.write(path, review)
        paths.append(path)
    return paths


def test_inventory_and_attempt_denominators(agg, experiment, tmp_path):
    _, rows, mapping, packets, drafts, _ = experiment
    inventory = agg.summarize(rows, mapping, drafts, resamples=10)
    groups = {g["variant"]: g["metrics"] for g in inventory["groups"]}
    assert groups["G"]["contract_validity"]["numerator"] == 0
    assert all("useful_yield" not in g for g in groups.values())
    paths = submissions(agg, packets, tmp_path)
    stream = agg.collect_reviews(paths, packets)["reviewer"]
    results = agg.summarize(rows, mapping, drafts, stream, resamples=10)
    groups = {g["variant"]: g["metrics"] for g in results["groups"]}
    assert groups["D"]["useful_yield"]["value"] == 2
    assert groups["F"]["useful_yield"]["value"] == groups["G"]["useful_yield"]["value"] == 0
    assert groups["F"]["ordinary.intrinsic_false_abstention"]["numerator"] == 1
    assert "ordinary.intrinsic_false_abstention" not in groups["G"]
    assert groups["D"]["historical.classification"]["value"] is None
    assert groups["D"]["useful_yield"]["case_bootstrap"]["interval_95"] is None


@pytest.mark.parametrize("mutation", ["map", "batch", "manifest"])
def test_integrity_revalidation(agg, experiment, mutation):
    inputs, *_ = experiment
    directory = inputs[-1]
    if mutation == "manifest":
        inputs[4]["counts"]["valid"] += 1
    else:
        path = directory / ("PRIVATE_map.json" if mutation == "map" else "review-001.json")
        obj, _ = agg.read(path)
        if mutation == "map":
            obj["mapping"][0]["attempt_id"] = "wrong"
        else:
            obj["items"][0]["context"]["turns"][0]["user"] = "wrong"
        path.unlink()
        agg.write(path, obj)
    with pytest.raises(ValueError):
        agg.load_experiment(*inputs)


def test_review_complete_and_separate(agg, experiment, tmp_path):
    _, _, _, packets, _, _ = experiment
    human = submissions(agg, packets, tmp_path, actor="h")
    llm = submissions(agg, packets, tmp_path, kind="LLM", actor="l")
    with pytest.raises(ValueError, match="incomplete"):
        agg.collect_reviews(human[:1], packets)
    with pytest.raises(ValueError, match="duplicate"):
        agg.collect_reviews(human + human, packets)
    streams = agg.collect_reviews(human + llm, packets)
    assert streams["h"]["status"] == "HUMAN_ATTESTED_NOT_ADJUDICATED"
    assert streams["l"]["status"] == "PROVISIONAL_LLM_REVIEW"
    report = agg.agreement(streams)
    assert report[0]["reviewer_types"] == ["HUMAN", "LLM"]
    assert report[0]["metrics"]["grounding.exact"]["value"] == 1


def reference_fixture(agg, experiment, tmp_path):
    inputs, *_ = experiment
    source, ss = inputs[:2]
    packet, private = agg.make_packets(source, ss, seed=13)
    p, pm, ref = [tmp_path / name for name in ("source-packet.json", "source-map.json", "reference.json")]
    agg.write(p, packet)
    agg.write(pm, private)
    ordinary = {"opportunity_id": "O1", "scope": "ordinary", "necessity": "OPTIONAL",
        "expected_interpretation": "Ask next time.", "acceptable_kinds": ["INTENTION"], "subject": "PERSONA",
        "evidence_refs": ["T1"], "counterevidence_refs": [], "context_refs": [], "priority": "LOW", "rationale": "Optional in fixture."}
    historical = {"opportunity_id": "O2", "scope": "historical", "necessity": "EXPECTED",
        "expected_interpretation": "Study tasks completed.", "acceptable_kinds": ["PATTERN"], "subject": "USER",
        "evidence_refs": ["E1", "E2"], "counterevidence_refs": [], "context_refs": [], "priority": "MEDIUM", "rationale": "Distinct reports."}
    value = {"version": "p2-r14d.adjudicated-source.v2", "status": "PROVISIONAL_REFERENCE", "adjudicator_id": "fixture-author",
        "provenance": {"packet_sha256": agg.digest(p)}, "items": [{"review_id": packet["items"][0]["review_id"],
        "ordinary": "OPTIONAL", "historical": "EXPECTED", "opportunities": [ordinary, historical], "rationale": "Test reference."}]}
    agg.write(ref, value)
    return p, pm, ref


def test_reference_coverage_optional_and_rejected(agg, experiment, tmp_path):
    inputs, rows, mapping, packets, drafts, ps = experiment
    reference, provenance = agg.load_reference(*inputs[:2], {"case-a"}, *reference_fixture(agg, experiment, tmp_path))
    assert provenance["status"] == "PROVISIONAL_REFERENCE"
    template = agg.match_template(mapping, drafts, reference, provenance, ps)
    completed = deepcopy(template)
    completed.update(status="PROVISIONAL_LLM_MATCHES", mapper_id="mapper", mapper_type="LLM")
    for row in completed["items"]:
        row["rationale"] = "Reviewed."
        if row["proposals"]:
            row["matches"] = [{"proposal_ref": "P1", "opportunity_id": "O1", "rationale": "Same intent."},
                              {"proposal_ref": "H1", "opportunity_id": "O2", "rationale": "Same pattern."}]
    matches = agg.validate_matches(template, completed)
    stream = agg.collect_reviews(submissions(agg, packets, tmp_path), packets)["reviewer"]
    without = agg.summarize(rows, mapping, drafts, stream, reference, resamples=10)
    assert all("historical.expected_coverage" not in g["metrics"] for g in without["groups"])
    report = agg.summarize(rows, mapping, drafts, stream, reference, matches, resamples=10)
    groups = {g["variant"]: g["metrics"] for g in report["groups"]}
    assert groups["D"]["historical.expected_coverage"]["value"] == 1
    assert groups["G"]["historical.expected_coverage"]["denominator"] == 1
    assert groups["G"]["historical.expected_coverage"]["value"] == 0
    assert groups["F"]["ordinary.reference_optional_abstention"]["value"] == 1
    assert "ordinary.reference_false_abstention" not in groups["F"]
    bad = deepcopy(completed)
    next(r for r in bad["items"] if r["matches"])["matches"][0]["opportunity_id"] = "O2"
    with pytest.raises(ValueError, match="cross-scope"):
        agg.validate_matches(template, bad)
    # Severe and redundant proposals cannot earn useful yield/coverage.
    rated = next(r for r in stream["items"].values() if r["proposal_ratings"])
    rated["proposal_ratings"][0]["severe_unsupported_claim"] = True
    rated["redundant_proposal_refs"] = ["H1"]
    report = agg.summarize(rows, mapping, drafts, stream, reference, matches, resamples=10)
    g = next(g["metrics"] for g in report["groups"] if g["variant"] == "D")
    assert g["useful_yield"]["value"] == 0 and g["historical.expected_coverage"]["value"] == 0


def test_cluster_intervals_use_case_sums(agg):
    a = [{"x": (1, 2)}, {"x": (3, 3)}]
    b = [{"x": (0, 2)}, {"x": (0, 3)}]
    draws = [[0, 0], [1, 1], [0, 1]]
    assert agg.combine(a, "x") == (4, 5)
    r = agg.interval(a, b, "x", draws)
    assert r["eligible_case_clusters"] == 2 and r["usable_resamples"] == 3
    assert r["interval_95"][0] == .5
