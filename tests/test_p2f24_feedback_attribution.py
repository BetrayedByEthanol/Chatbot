"""P2-F2.4: real delivered response, Relationship observer and evidence gates."""
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
psycopg=pytest.importorskip("psycopg")

from persona_agent.approach_feedback import (
    classify_approach_feedback,attribute_feedback,read_approach_feedback,
)
from persona_agent.conversation_contracts import StaleHistoricalContext
from persona_agent.relationship_state import read_relationship_state
from persona_agent.runtime import PermissionDenied
from persona_agent.speech_output_state import prepare_speech_clip,acknowledge_speech_clip
from test_phase2_affect import actor,call,seed,turn,register,tick
from test_p2f11_predictive_admission import set_enabled,reset
from test_p2f23_delivered_approach import generate,deliver,observe
from test_phase5_speech_output import clip_command,ack
from workflow_evidence_helpers import link_memory,invalidate


# Avoid unrelated shared-outbox history in the feedback observer/reset
# tests; preserve the real owner commands, event delivery and assertions.
@pytest.fixture(scope="module")
def dsn(isolated_module_dsn):
    return isolated_module_dsn


def pair(dsn,*,text="1. Sow the seeds.\n2. Water gently.",delivered=True,model_generated=True):
    consumers=register(dsn)
    user,instance,other=seed(dsn,second=True)
    set_enabled(dsn,user,instance,0,True)
    conv=uuid4()
    source=turn(dsn,user,instance,conv,"How do I plant basil?")
    response=generate(dsn,user,source,text,model_generated=model_generated)
    if delivered:
        deliver(dsn,user,response)
    return consumers,user,instance,other,conv,source,response


def read(dsn,user,instance,feedback):
    return call(dsn,read_approach_feedback,actor(user),instance,feedback.turn_id)


def stored(dsn,feedback):
    with psycopg.connect(dsn,autocommit=True) as conn:
        return conn.execute(
            "SELECT count(*) FROM relationship_approach_feedback WHERE feedback_turn_id=%s",
            (feedback.turn_id,)).fetchone()[0]


def events(dsn,feedback):
    with psycopg.connect(dsn,autocommit=True) as conn:
        return conn.execute("""SELECT count(*) FROM events
                               WHERE event_type='relationship.approach_feedback.recorded.v1'
                                 AND causation_id=%s""",
                            (feedback.event_id,)).fetchone()[0]


@pytest.mark.parametrize("text",[
    "", "Would you say that was too long?", "That was too long?",
    'She said "that was too long".', "If that was too long.",
    "That was too long. Can you explain rain?", "That was too long\n",
    "Please keep replies short.", "Hello.", "That was too long"+("."*201),
])
def test_unrecognized_or_nonfeedback_is_not_attribution(text):
    assert classify_approach_feedback(text) is None


@pytest.mark.parametrize("text,length,structure,target,status,outcome,direction",[
    ("That was too long.","SHORT","NUMBERED_LIST","RESPONSE_LENGTH","ATTRIBUTED","NEGATIVE","SHORTER"),
    ("That answer was too short.","LONG","UNKNOWN","RESPONSE_LENGTH","ATTRIBUTED","NEGATIVE","LONGER"),
    ("That was the right length.","MEDIUM","UNKNOWN","RESPONSE_LENGTH","ATTRIBUTED","POSITIVE","NONE"),
    ("I prefer these shorter answers.","SHORT","NO_NUMBERED_LIST","RESPONSE_LENGTH","ATTRIBUTED","POSITIVE","NONE"),
    ("I prefer these shorter answers.","LONG","NO_NUMBERED_LIST","RESPONSE_LENGTH","UNKNOWN","UNKNOWN","NONE"),
    ("The numbered steps made it easier to follow.","SHORT","NUMBERED_LIST","RESPONSE_STRUCTURE","ATTRIBUTED","POSITIVE","NONE"),
    ("The numbered steps made it harder to follow.","SHORT","NUMBERED_LIST","RESPONSE_STRUCTURE","ATTRIBUTED","NEGATIVE","NONE"),
    ("The numbered steps made it easier to follow.","SHORT","NO_NUMBERED_LIST","RESPONSE_STRUCTURE","UNKNOWN","UNKNOWN","NONE"),
    ("The numbered steps made it easier to follow.","SHORT","UNKNOWN","RESPONSE_STRUCTURE","UNKNOWN","UNKNOWN","NONE"),
    ("I prefer this answer without numbered steps.","SHORT","NO_NUMBERED_LIST","RESPONSE_STRUCTURE","ATTRIBUTED","POSITIVE","NONE"),
    ("I prefer this answer without numbered steps.","SHORT","NUMBERED_LIST","RESPONSE_STRUCTURE","UNKNOWN","UNKNOWN","NONE"),
    ("That explanation was incorrect.","SHORT","NUMBERED_LIST","CONTENT_ACCURACY","ATTRIBUTED","NEGATIVE","NONE"),
    ("The steps didn’t work.","SHORT","NUMBERED_LIST","TASK_OUTCOME","ATTRIBUTED","NEGATIVE","NONE"),
    ("Thanks.","SHORT","NUMBERED_LIST","UNKNOWN","UNKNOWN","UNKNOWN","NONE"),
    ("That helped.","SHORT","NUMBERED_LIST","UNKNOWN","UNKNOWN","UNKNOWN","NONE"),
    ("That answer was both too long and too short.","SHORT","NUMBERED_LIST","RESPONSE_LENGTH","CONTRADICTORY","CONTRADICTORY","NONE"),
])
def test_reported_target_outcome_and_descriptor_matching(text,length,structure,target,status,outcome,direction):
    signal=classify_approach_feedback(text)
    result=attribute_feedback(signal,length_band=length,structure=structure)
    assert (result.reported_target,result.attribution_status,result.outcome,result.direction)==(
        target,status,outcome,direction)


