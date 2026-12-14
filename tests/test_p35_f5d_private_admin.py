"""Authenticated private-state correction, owner provenance and consent regressions."""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

import pytest
psycopg=pytest.importorskip("psycopg")

from persona_agent.application_contracts import InspectionContent as C
from persona_agent.application_host import AuthenticatedTextApplication
from persona_agent.application_auth import revoke_application_session
from persona_agent.lifecycle import TrustedPlatformActor,SwitchPersonaCommand,switch_persona
from persona_agent.memory import admit_memory,search_memories,amend_memory
from persona_agent.private_inspection import inspect_private_state
from persona_agent.inspection_consent import revoke_inspection_consent
from persona_agent.conversation import prepare_text_context,commit_text_response
from persona_agent.conversation_contracts import ModelReply,StaleHistoricalContext
from persona_agent.runtime import PermissionDenied
from test_phase1_conversation import seed,call,actor,FakeGateway
from test_phase2_memory import turn,candidate,correction
from test_mvp07a_application import provision,invoke
from test_p35_f5c1_operational_admin import change,preview,approve,receipt,read
from test_p35_f2b_private_diagnostics import private_token,read as private_read
from test_p35_f1_inspection import snapshot,operator
from test_p35_f2a_developer_cli import credential
from test_phase0_operations import isolate_operation_queue


def saved_memory(dsn,uid,iid,conv):
    source=turn(dsn,uid,iid,conv,"My favorite drink is tea.")
    saved=call(dsn,admit_memory,actor(uid),candidate(iid,conv,source))
    return source,saved


def test_retraction_uses_exact_owner_revision_and_preserves_consent(dsn):
    uid,iid=seed(dsn)
    foreign,other=seed(dsn)
    cred=provision(dsn,uid,iid)
    sibling=provision(dsn,uid,iid)
    stranger=provision(dsn,foreign,other)
    app=AuthenticatedTextApplication(dsn,FakeGateway())
    source,saved=saved_memory(dsn,uid,iid,cred.conversation_id)
    _,_,grant,inspector=private_token(dsn,uid,iid,C.MEMORY,app=cred)
    assert private_read(dsn,inspector,iid,"memory")["records"][0]["content"]["value_text"]=="tea"
    assert read(app,cred,"MEMORY",saved.memory_id)["target"]["current"]
    with pytest.raises(PermissionDenied):
        call(dsn,inspect_private_state,cred.token,iid,"memory")
    before=snapshot(dsn,uid)
    p=preview(app,cred,change("RETRACT_MEMORY",saved.memory_id,1))
    assert p["status"]=="PENDING" and p["expected_version_matches"]
    assert set(p["target"])=={"target_id","version","status","current","erasure_status","erasure_requested_version","erasure_review_revision","erasure_review_blocker"}
    assert snapshot(dsn,uid)==before
    assert receipt(app,cred,p)["status"]=="PENDING"
    for wrong in (sibling,stranger,inspector):
        assert approve(app,wrong,p)["code"]=="NOT_AUTHORIZED"
    assert approve(app,cred,p,approval_sha256="0"*64)["code"]=="NOT_AUTHORIZED"
    assert read(app,stranger,"MEMORY",saved.memory_id)["code"]=="NOT_AUTHORIZED"
    assert preview(app,cred,change("RETRACT_MEMORY",saved.memory_id,2),p["request_id"])["code"]=="CONFLICT"
    result=approve(app,cred,p)
    assert result["result_status"]=="RETRACTED" and result["result_version"]==2
    assert not result["execution_authorized"] and not result["erasure_confirmed"]
    assert approve(app,cred,p)["replayed"]
    assert receipt(app,cred,p)==result
    assert call(dsn,search_memories,actor(uid),iid,"favorite drink")==()
    page=private_read(dsn,inspector,iid,"memory")
    assert page["records"][0]["content"] is None and page["records"][0]["version"]==2
    call(dsn,revoke_inspection_consent,operator(uid),grant.grant_id)
    with pytest.raises(PermissionDenied):
        private_read(dsn,inspector,iid,"memory")
    assert read(app,cred,"MEMORY",saved.memory_id)["target"]["status"]=="RETRACTED"
    with psycopg.connect(dsn,autocommit=True) as conn:
        old,new=conn.execute("""SELECT version,source_turn_id,source_quote,admin_approval_id,action
                     FROM memory_revisions WHERE memory_id=%s ORDER BY version""",(saved.memory_id,)).fetchall()
        assert old[1:3]==new[1:3] and new[1]==source.turn_id
        assert new[0]==2 and str(new[3])==p["request_id"] and new[4]=="RETRACT"
        e=conn.execute("""SELECT e.event_type,e.trust_level,e.payload FROM events e
                          JOIN outbox o ON o.event_id=e.event_id WHERE e.event_id=%s""",
                       (result["event_id"],)).fetchone()
        assert e[:2]==("memory.admin.retracted.v1","AUTHENTICATED_USER")
        assert "evidence_turn_id" not in e[2] and e[2]["prior_source_turn_id"]==str(source.turn_id)
        assert e[2]["admin_approval_id"]==p["request_id"]
        assert conn.execute("SELECT count(*) FROM conversation_turns WHERE user_id=%s",(uid,)).fetchone()==(1,)
    assert snapshot(dsn,uid)[:2]==before[:2]


