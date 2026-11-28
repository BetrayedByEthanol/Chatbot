"""P2-F2.3: actual final text ACK, private observation and control fences."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from uuid import uuid4

import pytest
psycopg=pytest.importorskip("psycopg")

from persona_agent.approach_evidence import describe_approach,read_delivered_approach
from persona_agent.conversation import (
    prepare_text_context,commit_text_response,acknowledge_text_delivery,
)
from persona_agent.conversation_contracts import ModelReply,InvalidatedResponse
from persona_agent.runtime import PermissionDenied
from persona_agent.speech_output_state import prepare_speech_clip,acknowledge_speech_clip
from test_phase2_affect import actor,call,seed,turn
from test_p2f11_predictive_admission import set_enabled,reset
from test_phase5_speech_output import clip_command,ack
from workflow_evidence_helpers import link_memory,invalidate


def generate(dsn,user,source,text,*,model_generated=True):
    context=call(dsn,prepare_text_context,actor(user),source.turn_id)
    return call(dsn,commit_text_response,actor(user),context,
                ModelReply(model_id="approach-fixture",text=text),model_generated=model_generated)


def observe(dsn,user,instance,response):
    return call(dsn,read_delivered_approach,actor(user),instance,response.response_id)


def deliver(dsn,user,response):
    return call(dsn,acknowledge_text_delivery,actor(user),response.response_id)


def count(dsn,response):
    with psycopg.connect(dsn,autocommit=True) as conn:
        return conn.execute("""SELECT count(*) FROM conversation_approach_observations
                               WHERE response_id=%s""",(response.response_id,)).fetchone()[0]


@pytest.mark.parametrize("size,band",[(1,"SHORT"),(240,"SHORT"),(241,"MEDIUM"),
                                       (800,"MEDIUM"),(801,"LONG"),(12000,"LONG")])
def test_length_band_boundaries(size,band):
    desc=describe_approach("Explain rain.","ä"*size)
    assert desc.character_count==size and desc.length_band==band
    assert desc.request_kind=="EXPLANATION_REQUEST"


@pytest.mark.parametrize("text,structure",[
    ("1. First\n2. Second","NUMBERED_LIST"),
    ("Ordinary prose.","NO_NUMBERED_LIST"),
    ("1. Only one line","UNKNOWN"),
    ("2. First\n3. Second","UNKNOWN"),
    ("\x60\x60\x60\n1. First\n2. Second\n\x60\x60\x60","UNKNOWN"),
    ('"1. First\n2. Second"',"UNKNOWN"),
    ("> 1. First\n> 2. Second","UNKNOWN"),
])
def test_surface_structure_and_unknown_request(text,structure):
    assert describe_approach("Hello.",text).structure==structure
    assert describe_approach("Hello.",text).request_kind=="UNKNOWN"
    assert describe_approach("How do I plant basil?",text).request_kind=="HOW_TO_REQUEST"


def test_final_delivery_is_correlated_and_idempotent(dsn):
    user,instance,other=seed(dsn,second=True)
    set_enabled(dsn,user,instance,0,True)
    source=turn(dsn,user,instance,uuid4(),"How do I plant basil?")
    response=generate(dsn,user,source,"1. Sow the seeds.\n2. Water gently.")
    assert response.delivery_status=="GENERATED"
    assert count(dsn,response)==0
    assert observe(dsn,user,instance,response) is None
    with ThreadPoolExecutor(max_workers=2) as pool:
        a=pool.submit(deliver,dsn,user,response)
        b=pool.submit(deliver,dsn,user,response)
        results=[a.result(),b.result()]
    assert all(r.delivery_status=="DELIVERED" for r in results)
    assert sum(r.replayed for r in results)==1
    evidence=observe(dsn,user,instance,response)
    assert evidence is not None
    assert evidence.source_turn_id==source.turn_id and evidence.source_event_id==source.event_id
    assert evidence.conversation_id==source.conversation_id
    assert evidence.request_kind=="HOW_TO_REQUEST" and evidence.structure=="NUMBERED_LIST"
    assert evidence.origin=="MODEL_FINAL" and evidence.method_version==1
    assert evidence.character_count==len(response.text)
    assert evidence.response_sha256==sha256(response.text.encode()).hexdigest()
    assert count(dsn,response)==1
    assert deliver(dsn,user,response).replayed
    assert observe(dsn,user,instance,response)==evidence
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("""SELECT event_type,trust_level,payload->>'response_id'
                               FROM events WHERE event_id=%s""",
                            (evidence.delivery_event_id,)).fetchone()==(
                                "conversation.response.delivered.v1","AUTHENTICATED_USER",str(response.response_id))
    assert observe(dsn,user,other,response) is None
    foreign,_,_=seed(dsn)
    with pytest.raises(PermissionDenied):
        observe(dsn,foreign,instance,response)


def test_host_enforced_reply_measured_not_original_model_text(dsn):
    user,instance,_=seed(dsn)
    set_enabled(dsn,user,instance,0,True)
    source=turn(dsn,user,instance,uuid4(),"Please don't ask me any questions.")
    original="1. First choice?\n2. Second choice?\n"+("Additional detail. "*60)
    response=generate(dsn,user,source,original)
    assert response.text=="Understood. No questions for now."
    deliver(dsn,user,response)
    evidence=observe(dsn,user,instance,response)
    assert evidence is not None and evidence.origin=="HOST_ADJUSTED"
    assert evidence.length_band=="SHORT" and evidence.structure=="NO_NUMBERED_LIST"
    assert evidence.character_count==len(response.text)
    assert evidence.response_sha256==sha256(response.text.encode()).hexdigest()
    assert evidence.request_kind=="UNKNOWN"


@pytest.mark.parametrize("action",["NO_CONTROL","PRE_ENABLE","DISABLE_BEFORE_COMMIT",
                                    "DISABLE_BEFORE_ACK","TOGGLE_BEFORE_ACK","RESET_BEFORE_ACK"])
def test_learning_control_excludes_stale_or_disabled_capture_without_blocking_text(dsn,action):
    user,instance,_=seed(dsn)
    if action not in ("NO_CONTROL","PRE_ENABLE"):
        set_enabled(dsn,user,instance,0,True)
    source=turn(dsn,user,instance,uuid4(),"Explain rain.")
    if action=="PRE_ENABLE":
        set_enabled(dsn,user,instance,0,True)
    context=call(dsn,prepare_text_context,actor(user),source.turn_id)
    if action=="DISABLE_BEFORE_COMMIT":
        set_enabled(dsn,user,instance,1,False)
    response=call(dsn,commit_text_response,actor(user),context,
                  ModelReply(model_id="approach-fixture",text="Water condenses."),model_generated=True)
    if action in ("DISABLE_BEFORE_ACK","TOGGLE_BEFORE_ACK"):
        set_enabled(dsn,user,instance,1,False)
        if action=="TOGGLE_BEFORE_ACK":
            set_enabled(dsn,user,instance,2,True)
    elif action=="RESET_BEFORE_ACK":
        reset(dsn,user,instance,1)
    assert deliver(dsn,user,response).delivery_status=="DELIVERED"
    assert count(dsn,response)==0 and observe(dsn,user,instance,response) is None


def test_reenable_preserves_current_generation_but_reset_excludes_old_evidence(dsn):
    user,instance,_=seed(dsn)
    set_enabled(dsn,user,instance,0,True)
    source=turn(dsn,user,instance,uuid4(),"Explain rain.")
    response=generate(dsn,user,source,"Water condenses.")
    deliver(dsn,user,response)
    previous=observe(dsn,user,instance,response)
    assert previous is not None
    set_enabled(dsn,user,instance,1,False)
    assert observe(dsn,user,instance,response) is None
    set_enabled(dsn,user,instance,2,True)
    assert observe(dsn,user,instance,response)==previous
    reset(dsn,user,instance,3)
    assert observe(dsn,user,instance,response) is None and count(dsn,response)==1
    later=turn(dsn,user,instance,uuid4(),"Explain snow.")
    newest=generate(dsn,user,later,"Water freezes.")
    deliver(dsn,user,newest)
    assert observe(dsn,user,instance,newest).reset_generation==1


@pytest.mark.parametrize("when",["BEFORE_ACK","AFTER_ACK"])
def test_source_withdrawal_invalidates_evidence(dsn,when):
    user,instance,_=seed(dsn)
    set_enabled(dsn,user,instance,0,True)
    source=turn(dsn,user,instance,uuid4(),"Explain rain.")
    response=generate(dsn,user,source,"Water condenses.")
    saved=link_memory(dsn,user,instance,source.conversation_id,source.turn_id)
    if when=="AFTER_ACK":
        deliver(dsn,user,response)
        assert observe(dsn,user,instance,response) is not None
    invalidate(dsn,user,instance,saved,"RETRACT")
    if when=="BEFORE_ACK":
        with pytest.raises(InvalidatedResponse):
            deliver(dsn,user,response)
    assert observe(dsn,user,instance,response) is None
    assert count(dsn,response)==(1 if when=="AFTER_ACK" else 0)


def test_superseded_text_ack_does_not_create_new_evidence(dsn):
    user,instance,_=seed(dsn)
    set_enabled(dsn,user,instance,0,True)
    conv=uuid4()
    source=turn(dsn,user,instance,conv,"Explain rain.")
    response=generate(dsn,user,source,"Water condenses.")
    turn(dsn,user,instance,conv,"Explain snow.")
    # Existing trusted local ACK can retain historical delivery. Do not
    # turn that into a new current approach observation.
    deliver(dsn,user,response)
    assert count(dsn,response)==0


def test_nonmodel_and_multiturn_routes_abstain(dsn):
    user,instance,_=seed(dsn)
    set_enabled(dsn,user,instance,0,True)
    conv=uuid4()
    source=turn(dsn,user,instance,conv,"Explain rain.")
    direct=generate(dsn,user,source,"Water condenses.",model_generated=False)
    deliver(dsn,user,direct)
    assert count(dsn,direct)==0
    later=turn(dsn,user,instance,conv,"Explain snow.")
    response=generate(dsn,user,later,"Water freezes.")
    deliver(dsn,user,response)
    assert count(dsn,response)==0


def test_speech_delivery_and_later_text_replay_do_not_create_text_evidence(dsn):
    user,instance,_=seed(dsn)
    set_enabled(dsn,user,instance,0,True)
    source=turn(dsn,user,instance,uuid4(),"Explain rain.")
    response=generate(dsn,user,source,"Water condenses.")
    clip=call(dsn,prepare_speech_clip,actor(user),clip_command(response.response_id))
    for status in ("QUEUED","STARTED","PLAYED"):
        result=call(dsn,acknowledge_speech_clip,actor(user),ack(clip,status))
    assert result.response_delivered
    assert count(dsn,response)==0
    assert deliver(dsn,user,response).replayed
    assert count(dsn,response)==0 and observe(dsn,user,instance,response) is None


def test_delivery_and_observation_roll_back_together(dsn,monkeypatch):
    from persona_agent import approach_evidence
    user,instance,_=seed(dsn)
    set_enabled(dsn,user,instance,0,True)
    source=turn(dsn,user,instance,uuid4(),"Explain rain.")
    response=generate(dsn,user,source,"Water condenses.")
    original=approach_evidence.record_delivered_approach
    def fail_after_record(*args,**kwargs):
        assert original(*args,**kwargs)
        raise RuntimeError("injected observation failure")
    monkeypatch.setattr(approach_evidence,"record_delivered_approach",fail_after_record)
    with pytest.raises(RuntimeError,match="injected observation failure"):
        deliver(dsn,user,response)
    assert count(dsn,response)==0
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT delivery_status FROM conversation_responses WHERE response_id=%s",
                            (response.response_id,)).fetchone()==("GENERATED",)
    monkeypatch.setattr(approach_evidence,"record_delivered_approach",original)
    deliver(dsn,user,response)
    assert count(dsn,response)==1