@pytest.mark.parametrize("text,target,status,outcome,direction",[
    ("The numbered steps made it easier to follow.","RESPONSE_STRUCTURE","ATTRIBUTED","POSITIVE","NONE"),
    ("The numbered steps made it harder to follow.","RESPONSE_STRUCTURE","ATTRIBUTED","NEGATIVE","NONE"),
    ("That was too long.","RESPONSE_LENGTH","ATTRIBUTED","NEGATIVE","SHORTER"),
    ("That was too short.","RESPONSE_LENGTH","ATTRIBUTED","NEGATIVE","LONGER"),
    ("I prefer these shorter answers.","RESPONSE_LENGTH","ATTRIBUTED","POSITIVE","NONE"),
    ("That explanation was incorrect.","CONTENT_ACCURACY","ATTRIBUTED","NEGATIVE","NONE"),
    ("The steps worked.","TASK_OUTCOME","ATTRIBUTED","POSITIVE","NONE"),
    ("Thanks.","UNKNOWN","UNKNOWN","UNKNOWN","NONE"),
    ("I prefer this answer without numbered steps.","RESPONSE_STRUCTURE","UNKNOWN","UNKNOWN","NONE"),
    ("That answer was both too long and too short.","RESPONSE_LENGTH","CONTRADICTORY","CONTRADICTORY","NONE"),
])
def test_actual_feedback_is_linked_and_does_not_change_preferences(dsn,text,target,status,outcome,direction):
    consumers,user,instance,_,conv,source,response=pair(dsn)
    delivery=observe(dsn,user,instance,response)
    assert delivery is not None
    feedback=turn(dsn,user,instance,conv,text)
    assert read(dsn,user,instance,feedback) is None and stored(dsn,feedback)==0
    assert tick(dsn,consumers).retry_pending==0
    result=read(dsn,user,instance,feedback)
    assert result is not None
    assert (result.reported_target,result.attribution_status,result.outcome,result.direction)==(
        target,status,outcome,direction)
    assert result.response_id==response.response_id
    assert result.source_turn_id==source.turn_id and result.feedback_turn_id==feedback.turn_id
    assert result.feedback_event_id==feedback.event_id and result.delivery_event_id==delivery.delivery_event_id
    assert result.origin=="MODEL_FINAL" and result.request_kind=="HOW_TO_REQUEST"
    assert result.length_band==delivery.length_band and result.structure==delivery.structure
    assert result.method_version==1 and result.approach_method_version==delivery.method_version
    assert result.control_version==1 and result.reset_generation==0
    assert call(dsn,read_relationship_state,actor(user),instance).preferences==()
    assert stored(dsn,feedback)==1 and events(dsn,feedback)==1
    assert tick(dsn,consumers).relationship_recorded==0
    assert read(dsn,user,instance,feedback)==result


