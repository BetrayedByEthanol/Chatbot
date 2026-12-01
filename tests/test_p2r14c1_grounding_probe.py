"""Focused synthetic probe: exact matched wire, one call, review-compatible export."""
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


@pytest.fixture
def probe(monkeypatch):
    pytest.importorskip("psycopg")
    monkeypatch.syspath_prepend(str(SCRIPTS))
    spec = importlib.util.spec_from_file_location("r14c1_probe_test", SCRIPTS / "run_cognitive_grounding_probe.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def source():
    return {"version": "p2-r14d.source-cases.v1", "synthetic": True,
            "cases": [{"id": "TST", "turns": [
                {"ref": "T1", "user": "I finished chapter one.", "assistant": "Good.",
                 "source_eligible": True},
                {"ref": "T2", "user": None, "assistant": None, "source_eligible": False},
                {"ref": "T3", "user": "Next time ask how the course went.",
                 "assistant": "Sure.", "source_eligible": True}],
                "episodes": [
                    {"ref": "E1", "date": "2026-10-01", "topic": "study", "quote": "I studied on Monday."},
                    {"ref": "E2", "date": "2026-10-02", "topic": "study", "quote": "I studied on Tuesday."}]}]}


def fake_gateway(raw, calls):
    class Gateway:
        def __init__(self, *, model, base_url, timeout_seconds, request_observer, response_observer):
            self.model = model
            self.observe = request_observer
            self.response = response_observer

        def generate_structured(self, messages, *, schema, max_tokens):
            payload = {"model": self.model, "messages": [
                {"role": m.role, "content": m.content} for m in messages],
                "format": schema, "options": {"num_predict": max_tokens}}
            calls.append(payload)
            self.observe(payload)
            text = json.dumps(raw)
            self.response(text, True)
            return SimpleNamespace(text=text, model_id=self.model)

    return Gateway


def test_matched_requests_and_valid_canonical_export(probe, source, tmp_path):
    selected = probe.select_source(source, ["TST"])
    case = selected["cases"][0]
    work, requests = probe.matched_requests(case, probe.VARIANTS)
    calls = []
    raw = {"proposals": [{"kind": "OBSERVATION", "subject": "USER",
                          "content": "The user reports completing chapter one.",
                          "evidence_ref": "T1-S1", "confidence": 0.9}],
           "patterns": [{"topic": "study", "hypothesis": "Two reported days of study",
                         "supporting_episode_ids": ["E1", "E2"]}]}
    rows, diagnostics = [], []
    for arm in probe.VARIANTS:
        arm_raw = raw if arm != "K" else {**raw, "patterns": [{
            "topic": "study", "hypothesis": "Two reported days of study",
            "episode_roles": {"E1": "SUPPORT", "E2": "SUPPORT"}}]}
        row, report = probe.run_attempt(case, work, requests[arm], "fixture", arm, 1,
                                        "http://localhost:11434", 25,
                                        gateway_factory=fake_gateway(arm_raw, calls))
        assert row["status"] == "VALID"
        assert row["proposals"][0]["source_ref"] == "T1"
        assert row["proposals"][0]["evidence_quote"] == "I finished chapter one."
        assert row["proposals"][0]["confidence"] == 0.9
        assert row["patterns"][0]["supporting_refs"] == ["E1", "E2"]
        assert row["patterns"][0]["counter_refs"] == []
        assert report["calls"] == 1
        rows.append(row)
        diagnostics.append(report)
    assert len(calls) == 5 and calls[0]["format"] == calls[1]["format"]
    assert calls[4]["messages"][1:] == calls[3]["messages"][1:]
    assert calls[4]["format"]["$defs"]["CognitiveProposal"] == calls[3]["format"]["$defs"]["CognitiveProposal"]
    assert calls[4]["format"]["$defs"]["PatternProposal"] != calls[3]["format"]["$defs"]["PatternProposal"]
    assert json.dumps(calls[3]["format"]) == json.dumps(calls[2]["format"])
    assert calls[3]["messages"][1:] == calls[2]["messages"][1:]
    assert calls[2]["format"] != calls[1]["format"]
    assert calls[0]["messages"][1:] == calls[1]["messages"][1:]
    assert diagnostics[0]["evidence_sha256"] == diagnostics[1]["evidence_sha256"]
    assert len({d["system_sha256"] for d in diagnostics}) == 5
    assert diagnostics[4]["evidence_sha256"] == diagnostics[3]["evidence_sha256"]
    assert diagnostics[3]["evidence_sha256"] == diagnostics[2]["evidence_sha256"]
    assert diagnostics[3]["ordered_schema_sha256"] == diagnostics[2]["ordered_schema_sha256"]
    assert len({d["source_context_sha256"] for d in diagnostics}) == 1
    assert diagnostics[2]["evidence_sha256"] != diagnostics[1]["evidence_sha256"]
    assert diagnostics[2]["ordered_schema_sha256"] != diagnostics[1]["ordered_schema_sha256"]

    output = tmp_path / "probe"
    counts = probe.export(output, json.dumps(source).encode(), selected, rows,
                          {"experiment_id": "test", "attempts": diagnostics},
                          ["fixture"], 1, 123, 1, variants=probe.VARIANTS)
    assert counts == {"attempts": 5, "valid": 5, "rejected": 0,
                      "ordinary_proposals": 5, "historical_patterns": 5}
    # Reuse the actual aggregator's inventory and batch reconstruction.
    import aggregate_cognitive_reviews as agg
    src, ss = agg.read(output / "normalized-source.json")
    attempts, ats = agg.read(output / "normalized-attempts.json")
    manifest, ms = agg.read(output / "inventory.json")
    originals = {name: agg.digest(output / name) for name in ("original-source.json", "probe-report.json")}
    loaded, mapping, packets, drafts, _ = agg.load_experiment(
        src, ss, attempts, ats, manifest, ms, originals, output / "batches")
    assert len(loaded) == len(mapping) == len(drafts) == len(packets) == 5
    assert manifest["variants"] == list(probe.VARIANTS)
    assert all(packet["status"] == "UNREVIEWED" and len(packet["items"]) == 1
               for packet, _ in packets.values())
    for packet, _ in packets.values():
        serialized = json.dumps(packet)
        assert "fixture" not in serialized
        assert all(p["severe_unsupported_claim"] is None for p in packet["items"][0]["proposals"])
    with pytest.raises(FileExistsError):
        probe.export(output, b"{}", selected, rows, {"experiment_id": "test"},
                     ["fixture"], 1, 123, 1)


@pytest.mark.parametrize("ref,expected", [("E1", "UNKNOWN_SPAN"), ("T2-S1", "UNKNOWN_SPAN")])
@pytest.mark.parametrize("variant", ["H", "I"])
def test_probe_retains_rejected_attempt_without_empty_review(probe, source, ref, expected, variant):
    case = source["cases"][0]
    work, requests = probe.matched_requests(case)
    raw = {"proposals": [{"kind": "OBSERVATION", "subject": "USER", "content": "Claim",
                          "evidence_ref": ref, "confidence": 0.8}]}
    calls = []
    row, diagnostic = probe.run_attempt(case, work, requests[variant], "fixture", variant, 1,
                                        "http://localhost:11434", 25,
                                        gateway_factory=fake_gateway(raw, calls))
    assert row["status"] == "REJECTED" and row["failure_code"] == expected
    assert "proposals" not in row and "patterns" not in row
    assert diagnostic["calls"] == len(calls) == 1


def test_probe_preserves_legitimate_abstention(probe, source):
    case = source["cases"][0]
    work, requests = probe.matched_requests(case)
    row, diagnostic = probe.run_attempt(case, work, requests["H"], "fixture", "H", 1,
                                        "http://localhost:11434", 25,
                                        gateway_factory=fake_gateway({"proposals": []}, []))
    assert row["status"] == "VALID" and row["proposals"] == row["patterns"] == []
    assert diagnostic["calls"] == 1


@pytest.mark.parametrize("mutation", ["not_synthetic", "unknown_case", "duplicate_case", "alias", "unredacted"])
def test_probe_rejects_bad_source(probe, source, mutation):
    ids = ["TST"]
    if mutation == "not_synthetic":
        source["synthetic"] = False
    elif mutation == "unknown_case":
        ids = ["other"]
    elif mutation == "duplicate_case":
        ids = ["TST", "TST"]
    elif mutation == "alias":
        source["cases"][0]["turns"][0]["ref"] = "T9"
    else:
        source["cases"][0]["turns"][1]["user"] = "withdrawn"
    with pytest.raises(ValueError):
        probe.select_source(source, ids)


@pytest.mark.parametrize("variants", [("G","H"),("G","H","I"),("H","I"),("H","I","J"),("I","J"),("J","K")])
def test_probe_crosses_model_position_and_first_arm(probe, variants):
    from collections import Counter
    models=("m1","m2")
    cycle=len(models)*len(variants)
    counts=Counter()
    for block in range(cycle):
        order=probe.ordered_block(models,variants,block)
        assert len(order)==len(models)
        assert {m for m,_ in order}==set(models)
        for position,(model,arms) in enumerate(order):
            assert len(arms)==len(variants) and set(arms)==set(variants)
            counts[model,position,arms[0]]+=1
    assert len(counts)==len(models)*len(models)*len(variants)
    assert set(counts.values())=={1}
    # A model's first arm must not be a constant as in the v1 scheduler.
    assert {arms[0] for block in range(cycle)
            for model,arms in probe.ordered_block(models,variants,block) if model=="m1"}==set(variants)


@pytest.mark.parametrize("variants", [("G","H","I"),("H","I","J")])
def test_probe_three_arms_reverses_cyclic_order(probe, variants):
    from itertools import permutations
    models=("m1","m2")
    sequences={model:set() for model in models}
    for block in range(2*len(models)*len(variants)):
        for model,arms in probe.ordered_block(models,variants,block):
            sequences[model].add(arms)
    assert all(orders==set(permutations(variants)) for orders in sequences.values())


def test_probe_i_persona_followup_exports_canonical_content(probe, source):
    case=source["cases"][0]
    work,requests=probe.matched_requests(case,("H","I"))
    assert set(requests)=={"H","I"}
    raw={"proposals":[{"kind":"INTENTION","subject":"PERSONA",
                       "evidence_ref":"T3-S1","persona_followup":"Ask about the course next time.",
                       "confidence":0.9,"trigger_text":"discussion of the course","expiry_days":7}]}
    row,diag=probe.run_attempt(case,work,requests["I"],"fixture","I",1,
                               "http://localhost:11434",25,gateway_factory=fake_gateway(raw,[]))
    assert row["status"]=="VALID" and diag["calls"]==1
    p=row["proposals"][0]
    assert p["content"]==raw["proposals"][0]["persona_followup"]
    assert p["source_ref"]=="T3" and p["trigger_text"]=="discussion of the course"
    assert "persona_followup" not in p
    assert p["evidence_quote"]=="Next time ask how the course went."


def test_probe_j_preserves_default_and_only_exports_requested_arms(probe, source):
    case=source["cases"][0]
    _,defaults=probe.matched_requests(case)
    assert tuple(defaults)==("G","H","I")
    _,selected=probe.matched_requests(case,("H","J"))
    assert tuple(selected)==("H","J")
    assert selected["H"]==defaults["H"]


@pytest.mark.parametrize("raw", [
    {"proposals":[]},
    {"proposals":[], "patterns":[{"topic":"study",
        "hypothesis":"Two reported days of study",
        "supporting_episode_ids":["E1","E2"]}]},
    {"proposals":[{"kind":"INTENTION","subject":"PERSONA",
        "evidence_ref":"T3-S1","persona_followup":"Ask about the course next time.",
        "confidence":0.9,"trigger_text":"discussion of the course","expiry_days":7}]},
])
def test_probe_j_abstention_history_and_followup_export(probe, source, raw):
    case=source["cases"][0]
    work,requests=probe.matched_requests(case,("I","J"))
    results=[]
    for arm in ("I","J"):
        row,diagnostic=probe.run_attempt(case,work,requests[arm],"fixture",arm,1,
                                         "http://localhost:11434",25,
                                         gateway_factory=fake_gateway(raw,[]))
        assert row["status"]=="VALID" and diagnostic["calls"]==1
        results.append((row["proposals"],row["patterns"]))
    assert results[0]==results[1]


def test_probe_k_no_history_is_exact_j_control(probe, source):
    case=source["cases"][0]
    case["episodes"]=[]
    _,requests=probe.matched_requests(case,("J","K"))
    assert requests["J"].messages==requests["K"].messages
    assert json.dumps(requests["J"].schema)==json.dumps(requests["K"].schema)
    assert requests["K"].schema["properties"]["patterns"]["maxItems"]==0


def test_probe_k_rejects_incomplete_roles_without_salvage(probe, source):
    case=source["cases"][0]
    work,requests=probe.matched_requests(case,("J","K"))
    raw={"proposals":[], "patterns":[{"topic":"study","hypothesis":"Two reported days",
                                     "episode_roles":{"E1":"SUPPORT"}}]}
    row,diag=probe.run_attempt(case,work,requests["K"],"fixture","K",1,
                               "http://localhost:11434",25,gateway_factory=fake_gateway(raw,[]))
    assert row["status"]=="REJECTED" and row["failure_code"]=="INVALID_PATTERN_ROLES"
    assert "patterns" not in row and "proposals" not in row and diag["calls"]==1
