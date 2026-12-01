"""K historical role boundary, not a claim of semantic pattern acceptance."""
from copy import deepcopy
from dataclasses import replace
import hashlib
import json

import pytest

from persona_agent.cognitive_contracts import (
    CognitiveDraft, CognitiveFailureCode, InvalidCognitiveProposal,
)
from persona_agent.cognitive_inference import structured_request, resolve_draft
from persona_agent.conversation_contracts import ModelMessage
from persona_agent.cognitive_pattern_wire import EPISODE_ROLES
from test_p2r11_r13_cognitive_contracts import fixture, proposal


def historical_fixture(count=3):
    work, messages = fixture(historical=bool(count))
    if not count:
        return work, messages
    original = work.pattern_candidates
    from uuid import uuid4
    episodes = tuple(replace(original[n % len(original)],
        episode_id=uuid4(), source_turn_id=uuid4(), source_quote=f"Report number {n+1}")
        for n in range(count))
    work = replace(work, pattern_candidates=episodes)
    data = {"historical_episode_data": [
        {"episode_id": str(ep.episode_id), "source_turn_id": str(ep.source_turn_id),
         "user_quote": ep.source_quote} for ep in episodes]}
    return work, (messages[0], ModelMessage("user", json.dumps(data)), messages[-1])


def pattern(roles=None):
    return {"topic": "exercise", "hypothesis": "Two reported setbacks, but also one success.",
            "episode_roles": {"E1": "SUPPORT", "E2": "SUPPORT", "E3": "COUNTER"}
            if roles is None else roles}


@pytest.mark.parametrize("count", [0, 1, 2, 3, 4, 5, 6])
def test_k_changes_only_historical_wire_when_available(count):
    work, messages = historical_fixture(count)
    j = structured_request(work, messages, guidance_variant="J")
    k = structured_request(work, messages, guidance_variant="K")
    assert k.messages[1:] == j.messages[1:]
    assert k.spans == j.spans and k.turns == j.turns
    assert k.episodes == j.episodes and k.eligible_turns == j.eligible_turns
    assert k.schema["$defs"]["CognitiveProposal"] == j.schema["$defs"]["CognitiveProposal"]
    if count < 2:
        assert k.messages == j.messages
        assert json.dumps(k.schema) == json.dumps(j.schema)
        assert k.schema["properties"]["patterns"]["maxItems"] == 0
    else:
        left, right = deepcopy(j.schema), deepcopy(k.schema)
        left["$defs"].pop("PatternProposal")
        p = right["$defs"].pop("PatternProposal")
        assert json.dumps(left) == json.dumps(right)
        assert p["additionalProperties"] is False
        assert list(p["properties"]) == ["episode_roles", "topic", "hypothesis"]
        assert p["required"] == list(p["properties"])
        roles = p["properties"]["episode_roles"]
        assert roles["required"] == list(k.episodes)
        assert roles["additionalProperties"] is False
        assert roles["properties"] == {alias: {"type": "string", "enum": list(EPISODE_ROLES)}
                                       for alias in k.episodes}
        assert "at least two distinct comparable SUPPORT" in k.messages[0].content
    assert structured_request(work, messages).guidance_variant == "H"


def test_k_canonical_projection_retains_counter_and_excludes_unused():
    work, messages = historical_fixture(5)
    request = structured_request(work, messages, guidance_variant="K")
    p = pattern({"E1": "SUPPORT", "E2": "SUPPORT", "E3": "COUNTER",
                 "E4": "UNRELATED", "E5": "UNCERTAIN"})
    raw = {"proposals": [proposal()], "patterns": [p]}
    canonical = CognitiveDraft.model_validate_json(resolve_draft(json.dumps(raw), request, work))
    j = structured_request(work, messages, guidance_variant="J")
    p_old = {"topic": p["topic"], "hypothesis": p["hypothesis"],
             "supporting_episode_ids": ["E1", "E2"], "counter_episode_ids": ["E3"]}
    expected = CognitiveDraft.model_validate_json(resolve_draft(
        json.dumps({"proposals": [proposal()], "patterns": [p_old]}), j, work))
    assert canonical == expected
    assert canonical.patterns[0].supporting_episode_ids == tuple(
        ep.episode_id for ep in work.pattern_candidates[:2])
    assert canonical.patterns[0].counter_episode_ids == (work.pattern_candidates[2].episode_id,)
    assert "episode_roles" not in canonical.model_dump_json()


