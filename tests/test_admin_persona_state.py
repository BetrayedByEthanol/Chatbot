"""ADM-5A real owner HTTP and privacy evidence; no new inference on reads."""
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
psycopg=pytest.importorskip("psycopg")

from persona_agent.application_contracts import InspectionContent as C
from persona_agent.inspection_consent import revoke_inspection_consent
from persona_agent.conversation import respond_to_text, acknowledge_text_delivery
from persona_agent.application_host import AuthenticatedTextApplication
from test_admin_turns import client_for
from test_admin_http import login
from test_p35_f1_inspection import operator,snapshot
from test_p35_f2a_developer_cli import credential
from test_p35_f2b_private_diagnostics import private_token
from test_phase1_conversation import actor,call,FakeGateway
from test_p35_f5c1_operational_admin import change,preview,approve
from workflow_evidence_helpers import link_memory,invalidate

PATH="/api/v1/admin/persona-state"


def read(client,path,body=None):
    response=client.get(PATH+path) if body is None else client.post(PATH+path,json=body)
    assert response.status_code==200,response.text
    return response.json()


def access(client,domain,value):
    return client.post(PATH+"/access",json={"domain":domain,
        "evidence_revision":value["evidence_revision"],"display_until":value["display_until"]})


def test_affect_and_relationship_projection_history_and_consent(dsn):
    import test_phase2_affect as owner
    consumers=owner.register(dsn)
    uid,iid,_=owner.seed(dsn)
    foreign,other,_=owner.seed(dsn)
    conv=uuid4()
    gateway=FakeGateway("Private synthetic response")
    source=owner.turn(dsn,uid,iid,conv,"I'm happy.")
    reply=call(dsn,respond_to_text,actor(uid),source.turn_id,gateway)
    call(dsn,acknowledge_text_delivery,actor(uid),reply.response_id)
    owner.tick(dsn,consumers)
    app,_,grant,affect=private_token(dsn,uid,iid,C.AFFECT)
    with client_for(dsn,iid) as client:
        assert login(client,"inspection",affect.token).status_code==200
        initial=read(client,"/affect")
        assert initial["immediate_reaction"]["reaction_hint"]=="WARMTH"
        assert initial["last_delivery_evidence"]["response_id"]==str(reply.response_id)
        assert initial["reactions"][0]["reaction_hint"]=="WARMTH"
    second=owner.turn(dsn,uid,iid,conv,"Thanks.")
    reply2=call(dsn,respond_to_text,actor(uid),second.turn_id,gateway)
    call(dsn,acknowledge_text_delivery,actor(uid),reply2.response_id)
    foreign_turn=owner.turn(dsn,foreign,other,uuid4(),"I'm sad.")
    owner.tick(dsn,consumers)
    meta=credential(dsn,uid,iid)
    foreign_token=credential(dsn,foreign,other)
    _,_,_,relation=private_token(dsn,uid,iid,C.RELATIONSHIP,app=app)
    before=snapshot(dsn,uid)
    with client_for(dsn,iid) as client:
        assert client.get(PATH+"/affect").status_code==401
        assert login(client,"inspection",foreign_token.token).status_code==403
        assert login(client,"application",app.token).status_code==200
        assert client.post(PATH+"/history",json={"domain":"AFFECT"}).status_code==403
        assert login(client,"inspection",meta.token).status_code==200
        history=read(client,"/history",{"domain":"AFFECT"})
        assert history["stored_head"]["version"]=="2"
        assert len(history["records"])==2
        assert {r["source_turn_id"] for r in history["records"]}=={str(source.turn_id),str(second.turn_id)}
        latest=history["records"][0]
        older=read(client,"/history",{"domain":"AFFECT","before":{"at":latest["recorded_at"],"id":latest["event_id"]}})
        assert len(older["records"])==1 and older["records"][0]["event_id"]!=latest["event_id"]
        assert "HAPPY" not in repr(history) and "valence" not in repr(history)
        assert str(foreign_turn.turn_id) not in repr(history)
        assert client.get(PATH+"/affect").status_code==403
        assert client.get(PATH+"/relationship").status_code==403
        assert client.post(PATH+"/reflections/private",json={}).status_code==403
        assert client.post(PATH+"/history",json={"domain":"AFFECT","instance_id":str(other)}).status_code==422
        assert client.post(PATH+"/history",json={"domain":"AFFECT",
            "before":{"at":"2026-01-01T00:00:00","id":str(uuid4())}}).status_code==422
        assert login(client,"inspection",affect.token).status_code==200
        value=read(client,"/affect")
        assert value["version"]=="2" and value["persistent_mood"]
        # The stored head can be unqualified after a later evidence
        # revision, but an eligible retained sample must match the owner.
        if value["stored_sample"]:
            with psycopg.connect(dsn,autocommit=True) as conn:
                version,valence,arousal,engagement=conn.execute("""SELECT version,valence,arousal,engagement
                    FROM persona_emotion_state WHERE user_id=%s AND instance_id=%s""",(uid,iid)).fetchone()
            assert value["stored_sample"]["version"]==str(version)
            assert value["stored_sample"]["mood"]==dict(valence=float(valence),arousal=float(arousal),engagement=float(engagement))
        cue=value["tentative_user_affect"]
        assert cue["label"]=="HAPPY" and cue["epistemic_status"]=="TENTATIVE_UNCALIBRATED"
        assert cue["confidence"]==pytest.approx(.82) and cue["source_turn_id"]==str(source.turn_id)
        assert value["expression_status"]=="NOT_RECORDED"
        assert {r["response_id"] for r in value["reactions"]}=={str(reply.response_id),str(reply2.response_id)}
        # Earlier response lineage can legitimately be retired by later
        # evidence; it must never be reconstructed from old response text.
        assert "Private synthetic response" not in repr(value) and "I'm happy." not in repr(value)
        assert client.get(PATH+"/relationship").status_code==403
        assert access(client,"AFFECT",value).json()["valid"]
        assert access(client,"RELATIONSHIP",value).status_code==403
        assert login(client,"inspection",relation.token).status_code==200
        rel=read(client,"/relationship")
        assert rel["interaction_count"]=="2" and rel["version"]=="2"
        new,old=rel["interactions"]
        assert new["interaction_count"]=="2" and new["previous_count"]=="1"
        assert new["previous_event_id"]==old["event_id"] and old["previous_count"] is None
        assert client.get(PATH+"/affect").status_code==403
        assert snapshot(dsn,uid)==before
        assert login(client,"inspection",affect.token).status_code==200
        linked=link_memory(dsn,uid,iid,conv,source.turn_id)
        invalidate(dsn,uid,iid,linked,"RETRACT")
        assert access(client,"AFFECT",value).json()["valid"] is False
        current=read(client,"/affect")
        assert current["tentative_user_affect"] is None
        withdrawn=next(r for r in current["appraisals"] if r["source_turn_id"]==str(source.turn_id))
        assert not withdrawn["source_eligible"] and withdrawn["signal_kind"] is None
        assert next(r for r in current["reactions"] if r["response_id"]==str(reply.response_id))["reaction_hint"] is None
        call(dsn,revoke_inspection_consent,operator(uid),grant.grant_id)
        assert client.get(PATH+"/affect").status_code==403
        assert access(client,"AFFECT",current).status_code==403
        assert client.post(PATH+"/history",json={"domain":"AFFECT"}).status_code==403
    assert len(gateway.calls)==2