def test_correction_requires_newer_exact_same_slot_in_session(dsn):
    uid,iid=seed(dsn)
    cred=provision(dsn,uid,iid)
    app=AuthenticatedTextApplication(dsn,FakeGateway())
    source,saved=saved_memory(dsn,uid,iid,cred.conversation_id)
    def proposed(t,version=1):
        return {**change("CORRECT_MEMORY_FROM_TURN",saved.memory_id,version),"evidence_turn_id":str(t.turn_id)}
    p=preview(app,cred,proposed(source))
    assert approve(app,cred,p)["code"]=="NOT_AUTHORIZED"
    unrelated=turn(dsn,uid,iid,cred.conversation_id,"My favorite color is red.")
    assert approve(app,cred,preview(app,cred,proposed(unrelated)))["code"]=="NOT_AUTHORIZED"
    outside=turn(dsn,uid,iid,uuid4(),"My favorite drink is coffee.")
    assert preview(app,cred,proposed(outside))["code"]=="NOT_AUTHORIZED"
    newer=turn(dsn,uid,iid,cred.conversation_id,"My favorite drink is coffee.")
    assert preview(app,cred,{**proposed(newer),"new_value":"invented"})["code"]=="INVALID_REQUEST"
    assert preview(app,cred,{**proposed(newer),"confidence":1})["code"]=="INVALID_REQUEST"
    p=preview(app,cred,proposed(newer))
    assert p["status"]=="PENDING" and "value_text" not in p["target"]
    corrected=approve(app,cred,p)
    assert corrected["result_status"]=="ACTIVE" and corrected["result_version"]==2
    assert approve(app,cred,p)["replayed"]
    hits=call(dsn,search_memories,actor(uid),iid,"favorite drink")
    assert len(hits)==1 and hits[0].value_text=="coffee" and hits[0].source_turn_id==newer.turn_id
    _,_,_,inspector=private_token(dsn,uid,iid,C.MEMORY,app=cred)
    assert private_read(dsn,inspector,iid,"memory")["records"][0]["content"]["value_text"]=="coffee"
    assert approve(app,cred,preview(app,cred,proposed(newer)))["code"]=="CONFLICT"
    with psycopg.connect(dsn,autocommit=True) as conn:
        row=conn.execute("""SELECT source_turn_id,value_text,admin_approval_id,event_id
                            FROM memory_revisions WHERE memory_id=%s AND version=2""",
                         (saved.memory_id,)).fetchone()
        assert row[:2]==(newer.turn_id,"coffee") and str(row[2])==p["request_id"]
        assert str(row[3])==corrected["event_id"]
        assert conn.execute("SELECT count(*) FROM conversation_turns WHERE user_id=%s",(uid,)).fetchone()==(4,)


