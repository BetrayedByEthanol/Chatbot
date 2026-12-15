"""ADM-5B: actual owner records behind the scoped browser boundary."""
from uuid import uuid4

import pytest
psycopg=pytest.importorskip("psycopg")

from persona_agent.admin_memory_workflow import SPECS
from persona_agent.application_contracts import InspectionContent as C
from persona_agent.inspection_consent import revoke_inspection_consent
from persona_agent.memory import admit_memory,amend_memory
from test_admin_turns import client_for
from test_admin_http import login
from test_p35_f1_inspection import operator,snapshot
from test_p35_f2a_developer_cli import credential
from test_p35_f2b_private_diagnostics import private_token
from test_phase1_conversation import seed,call,actor
from test_phase0_operations import isolate_operation_queue
from test_phase2_memory import turn,candidate,correction
from workflow_evidence_helpers import link_memory,invalidate

PATH="/api/v1/admin/memory-workflow"


def read(client,path,body):
    response=client.post(PATH+path,json=body)
    assert response.status_code==200,(path,body,response.text)
    return response.json()


def page(client,view,*,private=False,**filters):
    result=read(client,"/private" if private else "/page",{"view":view,**filters})
    assert result["view"]==view and len(result["records"])<=16
    if not private:
        assert result["content_scope"] is None and result["display_until"] is None
        assert all(r["content"] is None for r in result["records"])
    return result


def access(client,value):
    return client.post(PATH+"/access",json={"domain":value["content_scope"],
        "evidence_revision":value["evidence_revision"],"display_until":value["display_until"]})


def test_all_fixed_categories_and_authority_on_empty_scope(dsn):
    uid,iid=seed(dsn)
    foreign,other=seed(dsn)
    token=credential(dsn,uid,iid)
    foreign_token=credential(dsn,foreign,other)
    before=snapshot(dsn,uid)
    with client_for(dsn,iid) as client:
        assert client.post(PATH+"/page",json={"view":"memory"}).status_code==401
        assert login(client,"inspection",foreign_token.token).status_code==403
        assert login(client,"inspection",token.token).status_code==200
        for view in SPECS:
            value=page(client,view)
            assert not value["records"] and not value["truncated"],view
        for body in ({"view":"arbitrary"}, {"view":"memory","instance_id":str(other)},
            {"view":"memory","state":"PENDING"}, {"view":"goals","memory_kind":"FACT"},
            {"view":"summaries","state":"ACTIVE"},{"view":"templates","related_id":str(uuid4())},
            {"view":"memory","before":{"at":"2026-01-01T00:00:00","id":str(uuid4())}}):
            assert client.post(PATH+"/page",json=body).status_code==422
        assert client.post(PATH+"/private",json={"view":"memory"}).status_code==403
        assert client.post(PATH+"/private",json={"view":"templates"}).status_code==422
        assert client.post(PATH+"/page",json={"view":"memory"},headers={"Origin":"http://evil.test"}).status_code==403
        assert client.post(PATH+"/run",json={"run_id":str(uuid4())}).status_code==403
        assert client.post(PATH+"/goal",json={"goal_id":str(uuid4())}).status_code==403
        assert client.post(PATH+"/versions",json={"kind":"TEMPLATE","target_id":str(uuid4())}).status_code==403
        assert client.post(PATH+"/versions",json={"kind":"TEMPLATE","target_id":str(uuid4()),"before":"2147483648"}).status_code==422
        app=None
        for scope in (C.MEMORY,C.CONVERSATION,C.WORKFLOW):
            app,_,_,private=private_token(dsn,uid,iid,scope,app=app)
            assert login(client,"inspection",private.token).status_code==200
            for view,spec in SPECS.items():
                if spec.content_scope==scope:
                    result=page(client,view,private=True)
                    assert result["content_scope"]==scope.value
                    assert not result["records"],view
                    assert access(client,result).json()["valid"]
        assert login(client,"application",app.token).status_code==200
        assert client.post(PATH+"/page",json={"view":"memory"}).status_code==403
    assert snapshot(dsn,uid)==before