def test_preference_retained_predecessor_and_withdrawal(dsn):
    import test_phase2_affect as owner
    uid,iid,_=owner.seed(dsn)
    conv=uuid4()
    first=owner.turn(dsn,uid,iid,conv,"Please keep replies brief.")
    a=owner.preference(dsn,uid,iid,first,"Please keep replies brief",value="SHORT")
    second=owner.turn(dsn,uid,iid,conv,"Please use detailed replies now.")
    b=owner.preference(dsn,uid,iid,second,"Please use detailed replies now",version=1,value="DETAILED")
    _,_,_,token=private_token(dsn,uid,iid,C.RELATIONSHIP)
    with client_for(dsn,iid) as client:
        assert login(client,"inspection",token.token).status_code==200
        history=read(client,"/history",{"domain":"RELATIONSHIP"})
        assert history["stored_head"]["evidence_revision"] is None
        row=next(r for r in history["records"] if r["event_id"]==str(b.event_id))
        assert row["previous_version"]=="1" and row["current_version"]=="2"
        assert row["previous_event_id"]==str(a.event_id)
        assert row["previous_status"]==row["current_status"]=="ACTIVE"
        assert "DETAILED" not in repr(history) and "SHORT" not in repr(history)
        value=read(client,"/relationship")
        pref,=value["preferences"]
        assert pref["previous_value"]=="SHORT" and pref["preference_value"]=="DETAILED"
        assert pref["previous_event_id"]==str(a.event_id) and pref["event_id"]==str(b.event_id)
        linked=link_memory(dsn,uid,iid,conv,first.turn_id)
        invalidate(dsn,uid,iid,linked,"RETRACT")
        assert not access(client,"RELATIONSHIP",value).json()["valid"]
        pref,=read(client,"/relationship")["preferences"]
        assert pref["previous_value"] is None and pref["preference_value"]=="DETAILED"