def test_retraction_and_erasure_request_are_distinct_owner_results(dsn):
    uid,iid=seed(dsn)
    cred=provision(dsn,uid,iid)
    app=AuthenticatedTextApplication(dsn,FakeGateway())
    source,saved=saved_memory(dsn,uid,iid,cred.conversation_id)
    p=preview(app,cred,change("REQUEST_MEMORY_ERASURE",saved.memory_id,1))
    assert approve(app,cred,p)["code"]=="CONFLICT"
    p=preview(app,cred,change("RETRACT_MEMORY",saved.memory_id,1))
    assert approve(app,cred,p)["result_status"]=="RETRACTED"
    p=preview(app,cred,change("REQUEST_MEMORY_ERASURE",saved.memory_id,2))
    result=approve(app,cred,p)
    assert result["result_status"]=="ERASURE_PENDING" and result["current_status"]=="RETRACTED"
    assert result["result_version"]==result["current_version"]==2
    assert not result["erasure_confirmed"]
    assert result["erasure_status"]=="PENDING_RETENTION_REVIEW"
    assert result["erasure_requested_version"]==2
    assert approve(app,cred,p)["replayed"]
    assert approve(app,cred,preview(app,cred,change("REQUEST_MEMORY_ERASURE",saved.memory_id,2)))["code"]=="CONFLICT"
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT count(*) FROM memory_revisions WHERE memory_id=%s",
                            (saved.memory_id,)).fetchone()==(2,)
        assert conn.execute("SELECT count(*) FROM conversation_turns WHERE turn_id=%s",
                            (source.turn_id,)).fetchone()==(1,)
        assert conn.execute("SELECT status FROM memory_erasure_requests WHERE memory_id=%s",
                            (saved.memory_id,)).fetchone()==("PENDING_RETENTION_REVIEW",)
        with pytest.raises(psycopg.Error):
            conn.execute("DELETE FROM memory_erasure_requests WHERE memory_id=%s",(saved.memory_id,))


def test_reflection_rejection_invalidates_intention_without_fact_promotion(dsn):
    from test_phase2_cognition import seed as cognitive_seed,turns,claim,platform,FixedCognition
    from persona_agent.cognitive_engine import (
        schedule_cognition,run_cognition,list_cognitive_proposals,list_eligible_cognitive_intentions,
    )
    uid,iid,_=cognitive_seed(dsn)
    cred=provision(dsn,uid,iid)
    app=AuthenticatedTextApplication(dsn,FakeGateway())
    turns(dsn,uid,iid,cred.conversation_id,4)
    scheduled=call(dsn,schedule_cognition,platform(uid),cred.conversation_id,iid,1)
    lease=claim(dsn)
    assert lease.operation_id==scheduled.operation_id
    call(dsn,run_cognition,lease,FixedCognition())
    rows=call(dsn,list_cognitive_proposals,actor(uid),iid)
    intent=next(r for r in rows if r["kind"]=="INTENTION")
    rid=intent["reflection_id"]
    assert call(dsn,list_eligible_cognitive_intentions,actor(uid),iid)
    _,_,_,inspector=private_token(dsn,uid,iid,C.COGNITION,app=cred)
    page=private_read(dsn,inspector,iid,"thoughts")
    target=next(r for r in page["records"] if r["reflection_id"]==rid)
    assert target["review_version"]==1 and target["content"]["epistemic_status"]=="MODEL_INTERPRETED"
    p=preview(app,cred,change("REJECT_REFLECTION",rid,1))
    assert "content" not in p["target"]
    result=approve(app,cred,p)
    assert result["result_status"]=="REJECTED" and result["result_version"]==2
    assert approve(app,cred,p)["replayed"]
    assert call(dsn,list_eligible_cognitive_intentions,actor(uid),iid)==()
    assert all(r["reflection_id"]!=rid for r in call(dsn,list_cognitive_proposals,actor(uid),iid))
    target=next(r for r in private_read(dsn,inspector,iid,"thoughts")["records"] if r["reflection_id"]==rid)
    assert target["review_version"]==2 and target["content"] is None
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT review_status,epistemic_status FROM cognitive_reflections WHERE reflection_id=%s",
                            (rid,)).fetchone()==("REJECTED","MODEL_INTERPRETED")
        assert conn.execute("SELECT count(*) FROM memory_records WHERE user_id=%s",(uid,)).fetchone()==(0,)
        assert conn.execute("SELECT count(*) FROM goal_records WHERE user_id=%s",(uid,)).fetchone()==(0,)
        assert conn.execute("SELECT count(*) FROM cognitive_admin_rejections WHERE reflection_id=%s",
                            (rid,)).fetchone()==(1,)

    # Repeating the rejected root intention with new eligible input must
    # commit the entire batch, not link to the rejected row and trip the
    # deferred ancestry fence. An unrelated valid repeat still links.
    from test_p2f12_contextual_expectations import stage,available_cognitive_slots
    original_hypothesis=next(r for r in rows if r["kind"]=="HYPOTHESIS")
    with available_cognitive_slots(dsn,uid,iid,1):
        _,sources,lease=stage(dsn,uid,iid,"Garden progress was discussed again.")
        committed=call(dsn,run_cognition,lease,FixedCognition())
        assert (committed.reflection_count,committed.intention_count)==(2,1)
        repeated={r["kind"]:r for r in call(dsn,list_cognitive_proposals,actor(uid),iid)
                  if r["evidence_turn_id"]==sources[0].turn_id}
        fresh_intention=repeated["INTENTION"]
        child=repeated["HYPOTHESIS"]
        assert fresh_intention["reflection_id"]!=rid
        assert fresh_intention["related_reflection_id"] is None
        assert child["related_reflection_id"]==original_hypothesis["reflection_id"]
        assert {r["reflection_id"] for r in call(dsn,list_eligible_cognitive_intentions,actor(uid),iid)}=={fresh_intention["reflection_id"]}

        # Reject the latest non-root hypothesis while its older parent is
        # still eligible. The next repeat must select the eligible parent,
        # not the rejected child.
        p=preview(app,cred,change("REJECT_REFLECTION",child["reflection_id"],1))
        assert approve(app,cred,p)["result_status"]=="REJECTED"
        _,sources,lease=stage(dsn,uid,iid,"Garden progress was considered anew.")
        committed=call(dsn,run_cognition,lease,FixedCognition(intention=False))
        assert committed.reflection_count==1 and not committed.replayed
        latest=next(r for r in call(dsn,list_cognitive_proposals,actor(uid),iid)
                    if r["evidence_turn_id"]==sources[0].turn_id)
        assert latest["related_reflection_id"]==original_hypothesis["reflection_id"]
        assert latest["confidence"]==original_hypothesis["confidence"]
        with psycopg.connect(dsn,autocommit=True) as conn:
            assert conn.execute("""SELECT related_reflection_id FROM cognitive_reflections
                WHERE reflection_id=%s""",(child["reflection_id"],)).fetchone()==(original_hypothesis["reflection_id"],)
            assert conn.execute("""SELECT review_status,review_version FROM cognitive_reflections
                WHERE reflection_id=%s""",(rid,)).fetchone()==("REJECTED",2)