def test_memory_categories_exact_cursor_correction_and_consent(dsn):
    uid,iid=seed(dsn)
    foreign,other=seed(dsn)
    conv=uuid4()
    source=turn(dsn,uid,iid,conv,"My favorite drink is tea.")
    saved=call(dsn,admit_memory,actor(uid),candidate(iid,conv,source))
    other_conv=uuid4()
    other_source=turn(dsn,foreign,other,other_conv,"My favorite drink is tea.")
    other_saved=call(dsn,admit_memory,actor(foreign),candidate(other,other_conv,other_source))
    facts=[]
    for i in range(17):
        t=turn(dsn,uid,iid,conv,f"Test observation number {i}.")
        facts.append(link_memory(dsn,uid,iid,conv,t.turn_id).memory_id)
    meta=credential(dsn,uid,iid)
    app,_,grant,mem=private_token(dsn,uid,iid,C.MEMORY)
    _,_,_,conversation=private_token(dsn,uid,iid,C.CONVERSATION,app=app)
    before=snapshot(dsn,uid)
    with client_for(dsn,iid) as client:
        assert login(client,"inspection",meta.token).status_code==200
        first=page(client,"memory",memory_kind="FACT")
        assert len(first["records"])==16 and first["truncated"]
        second=page(client,"memory",memory_kind="FACT",before=first["next_before"])
        assert len(second["records"])==1 and not second["truncated"]
        assert {r["id"] for r in first["records"]+second["records"]}=={str(x) for x in facts}
        pref,=page(client,"memory",memory_kind="PREFERENCE")["records"]
        assert pref["id"]==str(saved.memory_id) and pref["source_status"]=="ELIGIBLE"
        assert pref["metadata"]["version"]=="1" and pref["metadata"]["content_state"]=="PRESENT"
        assert pref["metadata"]["source_turn_id"]==str(source.turn_id)
        assert pref["metadata"]["revision_event_id"]
        assert "tea" not in repr(pref) and str(other_saved.memory_id) not in repr(pref)
        assert login(client,"inspection",conversation.token).status_code==200
        assert client.post(PATH+"/private",json={"view":"memory"}).status_code==403
        assert login(client,"inspection",mem.token).status_code==200
        value=page(client,"memory",private=True,memory_kind="PREFERENCE")
        assert value["records"][0]["content"]["value_text"]=="tea"
        assert access(client,value).json()["valid"]
        assert client.post(PATH+"/private",json={"view":"turns"}).status_code==403
        assert snapshot(dsn,uid)==before
        newer=turn(dsn,uid,iid,conv,"Actually my favorite drink is coffee.")
        call(dsn,amend_memory,actor(uid),correction(iid,conv,newer,saved.memory_id))
        assert not access(client,value).json()["valid"]
        current=page(client,"memory",private=True,memory_kind="PREFERENCE")
        r,=current["records"]
        assert r["metadata"]["version"]=="2" and r["content"]["value_text"]=="coffee"
        withdrawn=turn(dsn,uid,iid,conv,"Actually remove that preference.")
        call(dsn,amend_memory,actor(uid),correction(iid,conv,withdrawn,saved.memory_id,
            version=2,action="RETRACT",quote="Actually remove that preference"))
        assert not page(client,"memory",memory_kind="PREFERENCE",state="ACTIVE")["records"]
        row,=page(client,"memory",memory_kind="PREFERENCE",state="HISTORY",private=True)["records"]
        assert row["source_status"]=="WITHHELD" and row["content"] is None
        call(dsn,revoke_inspection_consent,operator(uid),grant.grant_id)
        assert client.post(PATH+"/private",json={"view":"memory"}).status_code==403
        assert client.post(PATH+"/page",json={"view":"memory"}).status_code==403


