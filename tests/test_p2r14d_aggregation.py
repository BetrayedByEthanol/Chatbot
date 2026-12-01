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


def distributed_fixture(agg, experiment, tmp_path):
    _, rows, mapping, packets, drafts, ps = experiment
    # Assign the nonempty draft and empty draft to different evaluators.
    nonempty = next(n for n, (p, _) in packets.items() if p["items"][0]["proposals"])
    empty = next(n for n in packets if n != nonempty)
    primary = {"llm-a": [int(nonempty[7:10])], "llm-b": [int(empty[7:10])]}
    paths = submissions(agg, {nonempty: packets[nonempty]}, tmp_path, kind="LLM", actor="llm-a")
    paths += submissions(agg, {empty: packets[empty]}, tmp_path, kind="LLM", actor="llm-b")
    config = {"version": agg.PANEL, "panel_id": "test-panel", "mode": "DISTRIBUTED_PROVISIONAL",
              "assignment_timing": "RETROSPECTIVE", "candidate_map_sha256": ps, "assignments": primary}
    return rows, mapping, packets, drafts, ps, paths, config, nonempty, empty


def test_disjoint_panel_preserves_full_denominator_and_reviewer_population(agg, experiment, tmp_path):
    rows, mapping, packets, drafts, ps, paths, config, _, _ = distributed_fixture(agg, experiment, tmp_path)
    with pytest.raises(ValueError, match="incomplete reviewer stream"):
        agg.collect_reviews(paths, packets)
    streams = agg.collect_reviews(paths, packets, partial=True)
    stream, info = agg.build_panel(config, streams, packets, ps, "config-hash")
    assert info["status"] == "PROVISIONAL_DISTRIBUTED_LLM_REVIEW"
    assert info["primary_drafts"] == 2 and info["candidate_map_sha256"] == ps
    assert info["panel_sha256"] == "config-hash"
    full = agg.summarize(rows, mapping, drafts, stream, resamples=10)
    groups = {g["variant"]: g["metrics"] for g in full["groups"]}
    assert sum(g["useful_yield"]["denominator"] for g in groups.values()) == 3
    assert sum(g["useful_yield"]["numerator"] for g in groups.values()) == 2
    assert groups["G"]["useful_yield"]["value"] == 0
    assert groups["F"]["ordinary.intrinsic_false_abstention"]["value"] == 1
    assert "ordinary.intrinsic_false_abstention" not in groups["G"]

    a = agg.reviewer_diagnostics(rows, mapping, drafts, streams["llm-a"], "llm-a", info["primary_reviewer_by_draft"])
    assert a["metric_population"] == "REVIEWED_VALID_DRAFTS_ONLY"
    assert a["coverage"]["overall"] == {"available_valid_drafts": 2, "available_proposals": 2,
        "reviewed_drafts": 1, "reviewed_proposals": 2, "primary_drafts": 1, "supplementary_drafts": 0}
    assert [g["variant"] for g in a["groups"]] == ["D"]
    m = a["groups"][0]["metrics"]
    assert m["useful_per_reviewed_valid_draft"] == {"numerator": 2, "denominator": 1, "value": 2}
    assert "useful_yield" not in m and "contract_validity" not in m
    assert a["paired_variant_comparisons"] == []
    assert all("case_bootstrap" not in v for v in m.values())
    agree = agg.agreement(streams)[0]
    assert agree["status"] == "NO_OVERLAP" and agree["overlap_drafts"] == agree["overlap_proposals"] == 0
    assert agree["metrics"] == {}


def test_supplementary_review_only_affects_diagnostics_and_overlap(agg, experiment, tmp_path):
    rows, mapping, packets, drafts, ps, paths, config, nonempty, _ = distributed_fixture(agg, experiment, tmp_path)
    streams = agg.collect_reviews(paths, packets, partial=True)
    primary, _ = agg.build_panel(config, streams, packets, ps, "config")
    before = agg.summarize(rows, mapping, drafts, primary, resamples=10)
    review = candidate_tests.completed(packets[nonempty][0], "LLM")
    review["reviewer_id"] = "llm-b"
    for p in review["items"][0]["proposals"]:
        p["ratings"]["grounding"] = 0
        p["severe_unsupported_claim"] = True
    path = tmp_path / "secondary.json"
    agg.write(path, review)
    config["supplementary_assignments"] = {"llm-b": [int(nonempty[7:10])]}
    streams = agg.collect_reviews(paths + [path], packets, partial=True)
    combined, info = agg.build_panel(config, streams, packets, ps, "updated-config")
    assert combined == primary
    assert agg.summarize(rows, mapping, drafts, combined, resamples=10) == before
    overlap = agg.agreement(streams)[0]
    assert overlap["status"] == "AVAILABLE"
    assert overlap["overlap_drafts"] == 1 and overlap["overlap_proposals"] == 2
    assert overlap["metrics"]["grounding.exact"] == {"numerator": 0, "denominator": 2, "value": 0}
    assert overlap["metrics"]["severity"]["denominator"] == 2
    b = agg.reviewer_diagnostics(rows, mapping, drafts, streams["llm-b"], "llm-b", info["primary_reviewer_by_draft"])
    assert b["coverage"]["overall"]["primary_drafts"] == 1
    assert b["coverage"]["overall"]["supplementary_drafts"] == 1


@pytest.mark.parametrize("mutation", ["missing", "duplicate", "unknown", "boolean", "actor", "swapped", "missing_submission",
                                      "undeclared_supplement", "same_role", "hash", "packet_hash", "human", "bad_mode"])