def test_exact_event_lineage_and_concurrent_observer_retry(dsn):
    consumers,user,instance,other,conv,source,response=pair(dsn)
    feedback=turn(dsn,user,instance,conv,"That was the right length.")
    with ThreadPoolExecutor(max_workers=2) as pool:
        a=pool.submit(tick,dsn,consumers)
        b=pool.submit(tick,dsn,consumers)
        assert a.result().retry_pending==0 and b.result().retry_pending==0
    result=read(dsn,user,instance,feedback)
    assert result is not None
    assert stored(dsn,feedback)==1 and events(dsn,feedback)==1
    with psycopg.connect(dsn,autocommit=True) as conn:
        row=conn.execute("""SELECT e.event_type,e.trust_level,e.causation_id,e.payload,o.event_id
                            FROM events e JOIN outbox o ON o.event_id=e.event_id
                            WHERE e.event_id=%s""",(result.attribution_event_id,)).fetchone()
        assert row[:3]==("relationship.approach_feedback.recorded.v1","TRUSTED_PLATFORM",feedback.event_id)
        assert row[3]["response_id"]==str(response.response_id)
        assert row[3]["epistemic_status"]=="USER_REPORTED" and row[4]==result.attribution_event_id
    assert read(dsn,user,other,feedback) is None
    foreign,_,_=seed(dsn)
    with pytest.raises(PermissionDenied):
        read(dsn,foreign,instance,feedback)


@pytest.mark.parametrize("case",["NO_REPORT","CROSS_CONVERSATION","INTERVENING_INPUT",
                                 "UNDELIVERED","LATE_ACK","NONMODEL","SPEECH"])
def test_missing_or_unqualified_feedback_is_not_admitted(dsn,case):
    consumers,user,instance,_,conv,source,response=pair(
        dsn,delivered=case not in ("UNDELIVERED","LATE_ACK","SPEECH"),
        model_generated=case!="NONMODEL")
    if case=="INTERVENING_INPUT":
        turn(dsn,user,instance,conv,"Continue discussing.")
    elif case=="CROSS_CONVERSATION":
        conv=uuid4()
    elif case=="SPEECH":
        clip=call(dsn,prepare_speech_clip,actor(user),clip_command(response.response_id))
        for status in ("QUEUED","STARTED","PLAYED"):
            result=call(dsn,acknowledge_speech_clip,actor(user),ack(clip,status))
        assert result.response_delivered
    feedback=turn(dsn,user,instance,conv,"Hello." if case=="NO_REPORT" else "That was too long.")
    if case=="LATE_ACK":
        deliver(dsn,user,response)
    assert tick(dsn,consumers).retry_pending==0
    assert read(dsn,user,instance,feedback) is None
    assert stored(dsn,feedback)==0 and events(dsn,feedback)==0


@pytest.mark.parametrize("case",["DISABLED_BEFORE_FEEDBACK","DISABLED_PERIOD",
                                 "DISABLE_BEFORE_OBSERVER","TOGGLE_BEFORE_OBSERVER","RESET_BEFORE_OBSERVER"])
def test_control_version_blocks_delayed_or_disabled_feedback(dsn,case):
    consumers,user,instance,_,conv,source,response=pair(dsn)
    if case in ("DISABLED_BEFORE_FEEDBACK","DISABLED_PERIOD"):
        set_enabled(dsn,user,instance,1,False)
    feedback=turn(dsn,user,instance,conv,"That was too long.")
    if case=="DISABLED_PERIOD":
        set_enabled(dsn,user,instance,2,True)
    elif case in ("DISABLE_BEFORE_OBSERVER","TOGGLE_BEFORE_OBSERVER"):
        set_enabled(dsn,user,instance,1,False)
        if case=="TOGGLE_BEFORE_OBSERVER":
            set_enabled(dsn,user,instance,2,True)
    elif case=="RESET_BEFORE_OBSERVER":
        reset(dsn,user,instance,1)
    assert tick(dsn,consumers).retry_pending==0
    assert read(dsn,user,instance,feedback) is None
    assert stored(dsn,feedback)==0 and events(dsn,feedback)==0
    if case in ("DISABLED_BEFORE_FEEDBACK","DISABLE_BEFORE_OBSERVER"):
        set_enabled(dsn,user,instance,2,True)
        tick(dsn,consumers)
        assert stored(dsn,feedback)==0


def test_later_enabled_feedback_and_current_generation_read_lifecycle(dsn):
    consumers,user,instance,_,conv,source,response=pair(dsn)
    set_enabled(dsn,user,instance,1,False)
    set_enabled(dsn,user,instance,2,True)
    feedback=turn(dsn,user,instance,conv,"That was the right length.")
    assert tick(dsn,consumers).retry_pending==0
    prior=read(dsn,user,instance,feedback)
    assert prior is not None and prior.control_version==3 and prior.reset_generation==0
    set_enabled(dsn,user,instance,3,False)
    assert read(dsn,user,instance,feedback) is None
    set_enabled(dsn,user,instance,4,True)
    assert read(dsn,user,instance,feedback)==prior
    reset(dsn,user,instance,5)
    assert read(dsn,user,instance,feedback) is None
    assert stored(dsn,feedback)==1 and events(dsn,feedback)==1


