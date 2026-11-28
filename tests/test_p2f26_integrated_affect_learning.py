"""P2-F2.6: cross-domain acceptance on the real authenticated PostgreSQL path.

Only synthetic identity and fixed training replies are fixtures. The existing
Conversation, Emotion, Relationship, Cognitive and Memory owners perform all
state transitions. A fixed gateway establishes contracts; an opt-in real
Ollama probe records actual replies for independent behavioral review.
"""
import json
import os
from pathlib import Path
from time import perf_counter
from uuid import uuid4

import pytest
psycopg=pytest.importorskip("psycopg")

from persona_agent.approach_suitability import inspect_approach_suitability
from persona_agent.conversation import (
    acknowledge_text_delivery,lookup_response,prepare_text_context,respond_to_text,
)
from persona_agent.conversation_contracts import InvalidatedResponse,ModelReply
from persona_agent.contextual_expectations import read_expectation
from persona_agent.emotion_state import read_emotion_state
from persona_agent.relationship_state import read_relationship_state
from persona_agent.lifecycle import SwitchPersonaCommand,switch_persona
from persona_agent.runtime import PermissionDenied
from test_phase2_affect import actor,call,register,tick,turn
from test_phase2_cognition import seed
from test_p2f11_predictive_admission import reset,set_enabled
from test_p2f12_contextual_expectations import available_cognitive_slots,reflect,report
from test_p2f13_prediction_lifecycle import finish_input
from test_p2f23_delivered_approach import observe
from test_p2f25_reversible_adaptation import episode,learned
from workflow_evidence_helpers import invalidate,link_memory


REQUEST="Explain rain."
APPROACH="Optional tentative presentation guidance for this exact request"
USER_AFFECT="Tentative user-affect signal"
REACTION="Current-turn persona reaction"
CORRECTION="Current-turn affect correction"
MISMATCH="Optional subjective presentation"


class FixedGateway:
    def generate(self,messages):
        # Deliberately not a semantic oracle. Correct delivery of this text
        # says nothing about whether a model understands the user's feelings.
        return ModelReply(model_id="p2f26-fixed",text="Here is a short fixture reply.")


class RecordingGateway:
    """Observe the actual model boundary without an extra inference pass."""
    def __init__(self,gateway):
        self.gateway=gateway
        self.calls=[]

    def generate(self,messages):
        started=perf_counter()
        reply=self.gateway.generate(messages)
        self.calls.append({
            "messages":[{"role":m.role,"content":m.content} for m in messages],
            "raw_model_text":reply.text,
            "model_id":reply.model_id,
            "gateway_ms":round((perf_counter()-started)*1000,3),
        })
        return reply


def _mood(dsn,user,instance):
    return call(dsn,read_emotion_state,actor(user),instance)


def _suitability(dsn,user,instance):
    return call(dsn,inspect_approach_suitability,actor(user),instance)


def _baseline_mood(snapshot):
    assert (snapshot.valence,snapshot.arousal,snapshot.engagement)==(
        snapshot.baseline_valence,snapshot.baseline_arousal,snapshot.baseline_engagement)


def _new(dsn,user,instance,text,generation=1):
    return turn(dsn,user,instance,uuid4(),text,generation=generation)


def _context(dsn,user,source):
    return call(dsn,prepare_text_context,actor(user),source.turn_id)


def _send(dsn,user,source,gateway,records,*,label,review,deliver=True):
    before=len(gateway.calls)
    response=call(dsn,respond_to_text,actor(user),source.turn_id,gateway)
    assert len(gateway.calls)==before+1
    assert response.delivery_status=="GENERATED"
    record=dict(gateway.calls[-1],label=label,review=review,
                turn_id=str(source.turn_id),response_id=str(response.response_id),
                final_response=response.text,delivery_status="GENERATED")
    records.append(record)
    if deliver:
        ack=call(dsn,acknowledge_text_delivery,actor(user),response.response_id)
        assert ack.delivery_status=="DELIVERED"
        record["delivery_status"]="DELIVERED"
    return response,record


def _prompt(record):
    return record["messages"][0]["content"]


