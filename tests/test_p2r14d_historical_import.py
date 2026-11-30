"""Synthetic tests of the pinned historical importer; original artifacts remain local."""
from copy import deepcopy
import importlib.util
import json
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location(
    "historical_import", Path(__file__).resolve().parents[1] / "scripts/import_r14a3_review.py")
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


def test_literal_case_extraction_without_execution(monkeypatch, tmp_path):
    marker = tmp_path / "executed"
    calls = [f"case({i}, 'test', 'name', [('text', 'reply')], True, 'guidance')" for i in range(1, 41)]
    script = (f"open({str(marker)!r}, 'w').close()\nCASES = [{','.join(calls)}]\n").encode()
    expected = [dict(id=f"R14-{i:02d}", category="test", name="name",
                     turns=[dict(user="text", assistant="reply", omitted=False, important=False)],
                     history=[], reflection_expected=True, pattern_expected=False, author_guidance="guidance")
                for i in range(1, 41)]
    monkeypatch.setattr(m, "SCRIPT_SHA", m.sha(script))
    monkeypatch.setattr(m, "SCENARIO_SHA", m.sha(m.encoded(expected)))
    assert list(m.extract_cases(script).values()) == expected
    assert not marker.exists()
    with pytest.raises(ValueError, match="script hash"):
        m.extract_cases(script + b"\n")


def fixture():
    cases = {f"R14-{i:02d}": {"category": "test", "turns": [
        {"user": "", "assistant": None, "omitted": True, "important": False},
        {"user": "Please ask next time.", "assistant": "Sure.", "omitted": False, "important": False}],
        "history": [{"topic": "study", "quote": "Finished reading."}, {"topic": "study", "quote": "Finished notes."}]}
        for i in range(1, 19)}
    cid = "R14-01"
    ctx = m.legacy_context(cases[cid])
    turns = [{"turn_id": "T1", "sequence": 1, "user": "", "source_omitted": True, "assistant": None},
             {"turn_id": "T2", "sequence": 2, "user": "Please ask next time.", "assistant": "Sure."}]
    history = {"historical_episode_data": [{"episode_id": h["episode_id"], "source_turn_id": f"H{i}",
        "reported_at": h["report_date"] + "T00:00:00+00:00", "topic": h["topic"],
        "description": "User reported: " + h["quote"], "user_quote": h["quote"]}
        for i, h in enumerate(ctx["historical_episodes"], 1)]}
    htext = json.dumps(history, ensure_ascii=False)
    ttext = json.dumps(turns, ensure_ascii=False)
    wire_turns = deepcopy(turns)
    wire_turns[1]["evidence_spans"] = [{"evidence_ref": "T2-S1", "text": turns[1]["user"]}]
    request = {"messages": [{"role": "system", "content": "prompt"}, {"role": "user", "content": htext},
                            {"role": "user", "content": json.dumps(wire_turns)}]}
    proposal = dict(kind="INTENTION", subject="PERSONA", temporal_scope="FUTURE", content="Ask next time.",
                    source_turn_id="T2", evidence_quote="Please ask next time.", confidence=.8,
                    trigger_text="Topic returns", expiry_days=7)
    pattern = dict(topic="study", hypothesis="Reported completions.", supporting_episode_ids=["E1", "E2"], counter_episode_ids=[])
    review = {"review_id": "a", "context": ctx, "items": [
        {"item_id": "P1", "type": "reflection", "proposal": proposal}, {"item_id": "H1", "type": "pattern", "proposal": pattern}],
        "ratings": {"adequate": None}, "item_ratings": [{"item_id": x, "useful": None, "supported": None} for x in ("P1", "H1")], "notes": ""}
    common = dict(scenario_id=cid, model="model", repeat=1, synthetic_request=request,
                  wire_sha256=m.sha(m.encoded(request)), synthetic_response="{}", final_content_sha256=m.sha(b"{}"),
                  base_evidence_sha256=m.sha(m.encoded([htext, ttext])), inference_calls=1)
    report = dict(benchmark="P2-R1.4", schema_version=3, experiment="R1.4a.3", run_id=m.RUN,
                  script_sha256=m.SCRIPT_SHA, scenario_sha256=m.SCENARIO_SHA, run_complete=True,
                  model_digests_stable=True, checkout_stable=True, exact_base=True, selected_case_ids=list(cases),
                  attempts=[dict(common, review_id="a", variant="G", contract_valid=True, canonical_projection_valid=True,
                                 outcome="VALIDATED_DRAFT", failure_code=None, proposal_count=1, pattern_count=1,
                                 review_content_sha256=m.sha(m.encoded({k: review[k] for k in ("review_id", "context", "items")}))),
                            dict(common, review_id="b", variant="D", contract_valid=False, canonical_projection_valid=False,
                                 outcome="MODEL_REJECTED", failure_code="QUOTE_MISMATCH")])
    blind = dict(benchmark="P2-R1.4-blind-review", schema_version=3, run_id=m.RUN, scenario_sha256=m.SCENARIO_SHA,
                 reviewer="", independently_reviewed=None, review_items=[review])
    return report, blind, cases


def test_exact_projection_and_rejection():
    report, blind, cases = fixture()
    source, attempts = m.normalize(report, blind, cases)
    assert len(source["cases"]) == 18
    assert source["cases"][0]["turns"][0] == {"ref": "T1", "user": None, "assistant": None, "source_eligible": False}
    p = attempts[0]["proposals"][0]
    assert p["source_ref"] == "T2" and p["confidence"] == .8 and p["content"] == "Ask next time."
    assert attempts[0]["patterns"][0]["supporting_refs"] == ["E1", "E2"]
    assert attempts[1]["status"] == "REJECTED" and attempts[1]["failure_code"] == "QUOTE_MISMATCH"
    assert "proposals" not in attempts[1]
    assert blind["review_items"][0]["items"][0]["proposal"]["source_turn_id"] == "T2"


@pytest.mark.parametrize("mutation", ["candidate", "context", "missing", "rated", "run", "request", "response", "evidence", "duplicate"])
def test_reject_tampered_inputs(mutation):
    report, blind, cases = fixture()
    if mutation == "candidate":
        blind["review_items"][0]["items"][0]["proposal"]["content"] = "Changed."
    elif mutation == "context":
        blind["review_items"][0]["context"]["turns"][1]["user"] = "Changed."
    elif mutation == "missing":
        blind["review_items"].clear()
    elif mutation == "rated":
        blind["review_items"][0]["ratings"]["adequate"] = True
    elif mutation == "run":
        blind["run_id"] = "other"
    elif mutation == "request":
        report["attempts"][0]["synthetic_request"]["messages"][0]["content"] = "Changed."
    elif mutation == "response":
        report["attempts"][0]["synthetic_response"] = "Changed."
    elif mutation == "evidence":
        report["attempts"][0]["base_evidence_sha256"] = "Changed."
    else:
        blind["review_items"].append(deepcopy(blind["review_items"][0]))
    with pytest.raises(ValueError):
        m.normalize(report, blind, cases)