def test_summary_ranges_and_independent_watermarks_source_withdrawal(dsn):
    import test_phase2_summaries as owner
    from persona_agent.summary_memory import run_summary
    uid,iid,_=owner.seed(dsn)
    conv=uuid4()
    history=owner.history(dsn,uid,iid,conv)
    job=owner.schedule(dsn,uid,iid,conv,max_turns=5)
    lease=owner.claim(dsn)
    assert lease.operation_id==job.operation_id
    gateway=owner.FixedSummary()
    result=call(dsn,run_summary,lease,gateway)
    app,_,_,conversation=private_token(dsn,uid,iid,C.CONVERSATION)
    _,_,_,memory=private_token(dsn,uid,iid,C.MEMORY,app=app)
    before=snapshot(dsn,uid)
    with client_for(dsn,iid) as client:
        assert login(client,"inspection",conversation.token).status_code==200
        head,=page(client,"conversation")["records"]
        assert head["metadata"]["summary_watermark"]=="5"
        assert head["metadata"]["cognitive_watermark"]=="0"
        assert head["metadata"]["next_sequence"]=="10"
        staged,=page(client,"summary-jobs",related_id=str(conv))["records"]
        assert staged["id"]==str(job.operation_id) and staged["metadata"]["summary_id"]==str(result.summary_id)
        assert staged["metadata"]["operation_status"]=="COMPLETED"
        summary,=page(client,"summaries",related_id=str(conv))["records"]
        assert summary["source_status"]=="ELIGIBLE"
        assert summary["metadata"]["start_sequence"]=="1" and summary["metadata"]["end_sequence"]=="5"
        assert "gardening" not in repr(summary)
        value=page(client,"summaries",related_id=str(conv),private=True)
        assert "rescue dog" in value["records"][0]["content"]["summary_text"]
        assert not page(client,"cognitive-jobs",related_id=str(conv))["records"]
        assert login(client,"inspection",memory.token).status_code==200
        episode,=page(client,"episodes",private=True,related_id=str(conv))["records"]
        assert episode["metadata"]["source_turn_id"]==str(history[1].turn_id)
        assert episode["content"]["epistemic_status"]=="MODEL_INTERPRETED"
        assert snapshot(dsn,uid)==before
        linked=link_memory(dsn,uid,iid,conv,history[0].turn_id)
        invalidate(dsn,uid,iid,linked,"RETRACT")
        assert page(client,"episodes",private=True,related_id=str(conv))["records"][0]["content"] is None
        assert login(client,"inspection",conversation.token).status_code==200
        stale,=page(client,"summaries",private=True,related_id=str(conv))["records"]
        assert stale["source_status"]=="WITHHELD" and stale["content"] is None
        head=next(r for r in page(client,"conversation")["records"] if r["id"]==str(conv))
        assert head["metadata"]["summary_watermark"]=="5" # not reprocessed
    assert gateway.calls==1


def test_dialogue_pending_and_resolved_actual_owner_state(dsn):
    import test_phase1_dialogue as owner
    from persona_agent.dialogue_contracts import OfferDialogueActCommand,DialogueActKind
    from persona_agent.dialogue_state import offer_dialogue_act
    uid,iid=owner.seed(dsn)
    conv=uuid4()
    first=owner.incoming(dsn,uid,iid,conv,"Help me with this step")
    thread,_=owner.open_for(dsn,uid,iid,conv,first,"Private guided setup")
    prompt=owner.response(dsn,uid,first,"Please confirm you received this step.")
    act=uuid4()
    call(dsn,offer_dialogue_act,owner.actor(uid),OfferDialogueActCommand(
        **owner.base(uid,iid,conv,first,owner.revision(dsn,uid,conv)),
        thread_id=thread,act_id=act,source_response_id=prompt.response_id,
        kind=DialogueActKind.ACKNOWLEDGMENT,label="Confirm step was received"))
    _,_,_,token=private_token(dsn,uid,iid,C.CONVERSATION)
    with client_for(dsn,iid) as client:
        assert login(client,"inspection",token.token).status_code==200
        current,=page(client,"dialogue",state="ACTIVE",related_id=str(conv),private=True)["records"]
        assert current["id"]==str(thread) and current["content"]["title"]=="Private guided setup"
        pending,=page(client,"dialogue-acts",state="ACTIVE",related_id=str(thread),private=True)["records"]
        assert pending["id"]==str(act) and pending["metadata"]["status"]=="PENDING"
        assert pending["content"]["label"]=="Confirm step was received"
        accepted=owner.incoming(dsn,uid,iid,conv,"Okay")
        assert not page(client,"dialogue-acts",state="ACTIVE",related_id=str(thread))["records"]
        row,=page(client,"dialogue-acts",state="HISTORY",related_id=str(thread))["records"]
        assert row["metadata"]["status"]=="RESOLVED" and row["metadata"]["resolution_kind"]=="ANSWERED"
        assert row["metadata"]["resolution_turn_id"]==str(accepted.turn_id)