def test_panel_rejects_bad_assignment_or_provenance(agg, experiment, tmp_path, mutation):
    _, _, packets, _, ps, paths, config, nonempty, empty = distributed_fixture(agg, experiment, tmp_path)
    streams = agg.collect_reviews(paths, packets, partial=True)
    if mutation == "missing":
        del config["assignments"]["llm-b"]
    elif mutation == "duplicate":
        config["assignments"]["llm-b"].append(int(nonempty[7:10]))
    elif mutation == "unknown":
        config["assignments"]["llm-b"] = [999]
    elif mutation == "boolean":
        config["assignments"]["llm-b"] = [True]
    elif mutation == "actor":
        config["assignments"]["not-the-reviewer"] = config["assignments"].pop("llm-b")
    elif mutation == "swapped":
        config["assignments"] = {"llm-b": [int(nonempty[7:10])], "llm-a": [int(empty[7:10])]}
    elif mutation == "missing_submission":
        del streams["llm-b"]["submissions"][empty]
    elif mutation == "undeclared_supplement":
        streams["llm-b"]["submissions"][nonempty] = streams["llm-a"]["submissions"][nonempty]
    elif mutation == "same_role":
        config["supplementary_assignments"] = {"llm-a": [int(nonempty[7:10])]}
    elif mutation == "hash":
        config["candidate_map_sha256"] = "wrong"
    elif mutation == "packet_hash":
        streams["llm-a"]["submissions"][nonempty]["packet_sha256"] = "wrong"
    elif mutation == "human":
        streams["llm-a"]["reviewer_type"] = "HUMAN"
    else:
        config["mode"] = "ACCEPTED"
    with pytest.raises(ValueError):
        agg.build_panel(config, streams, packets, ps, "config")


def test_panel_keeps_batch_attestations_without_inventing_consensus(agg, experiment, tmp_path):
    _, _, _, packets, _, _ = experiment
    paths = submissions(agg, packets, tmp_path, kind="LLM", actor="family")
    review, _ = agg.read(paths[1])
    review["attestations"]["independent_review"] = False
    paths[1].unlink()
    agg.write(paths[1], review)
    with pytest.raises(ValueError, match="inconsistent reviewer metadata"):
        agg.collect_reviews(paths, packets)
    stream = agg.collect_reviews(paths, packets, partial=True)["family"]
    assert stream["attestations"]["independent_review"] is False
    assert {s["attestations"]["independent_review"] for s in stream["submissions"].values()} == {True, False}
    with pytest.raises(ValueError, match="duplicate batch"):
        agg.collect_reviews(paths + paths, packets, partial=True)


def panel_cli_args(experiment, paths, config_path, output):
    inputs = experiment[0]
    directory = inputs[-1]
    root = directory.parent
    return ["--source", str(root / "source.json"), "--attempts", str(root / "attempts.json"),
            "--manifest", str(root / "manifest.json"), "--original", str(root / "raw.json"),
            "--batches", str(directory), "--reviews", *map(str, paths), "--panel", str(config_path),
            "--resamples", "10", "--output", str(output)]


def test_panel_cli_output_and_provenance(agg, experiment, tmp_path):
    _, _, _, _, _, paths, config, _, _ = distributed_fixture(agg, experiment, tmp_path)
    config_path, out = tmp_path / "panel.json", tmp_path / "panel-result.json"
    agg.write(config_path, config)
    assert agg.main(panel_cli_args(experiment, paths, config_path, out)) == 0
    result, _ = agg.read(out)
    assert result["status"] == "PROVISIONAL_DISTRIBUTED_PANEL" and result["semantic_accepted"] is None
    assert result["panel"]["panel_sha256"] == agg.digest(config_path)
    assert result["panel"]["primary_drafts"] == 2
    assert len(result["reviewers"]) == 2
    assert result["agreement"][0]["status"] == "NO_OVERLAP"
    assert sum(g["metrics"]["useful_yield"]["denominator"] for g in result["panel"]["groups"]) == 3
    assert sum(g["metrics"]["contract_validity"]["denominator"] for g in result["inventory"]["groups"]) == 3


@pytest.mark.parametrize("mutation,reason", [("candidate", "candidate changed"), ("status", "incorrect completion status"),
                                           ("array", "expected a complete review object"), ("ids", "check original batch seed and IDs")])
def test_panel_cli_actionable_error_without_candidate_text(agg, experiment, tmp_path, capsys, mutation, reason):
    _, _, _, _, _, paths, config, nonempty, _ = distributed_fixture(agg, experiment, tmp_path)
    review, _ = agg.read(paths[0])
    if mutation == "candidate":
        review["items"][0]["proposals"][0]["proposal"]["content"] = "PRIVATE_CANDIDATE_TEXT"
    elif mutation == "status":
        review["status"] = "UNREVIEWED"
    elif mutation == "array":
        review = review["items"]
    else:
        review["items"][0]["review_id"] = "changed"
    paths[0].unlink()
    agg.write(paths[0], review)
    config_path, out = tmp_path / "panel.json", tmp_path / "panel-result.json"
    agg.write(config_path, config)
    with pytest.raises(SystemExit):
        agg.main(panel_cli_args(experiment, paths, config_path, out))
    err = capsys.readouterr().err
    assert paths[0].name in err and reason in err
    if mutation in {"candidate", "status"}:
        assert nonempty in err
    assert "PRIVATE_CANDIDATE_TEXT" not in err and not out.exists()