def test_reflection_metadata_private_lineage_and_review_changes(dsn):
    import test_phase2_cognition as owner
    from persona_agent.cognitive_engine import schedule_cognition,run_cognition
    from test_mvp07a_application import provision
    uid,iid,_=owner.seed(dsn)
    cred=provision(dsn,uid,iid)
    conv=cred.conversation_id
    source=owner.turns(dsn,uid,iid,conv,4)
    job=call(dsn,schedule_cognition,owner.platform(uid),conv,iid,1)
    lease=owner.claim(dsn)
    assert lease.operation_id==job.operation_id
    model=owner.FixedCognition()
    assert call(dsn,run_cognition,lease,model).reflection_count==2
    metadata=credential(dsn,uid,iid)
    _,_,_,token=private_token(dsn,uid,iid,C.COGNITION,app=cred)
    with client_for(dsn,iid) as client:
        assert login(client,"inspection",metadata.token).status_code==200
        page=read(client,"/reflections",{})
        assert len(page["records"])==2 and all("content" not in r for r in page["records"])
        assert all(r["operation_id"]==str(job.operation_id) for r in page["records"])
        assert any(r["event_type"]=="cognition.range.reflected.v1" and r["object_id"]==str(job.operation_id)
                   for r in read(client,"/history",{"domain":"COGNITION"})["records"])
        assert client.post(PATH+"/reflections/private",json={}).status_code==403
        assert login(client,"inspection",token.token).status_code==200
        before=snapshot(dsn,uid)
        value=read(client,"/reflections/private",{})
        assert len(value["records"])==2
        assert all(r["content"]["epistemic_status"]=="MODEL_INTERPRETED" for r in value["records"])
        assert access(client,"COGNITION",value).json()["valid"]
        assert snapshot(dsn,uid)==before
        selected=next(r for r in value["records"] if r["kind"]=="INTENTION")
        app=AuthenticatedTextApplication(dsn,FakeGateway())
        p=preview(app,cred,change("REJECT_REFLECTION",selected["reflection_id"],1))
        result=approve(app,cred,p)
        assert result["result_status"]=="REJECTED"
        assert not access(client,"COGNITION",value).json()["valid"]
        page=read(client,"/reflections/private",{})
        row=next(r for r in page["records"] if r["reflection_id"]==selected["reflection_id"])
        assert row["content"] is None and row["review_version"]=="2"
        event=next(r for r in read(client,"/history",{"domain":"COGNITION"})["records"]
                   if r["event_id"]==result["event_id"])
        assert event["previous_version"]=="1" and event["current_version"]=="2"
        assert event["current_status"]=="REJECTED" and event["source_turn_id"]==selected["evidence_turn_id"]
        linked=link_memory(dsn,uid,iid,conv,source[0].turn_id)
        invalidate(dsn,uid,iid,linked,"RETRACT")
        assert all(r["content"] is None for r in read(client,"/reflections/private",{})["records"])
        assert client.post(PATH+"/reflections/private",json={},headers={"Origin":"http://evil.test"}).status_code==403
    assert model.calls==1


def test_empty_and_expired_display(dsn):
    from test_phase1_conversation import seed
    uid,iid=seed(dsn)
    app,_,_,token=private_token(dsn,uid,iid,C.AFFECT)
    with client_for(dsn,iid) as client:
        assert login(client,"inspection",token.token).status_code==200
        value=read(client,"/affect")
        assert value["version"]=="0" and value["stored_sample"] is None
        assert not value["appraisals"] and not value["reactions"]
        assert value["persistent_mood"]==value["baseline"]
        assert client.post(PATH+"/access",json={"domain":"AFFECT","evidence_revision":value["evidence_revision"],
            "display_until":(datetime.now(timezone.utc)-timedelta(seconds=1)).isoformat()}).json()["valid"] is False
        assert client.post(PATH+"/access",json={"domain":"AFFECT","evidence_revision":"01",
            "display_until":value["display_until"]}).status_code==422