def test_goal_graph_selected_strategy_and_actual_provenance(dsn):
    import test_phase3_goals as owner
    from persona_agent.goal_contracts import SelectGoalStrategyCommand
    uid,iid,_=owner.seed(dsn)
    conv=uuid4()
    source=owner.turn(dsn,uid,iid,conv,"I want to improve my eating habits. Try planning meals on Sundays.")
    root,_,_=owner.root(dsn,uid,iid,conv,source)
    selected,_=owner.strategy(dsn,uid,iid,conv,source,root,"Weekend preparation")
    alternative,_=owner.strategy(dsn,uid,iid,conv,source,root,"Daily planning")
    owner.choose(dsn,uid,iid,SelectGoalStrategyCommand(instance_id=iid,expected_generation=1,
        idempotency_key=str(uuid4()),conversation_id=conv,evidence_turn_id=source.turn_id,
        evidence_quote="Try planning meals on Sundays",goal_id=root,strategy_id=selected,expected_goal_version=1))
    child_source=owner.turn(dsn,uid,iid,conv,"I want to improve my eating habits by preparing lunch.")
    child,_,_=owner.root(dsn,uid,iid,conv,child_source,title="Prepare weekday lunches",parent=root,parent_version=2)
    _,_,_,token=private_token(dsn,uid,iid,C.WORKFLOW)
    before=snapshot(dsn,uid)
    with client_for(dsn,iid) as client:
        assert login(client,"inspection",token.token).status_code==200
        by={r["id"]:r["metadata"] for r in page(client,"goals")["records"]}
        assert by[str(root)]["recorded_selected_strategy_id"]==str(selected)
        assert by[str(root)]["version"]=="3" and by[str(root)]["created_event_id"]
        assert by[str(child)]["parent_goal_id"]==str(root) and by[str(child)]["parent_present"]
        only,=page(client,"goals",related_id=str(root))["records"]
        assert only["id"]==str(child)
        detail=read(client,"/goal",{"goal_id":str(root)})
        assert detail["goal"]["version"]=="3" and detail["alignment_versions"][str(root)]=="3"
        assert detail["alignment_decision"]=="ELIGIBLE" and not detail["execution_authorized"]
        strategies={r["id"]:r for r in page(client,"strategies",private=True,related_id=str(root))["records"]}
        assert strategies[str(selected)]["metadata"]["recorded_selected"] is True
        assert strategies[str(alternative)]["metadata"]["recorded_selected"] is False
        assert strategies[str(selected)]["content"]["title"]=="Weekend preparation"
        record,=page(client,"strategy-selections",related_id=str(root))["records"]
        assert record["metadata"]["strategy_id"]==str(selected) and record["metadata"]["goal_version"]=="2"
        assert record["metadata"]["latest_selection"] and record["source_status"]=="ELIGIBLE"
        assert snapshot(dsn,uid)==before



