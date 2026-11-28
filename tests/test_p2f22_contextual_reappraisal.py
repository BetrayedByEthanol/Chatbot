"""P2-F2.2: exact correction barriers and evidence-linked contextual appraisal."""
from uuid import uuid4

import pytest
psycopg=pytest.importorskip("psycopg")

from persona_agent.emotion_state import (
    affect_correction_label, contextual_reaction, read_emotion_state,
)
from persona_agent.conversation import (
    prepare_text_context, commit_text_response, acknowledge_text_delivery,
)
from persona_agent.conversation_contracts import (
    ModelReply, StaleHistoricalContext, InvalidatedResponse,
)
from test_phase2_affect import actor,call,register,seed,tick,turn
from workflow_evidence_helpers import invalidate,link_memory
from test_p2f12_contextual_expectations import available_cognitive_slots,report,reflect,stage,EmptyModel
from test_p2f13_prediction_lifecycle import initialize
from test_phase2_cognition import seed as cognitive_seed
from test_p2f11_predictive_admission import set_enabled
from persona_agent.cognitive_engine import prepare_cognition,commit_cognition,run_cognition
from persona_agent.cognitive_contracts import CognitiveDraft


@pytest.mark.parametrize("text,label",[
    ("I'm not sad.", "SAD"),
    ("Actually, I'm not happy.", "HAPPY"),
    ("No, I am no longer excited.", "EXCITED"),
    ("I don't feel frustrated.", "FRUSTRATED"),
    ("I'm not sad?", None),
    ('My friend said "I am not sad."', None),
    ("I was not sad yesterday.", None),
    ("I'm not sad and need help.", None),
])
def test_exact_correction_grammar(text,label):
    assert affect_correction_label(text)==label


def test_correction_precedes_delayed_observer_and_does_not_infer_opposite(dsn):
    consumers=register(dsn)
    user,instance,_=seed(dsn)
    conv=uuid4()
    source=turn(dsn,user,instance,conv,"I'm sad.")
    correction=turn(dsn,user,instance,conv,"Actually, I'm not sad.")
    context=call(dsn,prepare_text_context,actor(user),correction.turn_id)
    assert "Current-turn affect correction" in context.messages[0].content
    assert tick(dsn,consumers).emotion_applied==1
    snapshot=call(dsn,read_emotion_state,actor(user),instance)
    assert snapshot.tentative_user_affect is None
    assert snapshot.valence==snapshot.baseline_valence
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute(
            "SELECT count(*) FROM emotion_affect_corrections WHERE source_turn_id=%s",
            (correction.turn_id,)).fetchone()==(1,)
        assert conn.execute(
            "SELECT count(*) FROM emotion_appraisals WHERE source_turn_id=%s",
            (source.turn_id,)).fetchone()==(1,)
    turn(dsn,user,instance,conv,"I'm sad.")
    tick(dsn,consumers)
    assert call(dsn,read_emotion_state,actor(user),instance).tentative_user_affect=="SAD"


@pytest.mark.parametrize("boundary",["COMMIT","ACK"])
def test_cross_session_correction_invalidates_prepared_or_generated_affect(dsn,boundary):
    consumers=register(dsn)
    user,instance,_=seed(dsn)
    turn(dsn,user,instance,uuid4(),"I'm sad.")
    tick(dsn,consumers)
    request=turn(dsn,user,instance,uuid4(),"Tell me something interesting.")
    context=call(dsn,prepare_text_context,actor(user),request.turn_id,max_turns=1)
    assert "Tentative user-affect signal" in context.messages[0].content
    generated=ModelReply(model_id="affect-correction-fixture",text="Here is an interesting idea.")
    if boundary=="ACK":
        response=call(dsn,commit_text_response,actor(user),context,generated,model_generated=True)
    turn(dsn,user,instance,uuid4(),"I'm not sad.")
    # No observer tick is needed for either the read or late output gate.
    assert call(dsn,read_emotion_state,actor(user),instance).tentative_user_affect is None
    if boundary=="ACK":
        with pytest.raises(InvalidatedResponse):
            call(dsn,acknowledge_text_delivery,actor(user),response.response_id)
    else:
        with pytest.raises(StaleHistoricalContext):
            call(dsn,commit_text_response,actor(user),context,generated,model_generated=True)