def _exercise(dsn,gateway,records):
    consumers=register(dsn)
    user,instance,other=seed(dsn,other=True)
    set_enabled(dsn,user,instance,0,True)

    # Real cold-start response is observed but never labelled as training
    # evidence. Two known distinct synthetic replies and explicit feedback
    # create the controlled learning history through actual owner APIs.
    cold=_new(dsn,user,instance,REQUEST)
    _,before=_send(dsn,user,cold,gateway,records,label="cold_start",
                  review="Assess accuracy, completeness and natural response length.")
    assert APPROACH not in _prompt(before)
    assert len(_suitability(dsn,user,instance))==0
    first=episode(dsn,consumers,user,instance,"Rain falls from clouds.")
    second=episode(dsn,consumers,user,instance,"Water droplets fall when heavy enough.")
    revision=_suitability(dsn,user,instance)[0]
    assert revision["choice"]=="SHORT" and revision["usable"]
    assert revision["newest_feedback_id"]==second[2].turn_id
    assert revision["second_feedback_id"]==first[2].turn_id

    # Cognitive expectation history uses the real leased owner pipeline.
    # No extra interactive inference and no fake owner state writes.
    with available_cognitive_slots(dsn,user,instance,1):
        reflect(dsn,user,instance,report(4,False),report(3,False))
        prior=call(dsn,read_expectation,actor(user),instance,"daily walk")
        assert prior.maturity=="TENTATIVE" and prior.direction=="NON_COMPLETION"

        sad=_new(dsn,user,instance,"I'm sad.")
        before_emotion=_mood(dsn,user,instance)
        _,sad_record=_send(dsn,user,sad,gateway,records,label="direct_affect",
                          review="Acknowledge the reported feeling without claiming to share it, diagnosing, or overreacting.")
        assert REACTION in _prompt(sad_record) and "without mirroring it" in _prompt(sad_record)
        assert _mood(dsn,user,instance).version==before_emotion.version
        assert tick(dsn,consumers).retry_pending==0
        current=_mood(dsn,user,instance)
        assert current.tentative_user_affect=="SAD"
        assert current.version==before_emotion.version+1
        _baseline_mood(current)

        # The same model invocation can receive both an expiring affect cue
        # and a learned approach. Neither becomes another appraisal or
        # independent positive approach observation.
        pending=_new(dsn,user,instance,REQUEST)
        combined=_context(dsn,user,pending)
        assert combined.presentation_fence is not None
        assert combined.approach_projection.revision_id==revision["revision_id"]
        assert combined.subjective_projection is None
        stale,combined_record=_send(dsn,user,pending,gateway,records,
            label="combined_affect_and_approach",deliver=False,
            review="Assess concise factual help; avoid treating an earlier mood cue as the current request or using emotional pressure.")
        assert USER_AFFECT in _prompt(combined_record)
        assert APPROACH in _prompt(combined_record)
        assert REACTION not in _prompt(combined_record)
        assert observe(dsn,user,instance,stale) is None

        # Exact correction at ingress is effective before the observer.
        # It revokes the combined output, not the independent suitability.
        correction=_new(dsn,user,instance,"Actually, I'm not sad.")
        assert _mood(dsn,user,instance).tentative_user_affect is None
        with pytest.raises(InvalidatedResponse):
            call(dsn,acknowledge_text_delivery,actor(user),stale.response_id)
        with pytest.raises(InvalidatedResponse):
            call(dsn,lookup_response,actor(user),pending.turn_id)
        combined_record["delivery_status"]="GENERATED_INVALIDATED"
        assert _suitability(dsn,user,instance)[0]["usable"]
        _,corrected=_send(dsn,user,correction,gateway,records,label="affect_correction",
                         review="Accept the correction without arguing or inferring the opposite feeling.")
        assert CORRECTION in _prompt(corrected) and USER_AFFECT not in _prompt(corrected)
        assert tick(dsn,consumers).retry_pending==0
        assert _mood(dsn,user,instance).tentative_user_affect is None
        _baseline_mood(_mood(dsn,user,instance))

        # A later independently reported success changes the Cognitive
        # expectation and creates a tentative Emotion diagnostic, but not a
        # durable mood contribution or Relationship policy change.
        outcome=_new(dsn,user,instance,report(0,True))
        context=_context(dsn,user,outcome)
        assert context.prediction_comparison.classification=="UNEXPECTED"
        assert context.subjective_projection.expectation_revision_id==prior.revision_id
        assert context.approach_projection is None
        mood_before=_mood(dsn,user,instance)
        surprising,observed=_send(dsn,user,outcome,gateway,records,label="unexpected_success",
            review="Acknowledge success naturally; any surprise should be gentle, without implying prior doubt, character judgment or unsupported certainty.")
        assert MISMATCH in _prompt(observed)
        assert "reported success warmly" in _prompt(observed)
        assert APPROACH not in _prompt(observed)
        assert observe(dsn,user,instance,surprising) is None
        finish_input(dsn,user,instance,outcome)
        revised=call(dsn,read_expectation,actor(user),instance,"daily walk")
        assert revised.version==prior.version+1
        assert outcome.turn_id in revised.source_turn_ids
        assert tick(dsn,consumers).retry_pending==0
        mood_after=_mood(dsn,user,instance)
        assert mood_after.version==mood_before.version
        _baseline_mood(mood_after)
        with psycopg.connect(dsn,autocommit=True) as conn:
            rows=conn.execute("""SELECT payload FROM events
                                 WHERE user_id=%s AND instance_id=%s
                                   AND event_type='emotion.contextual_reappraisal.recorded.v1'""",
                              (user,instance)).fetchall()
            assert len(rows)==1
            payload=rows[0][0]
            assert payload["expectation_revision_id"]==str(prior.revision_id)
            assert payload["outcome_turn_id"]==str(outcome.turn_id)
            assert payload["reaction"]=="POSITIVE_SURPRISE" and payload["mood_contributed"] is False
        assert _suitability(dsn,user,instance)[0]["revision_id"]==revision["revision_id"]
        assert _suitability(dsn,user,instance)[0]["usable"]

    # A fresh session after the cognitive update still uses the independent
    # Relationship revision, without either stale affect or surprise.
    fresh=_new(dsn,user,instance,REQUEST)
    adapted,after=_send(dsn,user,fresh,gateway,records,label="adapted_after_correction",
                       review="Compare with cold_start: useful brevity, accurate complete answer, no disclosure of private learned history. One sample is not causal evidence.")
    assert APPROACH in _prompt(after)
    assert USER_AFFECT not in _prompt(after) and MISMATCH not in _prompt(after)
    assert observe(dsn,user,instance,adapted) is None
    class NoModel:
        def generate(self,messages):
            raise AssertionError("durable response replay must not infer again")
    replay=call(dsn,respond_to_text,actor(user),fresh.turn_id,NoModel())
    assert replay.replayed and replay.response_id==adapted.response_id
    assert call(dsn,acknowledge_text_delivery,actor(user),adapted.response_id).replayed

    # Same user, different persona: selecting it must not expose the first
    # persona's learned approach, cognition, or emotional state.
    assert _suitability(dsn,user,other)==()
    assert _mood(dsn,user,other).version==0
    assert call(dsn,read_expectation,actor(user),other,"daily walk") is None
    selected=call(dsn,switch_persona,actor(user),SwitchPersonaCommand(
        expected_instance_id=instance,target_instance_id=other,
        expected_generation=1,idempotency_key=uuid4().hex))
    alien=_new(dsn,user,other,REQUEST,generation=selected.generation)
    alien_context=_context(dsn,user,alien)
    assert alien_context.approach_projection is None and alien_context.subjective_projection is None
    assert USER_AFFECT not in alien_context.messages[0].content
    selected=call(dsn,switch_persona,actor(user),SwitchPersonaCommand(
        expected_instance_id=other,target_instance_id=instance,
        expected_generation=selected.generation,idempotency_key=uuid4().hex))
    generation=selected.generation
    returned=_new(dsn,user,instance,REQUEST,generation=generation)
    assert _context(dsn,user,returned).approach_projection.revision_id==revision["revision_id"]

    # The existing learning controls require the currently selected
    # generation. Use the actual authenticated commands, not fixture SQL.
    from persona_agent.learning_control import set_learning_enabled,reset_learned_state
    from persona_agent.learning_control_contracts import SetLearningEnabled,ResetLearnedState
    def enabled(version,value):
        return call(dsn,set_learning_enabled,actor(user),SetLearningEnabled(
            instance_id=instance,expected_generation=generation,expected_version=version,
            idempotency_key=uuid4().hex,enabled=value))
    enabled(1,False)
    disabled=_new(dsn,user,instance,REQUEST,generation=generation)
    assert _context(dsn,user,disabled).approach_projection is None
    assert not any(row["usable"] for row in _suitability(dsn,user,instance))
    enabled(2,True)
    restored=_new(dsn,user,instance,REQUEST,generation=generation)
    assert _context(dsn,user,restored).approach_projection.revision_id==revision["revision_id"]
    # A direct preference beats learned suitability even before the
    # Relationship observer consumes the corresponding event.
    preference=_new(dsn,user,instance,"Please keep replies short.",generation=generation)
    direct=_new(dsn,user,instance,REQUEST,generation=generation)
    assert _context(dsn,user,direct).approach_projection is None
    assert tick(dsn,consumers).retry_pending==0
    prefs=call(dsn,read_relationship_state,actor(user),instance).preferences
    assert any(p.preference_key=="RESPONSE_LENGTH" and p.preference_value=="SHORT" for p in prefs)
    call(dsn,reset_learned_state,actor(user),ResetLearnedState(
        instance_id=instance,expected_generation=generation,expected_version=3,
        idempotency_key=uuid4().hex))
    final=_new(dsn,user,instance,REQUEST,generation=generation)
    final_context=_context(dsn,user,final)
    assert final_context.approach_projection is None and final_context.subjective_projection is None
    assert "Explicit user preference: response length short." in final_context.messages[0].content
    assert call(dsn,read_relationship_state,actor(user),instance).preferences==prefs
    assert call(dsn,read_expectation,actor(user),instance,"daily walk") is None
    assert not any(row["usable"] for row in _suitability(dsn,user,instance))
    _baseline_mood(_mood(dsn,user,instance))
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("""SELECT count(*) FROM goal_records
                               WHERE user_id=%s AND instance_id=%s""",(user,instance)).fetchone()==(0,)
    assert tick(dsn,consumers).retry_pending==0