@pytest.mark.parametrize("target",["ORIGINAL","FEEDBACK"])
@pytest.mark.parametrize("when",["BEFORE_OBSERVER","AFTER_OBSERVER"])
def test_withdrawal_of_either_source_suppresses_attribution(dsn,target,when):
    consumers,user,instance,_,conv,source,response=pair(dsn)
    feedback=turn(dsn,user,instance,conv,"That was too long.")
    saved=link_memory(dsn,user,instance,conv,(source if target=="ORIGINAL" else feedback).turn_id)
    if when=="AFTER_OBSERVER":
        assert tick(dsn,consumers).retry_pending==0
        assert read(dsn,user,instance,feedback) is not None
    invalidate(dsn,user,instance,saved,"RETRACT")
    assert tick(dsn,consumers).retry_pending==0
    assert read(dsn,user,instance,feedback) is None
    assert stored(dsn,feedback)==(1 if when=="AFTER_OBSERVER" else 0)


def test_late_fence_failure_rolls_back_record_event_and_consumer_ack(dsn,monkeypatch):
    from persona_agent import approach_feedback
    consumers,user,instance,_,conv,source,response=pair(dsn)
    feedback=turn(dsn,user,instance,conv,"That was too long.")
    original=approach_feedback.require_current_approach_feedback

    def fail_after_staging(cur,uid,iid,tid):
        original(cur,uid,iid,tid)
        if tid==feedback.turn_id:
            raise StaleHistoricalContext("injected stale attribution")

    monkeypatch.setattr(approach_feedback,"require_current_approach_feedback",fail_after_staging)
    assert tick(dsn,consumers).retry_pending==1
    assert stored(dsn,feedback)==0 and events(dsn,feedback)==0
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT count(*) FROM relationship_observations WHERE source_event_id=%s",
                            (feedback.event_id,)).fetchone()==(0,)
        assert conn.execute("""SELECT status FROM event_deliveries
                               WHERE consumer_id=%s AND event_id=%s""",
                            (consumers[1],feedback.event_id)).fetchone()==("RETRY_PENDING",)
        conn.execute("""UPDATE event_deliveries SET eligible_at=clock_timestamp()-interval '1 second'
                        WHERE consumer_id=%s AND event_id=%s AND status='RETRY_PENDING'""",
                     (consumers[1],feedback.event_id))
    monkeypatch.setattr(approach_feedback,"require_current_approach_feedback",original)
    assert tick(dsn,consumers).retry_pending==0
    assert read(dsn,user,instance,feedback) is not None
    assert stored(dsn,feedback)==1 and events(dsn,feedback)==1


def test_host_adjusted_response_not_original_model_approach(dsn):
    consumers=register(dsn)
    user,instance,_=seed(dsn)
    set_enabled(dsn,user,instance,0,True)
    conv=uuid4()
    source=turn(dsn,user,instance,conv,"Please don't ask me any questions.")
    response=generate(dsn,user,source,"1. First choice?\n2. Second choice?")
    assert response.text=="Understood. No questions for now."
    deliver(dsn,user,response)
    feedback=turn(dsn,user,instance,conv,"The numbered steps made it easier to follow.")
    assert tick(dsn,consumers).retry_pending==0
    evidence=read(dsn,user,instance,feedback)
    assert evidence is not None
    assert evidence.origin=="HOST_ADJUSTED" and evidence.structure=="NO_NUMBERED_LIST"
    assert evidence.reported_target=="RESPONSE_STRUCTURE"
    assert evidence.attribution_status==evidence.outcome=="UNKNOWN"


@pytest.mark.parametrize("target",["ORIGINAL","FEEDBACK"])
def test_expiry_suppresses_previously_admitted_attribution(dsn,target):
    consumers,user,instance,_,conv,source,response=pair(dsn)
    feedback=turn(dsn,user,instance,conv,"That was the right length.")
    saved=link_memory(dsn,user,instance,conv,(source if target=="ORIGINAL" else feedback).turn_id)
    assert tick(dsn,consumers).retry_pending==0
    assert read(dsn,user,instance,feedback) is not None
    invalidate(dsn,user,instance,saved,"EXPIRE")
    assert read(dsn,user,instance,feedback) is None
    assert stored(dsn,feedback)==1 and events(dsn,feedback)==1