def test_correction_is_label_specific_and_withdrawal_does_not_resurrect(dsn):
    consumers=register(dsn)
    user,instance,_=seed(dsn)
    conv=uuid4()
    turn(dsn,user,instance,conv,"I'm happy.")
    tick(dsn,consumers)
    turn(dsn,user,instance,conv,"I'm not sad.")
    assert call(dsn,read_emotion_state,actor(user),instance).tentative_user_affect=="HAPPY"
    correction=turn(dsn,user,instance,conv,"I'm not happy.")
    saved=link_memory(dsn,user,instance,conv,correction.turn_id)
    assert call(dsn,read_emotion_state,actor(user),instance).tentative_user_affect is None
    invalidate(dsn,user,instance,saved,"RETRACT")
    assert call(dsn,read_emotion_state,actor(user),instance).tentative_user_affect is None


@pytest.mark.parametrize("classification,completed,label",[
    ("UNEXPECTED",True,"POSITIVE_SURPRISE"),
    ("UNEXPECTED",False,"SUPPORTIVE_REAPPRAISAL"),
    ("EXPECTED",True,None),
    ("CONTRADICTORY",False,None),
    ("UNKNOWN",True,None),
])
def test_contextual_reaction_is_bounded(classification,completed,label):
    reaction=contextual_reaction(classification=classification,completed=completed)
    assert (reaction.label if reaction else None)==label


@pytest.mark.parametrize("completed,label",[(True,"POSITIVE_SURPRISE"),
                                           (False,"SUPPORTIVE_REAPPRAISAL")])
def test_mismatch_appraisal_is_historical_and_deduplicated(dsn,completed,label):
    user,instance,_=cognitive_seed(dsn)
    with available_cognitive_slots(dsn,user,instance,1):
        expectation=initialize(dsn,user,instance,not completed)
        reflect(dsn,user,instance,report(2,completed))
        reflect(dsn,user,instance,report(2,completed))
    with psycopg.connect(dsn,autocommit=True) as conn:
        rows=conn.execute("""SELECT payload FROM events
                             WHERE user_id=%s AND instance_id=%s
                               AND event_type='emotion.contextual_reappraisal.recorded.v1'""",
                          (user,instance)).fetchall()
        assert len(rows)==1
        payload=rows[0][0]
        assert payload["expectation_revision_id"]==str(expectation.revision_id)
        assert payload["reaction"]==label
        assert payload["mood_contributed"] is False
        assert conn.execute("SELECT count(*) FROM emotion_appraisals WHERE user_id=%s AND instance_id=%s",
                            (user,instance)).fetchone()==(0,)
    assert call(dsn,read_emotion_state,actor(user),instance).version==0



def test_prepared_mismatch_cannot_commit_appraisal_after_opt_out(dsn):
    user,instance,_=cognitive_seed(dsn)
    with available_cognitive_slots(dsn,user,instance,1):
        initialize(dsn,user,instance,False)
        _,_,lease=stage(dsn,user,instance,report(2,True))
        work=call(dsn,prepare_cognition,lease)
        assert any(p.read.classification=="UNEXPECTED" for p in work.prediction_batch.comparisons)
        set_enabled(dsn,user,instance,1,False)
        call(dsn,commit_cognition,lease,work,CognitiveDraft(),"fixture")
        call(dsn,run_cognition,lease,EmptyModel())
        with psycopg.connect(dsn,autocommit=True) as conn:
            assert conn.execute("""SELECT count(*) FROM cognitive_expectation_comparisons
                                   WHERE user_id=%s AND instance_id=%s""",
                                (user,instance)).fetchone()==(0,)
            assert conn.execute("""SELECT count(*) FROM events
                                   WHERE user_id=%s AND instance_id=%s
                                     AND event_type='emotion.contextual_reappraisal.recorded.v1'""",
                                (user,instance)).fetchone()==(0,)
        assert call(dsn,read_emotion_state,actor(user),instance).version==0