@pytest.mark.parametrize("roles", [
    {},
    {"E1": "SUPPORT", "E2": "SUPPORT"},
    {"E1": "SUPPORT", "E2": "SUPPORT", "E3": "COUNTER", "E4": "UNRELATED"},
    {"E1": "SUPPORT", "E2": "UNCERTAIN", "E3": "COUNTER"},
    {"E1": "SUPPORT", "E2": "SUPPORT", "E3": "UNKNOWN"},
    {"E1": "SUPPORT", "E2": "SUPPORT", "E3": True},
    {"E1": "SUPPORT", "E2": "SUPPORT", "E3": ["COUNTER"]},
    ["SUPPORT", "SUPPORT", "COUNTER"],
])
def test_k_invalid_role_sets_reject_entire_draft(roles):
    work, messages = historical_fixture()
    request = structured_request(work, messages, guidance_variant="K")
    with pytest.raises(InvalidCognitiveProposal) as err:
        resolve_draft(json.dumps({"proposals": [proposal()], "patterns": [pattern(roles)]}),
                      request, work)
    assert err.value.code == CognitiveFailureCode.INVALID_PATTERN_ROLES


@pytest.mark.parametrize("mutation", ["mixed", "legacy", "unknown", "duplicate_turn", "duplicate_quote"])
def test_k_rejects_mixed_wire_and_exact_duplicate_reports(mutation):
    work, messages = historical_fixture()
    p = pattern()
    if mutation == "mixed":
        p["supporting_episode_ids"] = ["E1", "E2"]
    elif mutation == "legacy":
        p.pop("episode_roles")
        p["supporting_episode_ids"] = ["E1", "E2"]
    elif mutation == "unknown":
        p["episode_roles"]["E9"] = p["episode_roles"].pop("E3")
    else:
        first, second, third = work.pattern_candidates
        change = ({"source_turn_id": first.source_turn_id} if mutation == "duplicate_turn"
                  else {"source_quote": "  REPORT   NUMBER 1 "})
        work = replace(work, pattern_candidates=(first, replace(second, **change), third))
    request = structured_request(work, messages, guidance_variant="K")
    with pytest.raises(InvalidCognitiveProposal) as err:
        resolve_draft(json.dumps({"proposals": [], "patterns": [p]}), request, work)
    assert err.value.code == CognitiveFailureCode.INVALID_PATTERN_ROLES


def test_k_rejects_duplicate_json_role_keys():
    work, messages = historical_fixture()
    request = structured_request(work, messages, guidance_variant="K")
    raw = '{"proposals":[],"patterns":[{"topic":"exercise","hypothesis":"example",' \
          '"episode_roles":{"E1":"SUPPORT","E2":"SUPPORT","E3":"SUPPORT","E3":"COUNTER"}}]}'
    with pytest.raises(InvalidCognitiveProposal) as err:
        resolve_draft(raw, request, work)
    assert err.value.code == CognitiveFailureCode.SCHEMA_VIOLATION


@pytest.mark.parametrize("count", [0, 1, 3])
def test_k_valid_abstention_and_no_unavailable_patterns(count):
    work, messages = historical_fixture(count)
    request = structured_request(work, messages, guidance_variant="K")
    for raw in ('{"proposals":[]}', '{"proposals":[],"patterns":[]}'):
        assert CognitiveDraft.model_validate_json(resolve_draft(raw, request, work)) == CognitiveDraft()
    if count < 2:
        with pytest.raises(InvalidCognitiveProposal) as err:
            resolve_draft(json.dumps({"proposals": [], "patterns": [pattern()]}), request, work)
        assert err.value.code == CognitiveFailureCode.INVALID_PATTERN_ROLES


