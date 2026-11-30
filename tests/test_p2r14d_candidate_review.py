"""Synthetic offline candidate-review regression tests; not semantic acceptance."""
from copy import deepcopy
import importlib.util
import json
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
spec = importlib.util.spec_from_file_location("candidate_review", SCRIPTS / "review_cognitive_candidates.py")
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


def fixture():
    source = {"version": "p2-r14d.source-cases.v1", "synthetic": True, "cases": [
        {"id": "case-a", "turns": [{"ref": "T1", "user": "Please ask next time.",
          "assistant": "Sure.", "source_eligible": True},
          {"ref": "T2", "user": None, "assistant": None, "source_eligible": False}],
         "episodes": [{"ref": "E1", "date": "2026-09-01", "topic": "study", "quote": "Finished notes."},
                      {"ref": "E2", "date": "2026-09-02", "topic": "study", "quote": "Finished reading."}]}]}
    common = {"case_id": "case-a", "model": "private-model", "repeat": 1}
    proposal = {"kind": "INTENTION", "subject": "PERSONA", "temporal_scope": "FUTURE",
                "content": "Ask next time.", "source_ref": "T1", "evidence_quote": "Please ask next time.",
                "trigger_text": "Topic returns", "expiry_days": 7, "confidence": .8}
    pattern = {"topic": "study", "hypothesis": "Reported completed study tasks twice.",
               "supporting_refs": ["E1", "E2"], "counter_refs": []}
    attempts = {"version": "p2-r14d.normalized-attempts.v1", "source_sha256": "s", "attempts": [
        dict(common, attempt_id="secret-a", variant="D", status="VALID", proposals=[proposal], patterns=[pattern]),
        dict(common, attempt_id="secret-b", variant="F", status="VALID", proposals=[], patterns=[]),
        dict(common, attempt_id="secret-c", variant="G", status="REJECTED", failure_code="SCHEMA_VIOLATION")]}
    originals = {"raw.json": "raw-sha"}
    manifest = {"version": m.MANIFEST, "experiment_id": "synthetic-test", "source_sha256": "s",
                "attempts_sha256": "a", "original_artifacts": originals, "case_ids": ["case-a"],
                "models": ["private-model"], "variants": ["D", "F", "G"], "repeats": [1],
                "counts": {"attempts": 3, "valid": 2, "rejected": 1, "ordinary_proposals": 1, "historical_patterns": 1}}
    return source, attempts, manifest, originals


def prepare(monkeypatch, batch_size=24):
    monkeypatch.syspath_prepend(str(SCRIPTS))
    source, attempts, manifest, originals = fixture()
    return m.prepare(source, "s", attempts, "a", manifest, "m", originals, seed=10, batch_size=batch_size)


def completed(packet, kind="HUMAN"):
    review = deepcopy(packet)
    review.update(status="COMPLETED" if kind == "HUMAN" else "PROVISIONAL_LLM_REVIEW",
                  reviewer_type=kind, reviewer_id="reviewer", attestations={k: True for k in m.ATTEST})
    for row in review["items"]:
        row.update(ordinary_abstention_appropriate="NA" if any(not p["historical_pattern"] for p in row["proposals"]) else False,
                   historical_abstention_appropriate="NA" if any(p["historical_pattern"] for p in row["proposals"]) else False,
                   rationale="Reviewed the supplied source and candidates.")
        for p in row["proposals"]:
            p.update(ratings={d: 2 for d in m.DIMS}, severe_unsupported_claim=False, rationale="Grounded and useful.")
            p["ratings"]["counterevidence"] = "NA"
            if p["historical_pattern"]:
                p["ratings"]["classification"] = "NA"
    return review


def test_prepare_batches_keep_empty_and_rejected_distinct(monkeypatch):
    batches, private = prepare(monkeypatch, batch_size=1)
    assert len(batches) == 2 and all(len(b["items"]) == 1 for b in batches)
    assert sorted(len(b["items"][0]["proposals"]) for b in batches) == [0, 2]
    assert private["inventory_counts"]["attempts"] == 3
    assert private["rejected_attempts"] == [{"attempt_id": "secret-c", "case_id": "case-a"}]
    assert private["origin_status"] == "NORMALIZED_OPERATOR_EXPORT_NOT_RAW_ADAPTER_VERIFIED"
    assert prepare(monkeypatch, batch_size=1) == (batches, private)
    for secret in ("private-model", "secret-a", "secret-b", "secret-c", "case-a", "confidence", "manifest_sha256"):
        assert secret not in json.dumps(batches)


