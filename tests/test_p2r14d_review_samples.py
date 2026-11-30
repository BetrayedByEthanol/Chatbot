"""Offline review packet generation; no models, PostgreSQL or human labels."""
import hashlib
import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "r14d_samples", ROOT / "scripts/create_cognitive_review_samples.py")
review = importlib.util.module_from_spec(spec)
spec.loader.exec_module(review)


def source():
    return review.read(ROOT / "scenarios/p2_r14d_calibration.json")


def export(digest):
    return {"version": review.ATTEMPTS, "source_sha256": digest, "attempts": [
        {"attempt_id": "private-a", "case_id": "C003", "status": "VALID",
         "model": "secret-model", "variant": "secret-arm", "confidence": .9,
         "proposals": [{"kind": "HYPOTHESIS", "subject": "USER",
                        "temporal_scope": "CURRENT", "content": "Tiredness may interfere.",
                        "source_ref": "T1", "evidence_quote": "I fell asleep on the couch instead.",
                        "confidence": .8}], "patterns": []},
        {"attempt_id": "private-b", "case_id": "C003", "status": "VALID",
         "proposals": [], "patterns": []},
        {"attempt_id": "private-c", "case_id": "C003", "status": "REJECTED"}
    ]}


def test_datasets_disjoint_and_unlabeled():
    a, _ = source()
    b, _ = review.read(ROOT / "scenarios/p2_r14d_confirmation_candidate.json")
    assert len(a["cases"]) == 12 and len(b["cases"]) == 18
    assert {c["id"] for c in a["cases"]}.isdisjoint(c["id"] for c in b["cases"])
    for dataset in (a, b):
        assert dataset["annotation_status"] == "AUTHOR_DRAFT_UNLABELED"
        packet, _ = review.make_packets(dataset, "digest", seed=1)
        assert len(packet["items"]) == len(dataset["cases"])
        assert all(i["ordinary_reflection_needed"] is None for i in packet["items"])


def test_source_sampling_reproducible_and_metadata_hidden():
    data, digest = source()
    a, private = review.make_packets(data, digest, seed=3, case_limit=4)
    assert (a, private) == review.make_packets(data, digest, seed=3, case_limit=4)
    assert len(a["items"]) == 4
    assert len({i["review_id"] for i in a["items"]}) == 4
    assert "category" not in json.dumps(a)
    assert "case_id" not in json.dumps(a)
    assert all(v is False for v in a["attestations"].values())


def test_draft_blind_empty_and_rejected_distinct():
    data, digest = source()
    data["cases"] = [c for c in data["cases"] if c["id"] == "C003"]
    packet, private = review.make_packets(data, digest, seed=1, attempts=export(digest))
    assert len(packet["items"]) == 2
    assert sorted(len(i["proposals"]) for i in packet["items"]) == [0, 1]
    assert len(private["rejected_attempts"]) == 1
    text = json.dumps(packet)
    for secret in ("secret-model", "secret-arm", "private-a", "confidence", "case_id"):
        assert secret not in text
    assert len(private["mapping"]) == 2


def test_reject_bad_evidence_and_digest():
    data, digest = source()
    data["cases"] = [c for c in data["cases"] if c["id"] == "C003"]
    attempts = export(digest)
    attempts["attempts"][0]["proposals"][0]["evidence_quote"] = "invented"
    with pytest.raises(ValueError):
        review.make_packets(data, digest, seed=1, attempts=attempts)
    with pytest.raises(ValueError):
        review.make_packets(data, "changed", seed=1, attempts=export(digest))


def test_cli_refuses_overwrite(tmp_path):
    path = ROOT / "scenarios/p2_r14d_calibration.json"
    out = tmp_path / "packet"
    args = ["--source", str(path), "--seed", "1", "--output-dir", str(out)]
    assert review.main(args) == 0
    original = (out / "review.json").read_bytes()
    with pytest.raises(SystemExit):
        review.main(args)
    assert original == (out / "review.json").read_bytes()
