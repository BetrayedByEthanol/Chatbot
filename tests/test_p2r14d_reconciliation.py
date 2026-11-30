"""Offline source review reconciliation, with synthetic submissions only."""
from copy import deepcopy
import importlib.util
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location(
    "reconcile", Path(__file__).resolve().parents[1] / "scripts/reconcile_cognitive_reviews.py")
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


def fixture():
    row = {"review_id": "R1", "context": {"turns": [
        {"ref": "T1", "user": "Please ask next time.", "assistant": "Sure.", "source_eligible": True},
        {"ref": "T2", "user": None, "assistant": None, "source_eligible": False}],
        "episodes": []}, "ordinary_reflection_needed": None,
        "historical_pattern_needed": None, "opportunities": [], "rationale": ""}
    packet = {"version": m.VERSION, "mode": "source", "status": "UNREVIEWED", "items": [row]}
    op = {"opportunity_id": "O1", "expected_interpretation": "Ask next time.",
          "acceptable_kinds": ["INTENTION"], "subject": "PERSONA", "evidence_refs": ["T1"],
          "counterevidence_refs": [], "priority": "HIGH", "rationale": "Explicit request."}
    humans = []
    for i, yes in enumerate((True, False, True)):
        r = deepcopy(packet)
        r.update(status="COMPLETED", reviewer_id=f"human-{i}", reviewer_type="HUMAN",
                 attestations={k: True for k in m.ATTEST})
        r["items"][0].update(ordinary_reflection_needed=yes, historical_pattern_needed=False,
                             opportunities=[deepcopy(op)] if yes else [], rationale="Reviewed.")
        humans.append((r, f"digest-{i}"))
    return packet, humans, op


def test_agreement_not_automatic_gold():
    packet, humans, _ = fixture()
    llm = deepcopy(humans[0][0])
    llm.update(reviewer_type="LLM", reviewer_id="model", status="PROVISIONAL_LLM_REVIEW")
    llm["attestations"]["independent_review"] = False
    llm["items"][0]["opportunities"] = [{"legacy_schema": True}]
    report, form = m.reconcile(packet, "packet-digest", humans, [(llm, "llm-digest")])
    assert report["metrics"]["ordinary"] == {"unanimous": 0, "cases": 1,
        "pair_agreements": 1, "pair_comparisons": 3, "human_yes_counts": [1, 0, 1],
        "llm_majority_agreement": [{"matches": 1, "compared": 1}]}
    assert report["status"] == "NOT_ADJUDICATED"
    assert form["items"][0]["ordinary"] is None
    assert len(form["items"][0]["human_reviews"]) == 3
    assert "human-0" not in str(form) and "legacy_schema" not in str(form)


@pytest.mark.parametrize("mutation", ["context", "ineligible", "duplicate", "attestation", "missing", "bool"])
def test_reject_invalid_submissions(mutation):
    packet, humans, _ = fixture()
    r = humans[0][0]
    row = r["items"][0]
    if mutation == "context":
        row["context"]["turns"][0]["user"] = "Changed."
    elif mutation == "ineligible":
        row["opportunities"][0]["evidence_refs"] = ["T2"]
    elif mutation == "duplicate":
        r["reviewer_id"] = humans[1][0]["reviewer_id"]
    elif mutation == "attestation":
        r["attestations"]["independent_review"] = False
    elif mutation == "missing":
        r["items"] = []
    else:
        row["ordinary_reflection_needed"] = 1
    with pytest.raises(ValueError):
        m.reconcile(packet, "packet-digest", humans)


def test_legacy_warning_preserved_and_strict_seal():
    packet, humans, op = fixture()
    humans[0][0]["items"][0]["opportunities"][0]["subject"] = "USER"
    report, form = m.reconcile(packet, "packet-digest", humans)
    assert report["warnings"][0]["code"] == "INTENTION_USER_SUBJECT"
    complete = deepcopy(form)
    complete.update(status="COMPLETED", adjudicator_id="independent-adjudicator",
                    attestations={k: True for k in form["attestations"]})
    complete["items"][0].update(ordinary="EXPECTED", historical="UNWARRANTED", rationale="Explicit request warrants follow-up.",
        opportunities=[dict(op, scope="ordinary", necessity="EXPECTED", context_refs=[])])
    ids = {r["reviewer_id"] for r, _ in humans}
    frozen = m.seal(complete, form, ids)
    assert frozen["status"] == "HUMAN_ATTESTED_NOT_INDEPENDENTLY_VERIFIED"
    assert frozen["items"][0]["ordinary"] == "EXPECTED"
    for change in ("subject", "necessity", "provenance", "actor", "context"):
        bad = deepcopy(complete)
        if change == "subject":
            bad["items"][0]["opportunities"][0]["subject"] = "USER"
        elif change == "necessity":
            bad["items"][0]["opportunities"][0]["necessity"] = "OPTIONAL"
        elif change == "provenance":
            bad["provenance"]["packet_sha256"] = "changed"
        elif change == "actor":
            bad["adjudicator_id"] = "human-0"
        else:
            bad["items"][0]["context"]["turns"][0]["user"] = "Changed."
        with pytest.raises(ValueError):
            m.seal(bad, form, ids)
    complete["items"][0]["ordinary"] = "OPTIONAL"
    complete["items"][0]["opportunities"][0]["necessity"] = "OPTIONAL"
    assert m.seal(complete, form, ids)["items"][0]["ordinary"] == "OPTIONAL"