def test_goal_relationship_filter_matches_both_endpoints_without_changing_direction(dsn):
    from test_goal_relationships import roots,change

    uid,iid,ids=roots(dsn,4)
    a,b=sorted(ids[:2])
    c,d=ids[2:]
    related,_=change(dsn,uid,iid,b,a,kind="RELATED")
    dependency,_=change(dsn,uid,iid,b,a)
    unrelated,_=change(dsn,uid,iid,c,d,kind="RELATED")
    foreign,other,(x,y)=roots(dsn,2)
    foreign_edge,_=change(dsn,foreign,other,x,y,kind="RELATED")
    token=credential(dsn,uid,iid)
    expected={str(related.entity_id),str(dependency.entity_id)}
    with client_for(dsn,iid) as client:
        assert login(client,"inspection",token.token).status_code==200
        for endpoint in (a,b):
            rows=page(client,"goal-relationships",related_id=str(endpoint))["records"]
            assert len(rows)==2
            assert {r["id"] for r in rows}==expected
            by_kind={r["metadata"]["relationship_kind"]:r["metadata"] for r in rows}
            assert (by_kind["RELATED"]["goal_id"],by_kind["RELATED"]["other_goal_id"])==(str(a),str(b))
            assert (by_kind["DEPENDS_ON"]["goal_id"],by_kind["DEPENDS_ON"]["other_goal_id"])==(str(b),str(a))
        for endpoint in (c,d):
            rows=page(client,"goal-relationships",related_id=str(endpoint))["records"]
            assert [r["id"] for r in rows]==[str(unrelated.entity_id)]
        for endpoint in (x,y,uuid4()):
            assert not page(client,"goal-relationships",related_id=str(endpoint))["records"]
        assert {r["id"] for r in page(client,"goal-relationships")["records"]}==expected|{str(unrelated.entity_id)}
        assert str(foreign_edge.entity_id) not in repr(page(client,"goal-relationships"))


def test_pinned_run_steps_versions_shared_template_scope(dsn):
    import test_phase3_runs as owner
    from test_phase3_procedures import seed as procedure_seed
    from persona_agent.procedure_state import publish_shared_procedure,create_personalized_approach,revise_personalized_approach
    from persona_agent.procedure_run_state import start_procedure_run
    uid,persona,iid,conv,template=owner.published(dsn,"PARAMETERIZED")
    variant=owner.variant_command(dsn,uid,iid,conv,template,1,params={"hostname":"localhost","days":30})
    call(dsn,create_personalized_approach,owner.actor(uid),variant)
    cmd=owner.start_command(dsn,uid,iid,conv,template,variant=variant.variant_id,revision=1)
    call(dsn,start_procedure_run,owner.actor(uid),cmd)
    first=owner.record(dsn,uid,iid,conv,cmd.run_id,1,"generate",1,"USER_REPORTED_DONE")
    assert first.version==2
    call(dsn,publish_shared_procedure,owner.actor(uid),owner.publication(
        dsn,uid,persona,iid,conv,template,1,owner.definition("PARAMETERIZED",suffix=" changed")))
    revised=owner.revise_command(dsn,uid,iid,conv,variant.variant_id,1,2,params={"hostname":"localhost","days":60})
    call(dsn,revise_personalized_approach,owner.actor(uid),revised)
    _,_,_,token=private_token(dsn,uid,iid,C.WORKFLOW)
    shared_user,_,shared=procedure_seed(dsn,persona_id=persona)
    other_token=credential(dsn,shared_user,shared)
    before=snapshot(dsn,uid)
    with client_for(dsn,iid) as client:
        assert login(client,"inspection",token.token).status_code==200
        r,=page(client,"runs")["records"]
        assert r["metadata"]["template_version"]=="1" and r["metadata"]["template_head_version"]=="2"
        assert r["metadata"]["variant_revision"]=="1" and r["metadata"]["variant_head_revision"]=="2"
        value=read(client,"/run",{"run_id":str(cmd.run_id)})
        assert value["run"]["version"]=="2" and not value["execution_authorized"]
        assert value["steps"][0]["status"]=="USER_REPORTED_DONE"
        assert not value["steps"][0]["independently_verified"]
        assert all(s["content"] is None for s in value["steps"])
        assert value["step_events"][0]["step_event_id"]==str(first.step_event_id)
        assert value["step_events"][0]["old_status"]=="NOT_STARTED"
        assert value["step_events"][0]["new_status"]=="USER_REPORTED_DONE"
        private=read(client,"/run/private",{"run_id":str(cmd.run_id)})
        # A later variant can invalidate the pinned definition; only the
        # actual owner's source-current result can release instructions.
        if private["run"]["evidence_current"]:
            assert private["steps"][0]["content"]["instruction"].endswith("30 days")
        else:
            assert all(s["content"] is None for s in private["steps"])
        assert access(client,private).json()["valid"]
        versions=read(client,"/versions",{"kind":"VARIANT","target_id":str(variant.variant_id)})
        assert [x["revision"] for x in versions["records"]]==["2","1"]
        assert versions["current_version"]=="2"
        assert snapshot(dsn,uid)==before
    with client_for(dsn,shared) as client:
        assert login(client,"inspection",other_token.token).status_code==200
        t,=page(client,"templates")["records"]
        assert t["id"]==str(template) and t["metadata"]["current_version"]=="2"
        versions=read(client,"/versions",{"kind":"TEMPLATE","target_id":str(template)})
        assert [x["version"] for x in versions["records"]]==["2","1"]
        assert all(set(r)=={"version","schema_version","published_at"} for r in versions["records"])
        assert str(uid) not in repr(versions)
        assert not page(client,"runs")["records"] and not page(client,"procedures")["records"]
        assert client.post(PATH+"/run",json={"run_id":str(cmd.run_id)}).status_code==403
        assert client.post(PATH+"/versions",json={"kind":"VARIANT","target_id":str(variant.variant_id)}).status_code==403