def test_k_real_prompt_retains_j_control_and_removes_legacy_history_fields():
    pytest.importorskip("psycopg")
    from persona_agent.cognitive_engine import _messages
    work, _ = historical_fixture(0)
    pairs = (("Hi there.", "Hello!"), ("Good evening.", "Good evening. How can I help?"),
             ("Thanks, bye.", "See you."))
    work = replace(work, turns=tuple(dict(row, sequence=n, source_eligible=True,
                    input_text=user, response_text=assistant, delivery_status="DELIVERED")
                    for n, (row, (user, assistant)) in enumerate(zip(work.turns, pairs), 1)))
    j = structured_request(work, _messages(work, span_wire=True), guidance_variant="J")
    assert hashlib.sha256(j.messages[0].content.encode()).hexdigest() == "904f175befec9cbc916ddf5c040e51d180b06d403d17e068309075097fe071b4"
    hist, _ = historical_fixture()
    work = replace(work, pattern_candidates=hist.pattern_candidates)
    request = structured_request(work, _messages(work, span_wire=True), guidance_variant="K")
    system = request.messages[0].content
    assert "'episode_roles' (one role per supplied E alias)" in system
    assert "'supporting_episode_ids' (2 to 6)" not in system
    assert "For patterns, episode_roles keys are exactly" in system


@pytest.mark.parametrize("valid", [True, False])
def test_k_leased_worker_preserves_memory_owner_and_rejects_incomplete_roles(dsn, monkeypatch, valid):
    import psycopg
    from persona_agent.cognitive_engine import run_cognition
    from persona_agent.conversation_contracts import ModelReply
    from persona_agent.meta_episodic import search_episode_patterns
    from test_mvp05d2_meta_episodic import _setup, _schedule, _helpers, REPORTS
    from test_phase2_cognition import cancel_pending

    actor, call, _, _, _, _ = _helpers()
    user, instance, _, evidence = _setup(dsn)
    lease = _schedule(dsn, user, instance)
    monkeypatch.setattr("persona_agent.cognitive_engine.structured_request",
                        lambda work, messages: structured_request(work, messages, guidance_variant="K"))

    class Gateway:
        calls = 0

        def generate_structured(self, messages, *, schema, max_tokens):
            self.calls += 1
            assert max_tokens == 2048
            history = json.loads(messages[-2].content)["historical_episode_data"]
            roles = {row["episode_id"]: ("COUNTER" if row["user_quote"] == REPORTS[2]
                                         else "SUPPORT") for row in history}
            assert len(roles) == 3
            if not valid:
                roles.pop(next(iter(roles)))
            raw = {"proposals": [], "patterns": [pattern(roles)]}
            return ModelReply(model_id="k-pattern-test", text=json.dumps(raw))

    gateway = Gateway()
    if valid:
        result = call(dsn, run_cognition, lease, gateway)
        assert result.pattern_count == 1 and result.reflection_count == 0
        hit, = call(dsn, search_episode_patterns, actor(user), instance, "exercise")
        assert {ep.episode_id for ep in hit.supporting} == {evidence[0][1], evidence[1][1]}
        assert {ep.episode_id for ep in hit.counter} == {evidence[2][1]}
    else:
        with pytest.raises(InvalidCognitiveProposal) as err:
            call(dsn, run_cognition, lease, gateway)
        assert err.value.code == CognitiveFailureCode.INVALID_PATTERN_ROLES
        with psycopg.connect(dsn, autocommit=True) as conn:
            assert conn.execute(
                "SELECT count(*) FROM memory_episode_patterns WHERE operation_id=%s",
                (lease.operation_id,)).fetchone()[0] == 0
            assert conn.execute(
                """SELECT c.cognitive_watermark FROM conversations c JOIN cognitive_jobs j
                   ON c.conversation_id=j.conversation_id WHERE j.operation_id=%s""",
                (lease.operation_id,)).fetchone()[0] == 0
        cancel_pending(dsn, user, lease.operation_id)
    assert gateway.calls == 1