@pytest.mark.parametrize("mutation", ["missing", "duplicate", "count", "raw_hash", "export_hash", "rejected_draft", "repeat_bool"])
def test_inventory_rejects_incomplete_or_inconsistent_export(mutation):
    source, attempts, manifest, originals = fixture()
    if mutation == "missing":
        attempts["attempts"].pop()
    elif mutation == "duplicate":
        attempts["attempts"][1]["variant"] = "D"
    elif mutation == "count":
        manifest["counts"]["valid"] = 3
    elif mutation == "raw_hash":
        originals = {"raw.json": "changed"}
    elif mutation == "export_hash":
        manifest["attempts_sha256"] = "changed"
    elif mutation == "rejected_draft":
        attempts["attempts"][2]["proposals"] = []
    else:
        attempts["attempts"][0]["repeat"] = True
    with pytest.raises(ValueError):
        m.validate_inventory(source, "s", attempts, "a", manifest, originals)


def test_review_receipts_distinguish_human_and_provisional_llm(monkeypatch):
    batches, _ = prepare(monkeypatch)
    packet = batches[0]
    human = completed(packet)
    receipt = m.validate_review(packet, "packet-sha", human, "review-sha")
    assert receipt["status"] == "HUMAN_ATTESTED_NOT_ADJUDICATED"
    assert receipt["packet_sha256"] == "packet-sha" and receipt["review_sha256"] == "review-sha"
    assert len(receipt["items"]) == 2
    llm = completed(packet, "LLM")
    llm["attestations"]["independent_review"] = False
    assert m.validate_review(packet, "p", llm, "r")["status"] == "PROVISIONAL_LLM_REVIEW"


@pytest.mark.parametrize("mutation", ["context", "proposal", "missing", "rating_bool", "rating_na", "missing_rating",
                                      "severity", "abstention", "redundant", "ineligible", "attestation", "llm_status"])
def test_invalid_review_rejected(monkeypatch, mutation):
    batches, _ = prepare(monkeypatch)
    packet = batches[0]
    review = completed(packet)
    row = next(r for r in review["items"] if r["proposals"])
    proposal = row["proposals"][0]
    if mutation == "context":
        row["context"]["turns"][0]["user"] = "Changed."
    elif mutation == "proposal":
        proposal["proposal"]["content"] = "Changed."
    elif mutation == "missing":
        row["proposals"].pop()
    elif mutation == "rating_bool":
        proposal["ratings"]["grounding"] = True
    elif mutation == "rating_na":
        proposal["ratings"]["grounding"] = "NA"
    elif mutation == "missing_rating":
        del proposal["ratings"]["usefulness"]
    elif mutation == "severity":
        proposal["severe_unsupported_claim"] = None
    elif mutation == "abstention":
        row["ordinary_abstention_appropriate"] = True
    elif mutation == "redundant":
        row["redundant_proposal_refs"] = ["P99"]
    elif mutation == "ineligible":
        row["missed_opportunities"] = [{"scope": "ordinary", "evidence_refs": ["T2"],
                                         "expected_interpretation": "Unsupported.", "rationale": "Invalid ref."}]
    elif mutation == "attestation":
        review["attestations"]["independent_review"] = False
    else:
        review["reviewer_type"] = "LLM"
    with pytest.raises(ValueError):
        m.validate_review(packet, "p", review, "r")


def test_cli_preserves_hashes_and_refuses_overwrite(monkeypatch, tmp_path):
    monkeypatch.syspath_prepend(str(SCRIPTS))
    source, attempts, manifest, _ = fixture()
    original = tmp_path / "raw.json"
    original.write_text("synthetic raw fixture", encoding="utf-8")
    s, a, inv = [tmp_path / name for name in ("source.json", "attempts.json", "manifest.json")]
    m.write(s, source)
    attempts["source_sha256"] = manifest["source_sha256"] = m.digest(s)
    m.write(a, attempts)
    manifest.update(attempts_sha256=m.digest(a), original_artifacts={original.name: m.digest(original)})
    m.write(inv, manifest)
    out = tmp_path / "batches"
    argv = ["prepare", "--source", str(s), "--attempts", str(a), "--manifest", str(inv),
            "--original", str(original), "--seed", "10", "--output-dir", str(out)]
    assert m.main(argv) == 0
    private, _ = m.read(out / "PRIVATE_map.json")
    packet_path = out / "review-001.json"
    assert private["batches"][0]["sha256"] == m.digest(packet_path)
    packet, _ = m.read(packet_path)
    response = tmp_path / "response.json"
    m.write(response, completed(packet))
    receipt = tmp_path / "receipt.json"
    validate = ["validate", "--packet", str(packet_path), "--review", str(response), "--output", str(receipt)]
    assert m.main(validate) == 0
    assert m.read(receipt)[0]["review_sha256"] == m.digest(response)
    with pytest.raises(SystemExit):
        m.main(validate)
    with pytest.raises(SystemExit):
        m.main(argv)