def test_exact_pattern_and_knowledge_private_source_checks(dsn):
    import test_mvp05d2_meta_episodic as patterns
    import test_mvp05d4_document_knowledge as docs
    from persona_agent.knowledge_memory import save_knowledge,withdraw_knowledge
    uid,iid,_,evidence=patterns._setup(dsn)
    a,b,c=[eid for _,eid in evidence]
    _,result,gateway=patterns._run(dsn,uid,iid,patterns._proposal((a,b),(c,)))
    assert result.pattern_count==1
    document=docs._save_command(dsn,uid,iid)
    call(dsn,save_knowledge,actor(uid),document)
    _,_,_,token=private_token(dsn,uid,iid,C.MEMORY)
    with client_for(dsn,iid) as client:
        assert login(client,"inspection",token.token).status_code==200
        pattern,=page(client,"patterns",private=True)["records"]
        assert pattern["content"]["hypothesis"]==patterns.HYPOTHESIS
        assert pattern["metadata"]["support_count"]=="2" and pattern["metadata"]["counter_count"]=="1"
        assert set(pattern["content"]["supporting_episode_ids"].split(", "))=={str(a),str(b)}
        assert patterns.HYPOTHESIS not in repr(page(client,"patterns"))
        job,=page(client,"cognitive-jobs")["records"]
        assert job["metadata"]["committed_at"] is not None
        assert job["metadata"]["operation_status"]=="COMPLETED"
        conversation=next(r for r in page(client,"conversation")["records"]
                          if r["id"]==job["metadata"]["conversation_id"])
        assert conversation["metadata"]["cognitive_watermark"]==job["metadata"]["end_sequence"]
        assert conversation["metadata"]["summary_watermark"]=="0"
        value=page(client,"knowledge",private=True)
        row,=value["records"]
        assert row["id"]==str(document.document_id) and row["source_status"]=="ELIGIBLE"
        assert row["content"]["passage"]==docs.CONTENT[int(row["metadata"]["start_offset"]):int(row["metadata"]["end_offset"])]
        assert row["content_truncated"] and "manual.txt" not in repr(row)
        call(dsn,withdraw_knowledge,actor(uid),docs._withdraw_command(dsn,uid,iid,document.document_id,1))
        assert not access(client,value).json()["valid"]
        r,=page(client,"knowledge",private=True,state="HISTORY")["records"]
        assert r["content"] is None and r["source_status"]=="WITHHELD"
        source=evidence[0][0]
        linked=link_memory(dsn,uid,iid,source.conversation_id,source.turn_id)
        invalidate(dsn,uid,iid,linked,"RETRACT")
        assert page(client,"patterns",private=True)["records"][0]["content"] is None
    assert gateway.calls==1
