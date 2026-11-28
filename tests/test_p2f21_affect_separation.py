"""P2-F2.1: independent reaction, user-affect and mood decisions."""
from uuid import uuid4

import pytest
psycopg = pytest.importorskip("psycopg")

from persona_agent.emotion_state import appraise_emotional_cue, read_emotion_state
from persona_agent.affect_context import immediate_reaction_context
from persona_agent.conversation import prepare_text_context
from test_phase2_affect import actor, call, register, seed, tick, turn
from workflow_evidence_helpers import invalidate, link_memory


@pytest.mark.parametrize("text,label,reaction", [
    ("I'm sad.", "SAD", "CONCERN"),
    ("I'm happy.", "HAPPY", "WARMTH"),
    ("I'm excited.", "EXCITED", "ENTHUSIASM"),
    ("I'm frustrated.", "FRUSTRATED", "CONCERN"),
])
def test_direct_affect_has_reaction_but_no_mood_contribution(text,label,reaction):
    result = appraise_emotional_cue(text)
    assert result.user_affect.label == label
    assert result.reaction.label == reaction
    assert result.mood is None
    assert immediate_reaction_context(text, 650)
    assert not immediate_reaction_context(text, 5)


def test_feedback_and_ambiguous_input_are_distinct():
    assert appraise_emotional_cue("That was helpful.").mood.valence > 0
    assert appraise_emotional_cue("That was helpful.").user_affect is None
    assert appraise_emotional_cue("Maybe I am sad.") is None
    assert immediate_reaction_context("Hello.", 650) == ""


def test_reaction_available_before_observer_and_not_inherited(dsn):
    consumers=register(dsn)
    user,instance,_=seed(dsn)
    conv=uuid4()
    source=turn(dsn,user,instance,conv,"I'm sad.")
    before=call(dsn,read_emotion_state,actor(user),instance)
    assert before.version==0
    context=call(dsn,prepare_text_context,actor(user),source.turn_id)
    assert "Current-turn persona reaction" in context.messages[0].content
    assert "without mirroring it" in context.messages[0].content
    assert call(dsn,read_emotion_state,actor(user),instance).version==0
    assert tick(dsn,consumers).emotion_applied==1
    after=call(dsn,read_emotion_state,actor(user),instance)
    assert after.tentative_user_affect=="SAD"
    assert after.valence==after.baseline_valence
    assert after.arousal==after.baseline_arousal
    assert after.engagement==after.baseline_engagement
    assert tick(dsn,consumers).emotion_applied==0
    following=turn(dsn,user,instance,conv,"Explain something interesting.")
    context=call(dsn,prepare_text_context,actor(user),following.turn_id)
    assert "Current-turn persona reaction" not in context.messages[0].content
    assert "Tentative user-affect signal" in context.messages[0].content
    latest=turn(dsn,user,instance,conv,"I'm happy.")
    context=call(dsn,prepare_text_context,actor(user),latest.turn_id)
    assert "Current-turn persona reaction" in context.messages[0].content
    assert "Tentative user-affect signal" not in context.messages[0].content


def test_replay_does_not_invent_mood_contribution(dsn):
    consumers=register(dsn)
    user,instance,_=seed(dsn)
    conv=uuid4()
    feedback=turn(dsn,user,instance,conv,"Thank you.")
    sad=turn(dsn,user,instance,conv,"I'm sad.")
    saved=link_memory(dsn,user,instance,conv,sad.turn_id)
    tick(dsn,consumers)
    before=call(dsn,read_emotion_state,actor(user),instance)
    assert before.valence==pytest.approx(.1,abs=.003)
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute(
            "SELECT applied,mood_contributed FROM emotion_appraisals WHERE source_turn_id=%s",
            (sad.turn_id,),
        ).fetchone()==(True,False)
        assert conn.execute(
            "SELECT applied,mood_contributed FROM emotion_appraisals WHERE source_turn_id=%s",
            (feedback.turn_id,),
        ).fetchone()==(True,True)
    invalidate(dsn,user,instance,saved,"RETRACT")
    after=call(dsn,read_emotion_state,actor(user),instance)
    assert after.tentative_user_affect is None
    assert after.valence==pytest.approx(before.valence,abs=.003)
    assert after.version==before.version