def test_dismiss_estimate_does_not_change_mood_or_infer_opposite(dsn):
    from test_phase2_affect import register,tick,turn as affect_turn
    from persona_agent.emotion_state import read_emotion_state
    consumers=register(dsn)
    uid,iid=seed(dsn)
    cred=provision(dsn,uid,iid)
    app=AuthenticatedTextApplication(dsn,FakeGateway())
    affect_turn(dsn,uid,iid,cred.conversation_id,"I'm sad.")
    affect_turn(dsn,uid,iid,cred.conversation_id,"I'm happy.")
    tick(dsn,consumers)
    before=call(dsn,read_emotion_state,actor(uid),iid)
    assert before.tentative_user_affect=="HAPPY"
    _,_,_,inspector=private_token(dsn,uid,iid,C.AFFECT,app=cred)
    view=private_read(dsn,inspector,iid,"emotions")
    cue=view["tentative_user_affect"]
    assert cue["review_version"]==1 and cue["label"]=="HAPPY"
    rid=cue["appraisal_id"]
    p=preview(app,cred,change("DISMISS_AFFECT",rid,1))
    assert "label" not in p["target"]
    result=approve(app,cred,p)
    assert result["result_status"]=="DISMISSED" and result["result_version"]==2
    assert approve(app,cred,p)["replayed"]
    after=call(dsn,read_emotion_state,actor(uid),iid)
    assert after.tentative_user_affect is None and after.version==before.version
    assert private_read(dsn,inspector,iid,"emotions")["tentative_user_affect"] is None
    assert approve(app,cred,preview(app,cred,change("DISMISS_AFFECT",rid,1)))["code"]=="CONFLICT"
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT count(*) FROM emotion_appraisals WHERE user_id=%s",(uid,)).fetchone()==(2,)
        assert conn.execute("SELECT user_affect_label FROM emotion_appraisals WHERE appraisal_id=%s",
                            (rid,)).fetchone()==("HAPPY",)
        assert conn.execute("SELECT count(*) FROM emotion_admin_dismissals WHERE appraisal_id=%s",
                            (rid,)).fetchone()==(1,)
    affect_turn(dsn,uid,iid,cred.conversation_id,"I'm excited.")
    tick(dsn,consumers)
    assert call(dsn,read_emotion_state,actor(uid),iid).tentative_user_affect=="EXCITED"