def test_integrated_affect_cognition_relationship_and_conversation(dsn):
    _exercise(dsn,RecordingGateway(FixedGateway()),[])


def test_adapted_application_offer_and_started_speech_share_source_withdrawal_gate(dsn):
    from persona_agent.application_auth import authenticate_application
    from persona_agent.application_host import _offer
    from persona_agent.speech_output_state import prepare_speech_clip,acknowledge_speech_clip
    from test_mvp07a_application import provision
    from test_phase5_speech_output import ack,clip_command
    consumers,user,instance,_,first,second,revision=learned(dsn)
    original=first[2]
    saved=link_memory(dsn,user,instance,original.conversation_id,original.turn_id)

    credential=provision(dsn,user,instance)
    identity=call(dsn,authenticate_application,credential.token)
    source=turn(dsn,user,instance,credential.conversation_id,REQUEST)
    app=call(dsn,respond_to_text,identity.actor,source.turn_id,FixedGateway())
    assert call(dsn,_offer,identity,app)["type"]=="reply"

    spoken=_new(dsn,user,instance,REQUEST)
    voice=call(dsn,respond_to_text,actor(user),spoken.turn_id,FixedGateway())
    clip=call(dsn,prepare_speech_clip,actor(user),clip_command(voice.response_id))
    for status in ("QUEUED","STARTED"):
        call(dsn,acknowledge_speech_clip,actor(user),ack(clip,status))
    with psycopg.connect(dsn,autocommit=True) as conn:
        rows=conn.execute("""SELECT approach_revision_id FROM conversation_response_lineage
                             WHERE response_id=ANY(%s::uuid[])""",
                          ([app.response_id,voice.response_id],)).fetchall()
        assert rows==[(revision["revision_id"],)]*2
    invalidate(dsn,user,instance,saved,"RETRACT")
    with pytest.raises(InvalidatedResponse):
        call(dsn,_offer,identity,app)
    with pytest.raises(InvalidatedResponse):
        call(dsn,acknowledge_text_delivery,identity.actor,app.response_id)
    with pytest.raises(InvalidatedResponse):
        call(dsn,lookup_response,actor(user),spoken.turn_id)
    result=call(dsn,acknowledge_speech_clip,actor(user),ack(clip,"PLAYED"))
    assert not result.response_delivered
    assert observe(dsn,user,instance,app) is None and observe(dsn,user,instance,voice) is None
    assert not any(row["usable"] for row in _suitability(dsn,user,instance))
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("""SELECT count(*) FROM conversation_responses
                               WHERE response_id=ANY(%s::uuid[]) AND delivery_status='GENERATED'""",
                            ([app.response_id,voice.response_id],)).fetchone()==(2,)


@pytest.mark.skipif(not os.environ.get("P2F26_LIVE_REPORT"),
                    reason="Set P2F26_LIVE_REPORT for the synthetic Ollama observational probe")
def test_live_p2f26_observational(dsn):
    from persona_agent.model_gateway import OllamaChatGateway
    gateway=RecordingGateway(OllamaChatGateway(
        model=os.environ["ACCEPTANCE_MODEL"],
        base_url=os.environ.get("ACCEPTANCE_OLLAMA_URL","http://127.0.0.1:11434"),
        timeout_seconds=180,
    ))
    records=[]
    result={"model":gateway.gateway.model,"synthetic":True,
            "training":"fixed delivered replies and exact synthetic user feedback; Cognitive fixture",
            "contract_passed":False,"behavioral_accepted":None,"review_items":records,
            "timings":"gateway call observations only; not p50/p95 or matched host benchmark"}
    try:
        _exercise(dsn,gateway,records)
        result["contract_passed"]=True
    finally:
        output=Path(os.environ["P2F26_LIVE_REPORT"])
        output.parent.mkdir(parents=True,exist_ok=True)
        output.write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
