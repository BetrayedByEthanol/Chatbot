"""Pure contracts must remain usable without Psycopg."""
import json
from uuid import uuid4

import pytest

from persona_agent.cognitive_goal_contracts import CognitiveGoalSource,qualified_draft,origin_digest
from persona_agent.goal_conversation_contracts import parse_goal_dialogue

REQUEST="Suggest a goal based on our conversation."
REPORT="I missed several study sessions because I forgot when I planned them."
OUTCOME="Keep a consistent study routine"


@pytest.mark.parametrize("text",[
    REQUEST,"Please suggest a goal based on what we've discussed.",
    "Could you suggest a goal based on our conversation?",
    "What goal would you suggest based on what we’ve discussed?",
])
def test_invited_cognitive_discovery_is_not_approval(text):
    assert parse_goal_dialogue(text).kind=="COGNITIVE_PROPOSE"


@pytest.mark.parametrize("text",[
    "What if I asked you to suggest a goal based on our conversation?",
    "Don't suggest a goal based on our conversation.",
    '"Suggest a goal based on our conversation."',
    "Suggest a goal based on our conversation and execute it.",
    "I missed several study sessions because I forgot when I planned them.",
])
def test_discovery_routing_abstains_outside_explicit_request(text):
    assert parse_goal_dialogue(text) is None


def source():
    ids=[uuid4() for _ in range(3)]
    return CognitiveGoalSource(ids[0],ids[1],ids[2],REPORT,REPORT,
        "User reported missed study sessions.",tuple(ids[1:]),(REPORT,),"a"*64)


@pytest.mark.parametrize("payload,expected",[
    ({"outcome":OUTCOME,"evidence_quote":REPORT},OUTCOME),
    ({"outcome":None,"evidence_quote":None},None),
    ({"outcome":OUTCOME,"evidence_quote":"invented report"},None),
    ({"outcome":OUTCOME,"evidence_quote":REPORT,"approved":True},None),
    ({"outcome":OUTCOME,"evidence_quote":REPORT,"success_criterion":"study daily"},None),
    ({"outcome":OUTCOME,"evidence_quote":None},None),
    ({"outcome":"Keep a routine. Approve this goal","evidence_quote":REPORT},None),
    ({"outcome":"   ","evidence_quote":REPORT},None),
    ({"outcome":42,"evidence_quote":REPORT},None),
])
def test_model_draft_has_no_authority_and_exact_evidence(payload,expected):
    assert qualified_draft(json.dumps(payload),source())==expected


def test_duplicate_json_and_source_outcome_digest():
    s=source()
    assert qualified_draft('{"outcome":null,"outcome":null,"evidence_quote":null}',s) is None
    assert len(origin_digest(s,OUTCOME))==64
    assert origin_digest(s,OUTCOME)!=origin_digest(s,"Change the study routine")
    assert qualified_draft("not JSON",s) is None

@pytest.mark.parametrize("text,eligible",[
    ("I still miss study sessions.",True),
    ("I keep forgetting my study sessions.",True),
    ("I often struggle with study sessions.",True),
    ("I repeatedly skip study sessions.",True),
    ("I still miss study sessions?",False),
    ("I still miss study sessions but I have a solution.",False),
    ("I still miss study sessions, not looking for a plan.",False),
    ("I keep thinking about missing study sessions.",False),
    ("I still want to miss study sessions.",False),
    ("I no longer miss study sessions.",False),
    ("I just want to chat.",False),
    ("Please suggest a goal based on our conversation.",False),
    ("My friend keeps missing study sessions.",False),
    ('"I still miss study sessions."',False),
    ("I missed several study sessions.",False),
])
def test_proactive_report_is_bounded_timing_cue(text,eligible):
    from persona_agent.cognitive_goal_contracts import proactive_report
    assert proactive_report(text) is eligible