def test_retraction_receipt_failure_rollback_and_concurrent_replay(dsn,monkeypatch):
    uid,iid=seed(dsn)
    cred=provision(dsn,uid,iid)
    app=AuthenticatedTextApplication(dsn,FakeGateway())
    _,saved=saved_memory(dsn,uid,iid,cred.conversation_id)
    p=preview(app,cred,change("RETRACT_MEMORY",saved.memory_id,1))
    def fail(*args,**kwargs):
        raise RuntimeError("test rollback")
    with monkeypatch.context() as m:
        m.setattr("persona_agent.operational_admin._receipt",fail)
        assert approve(app,cred,p)["code"]=="INTERNAL_ERROR"
    assert read(app,cred,"MEMORY",saved.memory_id)["target"]["status"]=="ACTIVE"
    assert receipt(app,cred,p)["status"]=="PENDING"
    barrier=Barrier(2)
    def submit():
        barrier.wait(timeout=10)
        return approve(app,cred,p)
    with ThreadPoolExecutor(max_workers=2) as workers:
        futures=[workers.submit(submit) for _ in range(2)]
        results=[f.result(timeout=30) for f in futures]
    assert sorted(r["replayed"] for r in results)==[False,True]
    assert results[0]["event_id"]==results[1]["event_id"]


def test_revoked_session_and_changed_generation_cannot_approve_private_request(dsn):
    uid,iid,other=seed(dsn,two=True)
    cred=provision(dsn,uid,iid)
    app=AuthenticatedTextApplication(dsn,FakeGateway())
    _,saved=saved_memory(dsn,uid,iid,cred.conversation_id)
    p=preview(app,cred,change("RETRACT_MEMORY",saved.memory_id,1))
    call(dsn,revoke_application_session,TrustedPlatformActor(user_id=uid,source_id="test.operator"),cred.session_id)
    assert approve(app,cred,p)["code"]=="NOT_AUTHORIZED"
    fresh=provision(dsn,uid,iid)
    assert approve(app,fresh,p)["code"]=="NOT_AUTHORIZED"
    q=preview(app,fresh,change("RETRACT_MEMORY",saved.memory_id,1))
    call(dsn,switch_persona,actor(uid),SwitchPersonaCommand(
        expected_instance_id=iid,target_instance_id=other,expected_generation=1,idempotency_key=str(uuid4())))
    assert approve(app,fresh,q)["code"]=="NOT_AUTHORIZED"
    assert call(dsn,search_memories,actor(uid),iid,"favorite drink")[0].value_text=="tea"


@pytest.mark.parametrize("extra",[
    {"instance_id":str(uuid4())},{"user_id":str(uuid4())},{"new_value":"invented"},
    {"confidence":1},{"epistemic_status":"VERIFIED"},{"mood":1},
])
def test_untrusted_private_authority_fields_rejected(dsn,extra):
    uid,iid=seed(dsn)
    cred=provision(dsn,uid,iid)
    app=AuthenticatedTextApplication(dsn,FakeGateway())
    assert preview(app,cred,{**change("RETRACT_MEMORY",uuid4(),1),**extra})["code"]=="INVALID_REQUEST"


def test_retraction_rejects_already_prepared_memory_context(dsn):
    uid,iid=seed(dsn)
    cred=provision(dsn,uid,iid)
    app=AuthenticatedTextApplication(dsn,FakeGateway())
    _,saved=saved_memory(dsn,uid,iid,cred.conversation_id)
    request=turn(dsn,uid,iid,uuid4(),"Do you remember my favorite drink?")
    context=call(dsn,prepare_text_context,actor(uid),request.turn_id)
    assert "favorite_drink: tea" in context.messages[0].content
    assert context.historical_fence is not None
    p=preview(app,cred,change("RETRACT_MEMORY",saved.memory_id,1))
    assert approve(app,cred,p)["result_status"]=="RETRACTED"
    with pytest.raises(StaleHistoricalContext):
        call(dsn,commit_text_response,actor(uid),context,ModelReply(model_id="test",text="Tea."))
