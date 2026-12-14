"""Known cross-owner inventory, exact review coverage and stale evidence."""
from dataclasses import replace
from datetime import datetime,timezone,timedelta
from uuid import uuid4

import pytest
psycopg=pytest.importorskip("psycopg")
from psycopg.rows import dict_row

from persona_agent.memory_cross_owner_contracts import (
    CrossOwnerInventoryRequest,CrossOwnerReview,CrossOwnerReconciliation,OWNERS)
from persona_agent.memory_cross_owner import (preview_cross_owner_inventory,preview_cross_owner_review,
    apply_cross_owner_review,read_cross_owner_review,reconcile_cross_owner_reviews)
from persona_agent.memory_cross_owner_restore import capture_cross_owner_checkpoint
from persona_agent.memory_removal_contracts import MemoryRemovalPlanRequest
from persona_agent.retention_governance_contracts import SetRetentionPolicy,PlaceRetentionHold
from persona_agent.restore_startup import startup_blockers
from persona_agent.runtime import PermissionDenied,VersionConflict,IdempotencyConflict
from test_p35_f7c3d4_memory_erasure_preparation import fixture,withdraw_all,preview,apply
from test_p35_f7c3d3_source_withdrawal import revision,command,commit
from test_phase2_memory import turn
from test_p35_f7c3d12_governance import record
from test_p35_f7c3d12_governance_contracts import policy_fields
from test_p35_f7c3d7_memory_audit_restore import cli
from test_phase1_conversation import seed,call


def linked_fixture(dsn,uid,iid):
    _,_,auth,source,saved,change=fixture(dsn,uid,iid)
    conv,sid,eid=source.conversation_id,source.turn_id,source.event_id
    # The pending-erasure memory origin is already ineligible for new
    # shared publication. Materialize the synthetic shared pin from a clean
    # turn first, then attach and explicitly withdraw that support.
    publication_source=turn(dsn,uid,iid,conv,"Reviewed synthetic procedure provenance.")
    psid,peid=publication_source.turn_id,publication_source.event_id
    summary,episode,job,reflection,intention=tuple(uuid4() for _ in range(5))
    appraisal,observation,goal,task,template,run=tuple(uuid4() for _ in range(6))
    with psycopg.connect(dsn,autocommit=True) as conn:
        with conn.transaction():
            seq=conn.execute("SELECT sequence FROM conversation_turns WHERE turn_id=%s",(sid,)).fetchone()[0]
            pid=conn.execute("SELECT persona_id FROM persona_instances WHERE user_id=%s AND id=%s",(uid,iid)).fetchone()[0]
            conn.execute("""INSERT INTO conversation_summaries(summary_id,conversation_id,user_id,instance_id,
                start_sequence,end_sequence,first_turn_id,last_turn_id,source_digest,summary_text,model_id)
                VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,'synthetic private summary','fixture')""",
                (summary,conv,uid,iid,seq,seq,sid,sid,"0"*64))
            conn.execute("""INSERT INTO memory_episodes(episode_id,summary_id,conversation_id,user_id,instance_id,
                source_turn_id,source_sequence,source_quote,source_turn_at,topic,description,confidence)
                SELECT %s,%s,%s,%s,%s,turn_id,sequence,'My favorite drink is tea',created_at,
                    'synthetic private topic','synthetic private episode',0.8
                FROM conversation_turns WHERE turn_id=%s AND user_id=%s AND instance_id=%s""",
                (episode,summary,conv,uid,iid,sid,uid,iid))
            conn.execute("""INSERT INTO cognitive_jobs(operation_id,conversation_id,user_id,instance_id,
                expected_generation,start_sequence,end_sequence) VALUES(%s,%s,%s,%s,1,%s,%s)""",
                (job,conv,uid,iid,seq,seq))
            conn.execute("""INSERT INTO cognitive_reflections(reflection_id,operation_id,user_id,instance_id,
                conversation_id,evidence_turn_id,content_fingerprint,evidence_quote,kind,subject,content,
                confidence,model_id,processed_through_sequence)
                VALUES(%s,%s,%s,%s,%s,%s,%s,'My favorite drink is tea','OBSERVATION','USER',
                    'synthetic private reflection',0.9,'fixture',%s)""",
                (reflection,job,uid,iid,conv,sid,"1"*64,seq))
            conn.execute("""INSERT INTO cognitive_intentions(intention_id,reflection_id,user_id,instance_id,
                trigger_text,expires_at) VALUES(%s,%s,%s,%s,'synthetic private intention',clock_timestamp()+interval '1 day')""",
                (intention,reflection,uid,iid))
            conn.execute("INSERT INTO persona_emotion_state(user_id,instance_id) VALUES(%s,%s) ON CONFLICT DO NOTHING",(uid,iid))
            conn.execute("INSERT INTO relationship_state(user_id,instance_id) VALUES(%s,%s) ON CONFLICT DO NOTHING",(uid,iid))
            conn.execute("""INSERT INTO emotion_appraisals(appraisal_id,user_id,instance_id,conversation_id,
                source_turn_id,source_event_id,event_id,source_turn_at,source_quote,signal_kind,confidence,
                applied,mood_contributed) VALUES(%s,%s,%s,%s,%s,%s,%s,clock_timestamp(),
                    'My favorite drink is tea','USER_POSITIVE',0.7,false,false)""",(appraisal,uid,iid,conv,sid,eid,eid))
            conn.execute("""INSERT INTO relationship_observations(observation_id,user_id,instance_id,conversation_id,
                source_turn_id,source_event_id,event_id,source_turn_at,feedback)
                VALUES(%s,%s,%s,%s,%s,%s,%s,clock_timestamp(),'NONE')""",(observation,uid,iid,conv,sid,eid,eid))
            conn.execute("""INSERT INTO goal_records(goal_id,user_id,instance_id,depth,title,desired_outcome,
                success_criterion,horizon,source_conversation_id,source_turn_id,source_quote,created_event_id)
                VALUES(%s,%s,%s,0,'synthetic private goal','synthetic outcome','synthetic criterion','OPEN',
                    %s,%s,'My favorite drink is tea',%s)""",(goal,uid,iid,conv,sid,eid))
            conn.execute("""INSERT INTO goal_tasks(task_id,goal_id,user_id,instance_id,title,action_description,
                completion_criterion,evidence_requirement,executor,evidence_policy,source_conversation_id,
                source_turn_id,approval_turn_id,event_id) VALUES(%s,%s,%s,%s,'synthetic private task',
                'synthetic action','synthetic completion','synthetic evidence','USER','USER_CONFIRMATION',%s,%s,%s,%s)""",
                (task,goal,uid,iid,conv,sid,sid,eid))
            conn.execute("""INSERT INTO procedure_templates(template_id,persona_id,current_version,publisher_user_id,created_event_id)
                VALUES(%s,%s,1,%s,%s)""",(template,pid,uid,peid))
            conn.execute("""INSERT INTO procedure_template_versions(template_id,persona_id,version,definition,definition_sha256,
                review_note,source_user_id,source_instance_id,source_conversation_id,source_turn_id,approval_turn_id,published_event_id)
                VALUES(%s,%s,1,'{}',%s,'synthetic private fixture',%s,%s,%s,%s,%s,%s)""",
                (template,pid,"2"*64,uid,iid,conv,psid,psid,peid))
            conn.execute("""INSERT INTO procedure_runs(run_id,user_id,instance_id,persona_id,template_id,template_version,
                task_id,steps_sha256,source_conversation_id,source_turn_id,approval_turn_id,created_event_id)
                VALUES(%s,%s,%s,%s,%s,1,%s,%s,%s,%s,%s,%s)""",(run,uid,iid,pid,template,task,"3"*64,conv,psid,psid,peid))
        conn.execute("""INSERT INTO memory_claim_support(memory_id,version,conversation_id,source_turn_id,
            user_id,instance_id,source_quote)
            SELECT %s,1,conversation_id,turn_id,user_id,instance_id,input_text
            FROM conversation_turns WHERE user_id=%s AND instance_id=%s AND turn_id=%s""",
            (saved.memory_id,uid,iid,psid))
    change=withdraw_all(dsn,auth,saved,change)
    assert commit(dsn,auth,command(dsn,uid,iid,saved,change.erasure_request_id,publication_source))["source_withdrawn"]
    change=change.model_copy(update={"expected_historical_revision":revision(dsn,uid,iid)})
    assert apply(dsn,auth,change,preview(dsn,auth,change))["identity_reserved"]
    target=MemoryRemovalPlanRequest(memory_id=saved.memory_id,erasure_request_id=change.erasure_request_id,
        requested_version=change.requested_version,preparation_request_id=change.request_id,
        expected_review_revision=1,expected_historical_revision=revision(dsn,uid,iid))
    known={"summary":summary,"episode":episode,"cognitive_job":job,"reflection":reflection,
        "intention":intention,"appraisal":appraisal,"relationship_observation":observation,
        "goal":goal,"task":task,"template_version":template,"run":run}
    return auth,target,change.policy_ref,eid,known


def review_command(inventory,request,group,**extra):
    decisions=[]
    for item in group["required"]:
        surface=item["identity"]["surface"]
        disposition=("EXTERNAL_COPY_RECONCILIATION_REQUIRED" if group["owner"]=="EXTERNAL"
            else "REAPPRAISE_OR_REBUILD_REQUIRED" if surface in ("emotion_state","relationship_state")
            else "PRESERVE_WITH_REVIEW")
        decisions.append(dict(identity=item["identity"],disposition=disposition,evidence_ref=uuid4()))
    return CrossOwnerReview(**{**request.model_dump(),**dict(request_id=uuid4(),owner=group["owner"],
        expected_inventory_sha256=inventory["inventory_sha256"],owner_approval_ref=uuid4(),
        dependency_assessment_ref=uuid4(),expires_at=datetime.now(timezone.utc)+timedelta(hours=1),
        decisions=decisions),**extra})


def test_exact_cross_owner_review_and_reconciliation(dsn,monkeypatch):
    uid,iid,sibling=seed(dsn,two=True)
    auth,target,policy_ref,eid,known=linked_fixture(dsn,uid,iid)
    mid=target.memory_id
    consumer="f7c3d15-"+uuid4().hex
    did=uuid4()
    with psycopg.connect(dsn,autocommit=True) as conn:
        conn.execute("INSERT INTO event_consumers(consumer_id) VALUES(%s)",(consumer,))
        conn.execute("INSERT INTO event_deliveries(delivery_id,event_id,consumer_id) VALUES(%s,%s,%s)",
                     (did,eid,consumer))
    request=CrossOwnerInventoryRequest(target=target,expected_governance_revision=1)
    no_policy=call(dsn,preview_cross_owner_inventory,auth,request)
    cmd=review_command(no_policy,request,next(g for g in no_policy["owners"] if g["owner"]=="EXTERNAL"))
    assert "DEPLOYMENT_POLICY_MISSING" in call(dsn,preview_cross_owner_review,auth,cmd)["blockers"]
    record(dsn,auth,SetRetentionPolicy(**{**policy_fields(),"policy_ref":policy_ref}))
    inventory=call(dsn,preview_cross_owner_inventory,auth,request)
    assert not inventory["blockers"],inventory
    assert not inventory["dependency_closure_complete"] and not inventory["activation_ready"]
    groups={g["owner"]:g for g in inventory["owners"]}
    assert tuple(groups)==OWNERS and all(g["count"]>0 for g in groups.values())
    identities={(r["identity"]["surface"],r["identity"]["object_id"])
                for g in groups.values() for r in g["required"]}
    assert {(k,str(v)) for k,v in known.items()}<=identities
    assert ("delivery",str(did)) in identities
    assert len(groups["EXTERNAL"]["required"])==6
    assert all(r["basis"]=="EXTERNAL_OBLIGATION_NOT_OBSERVED_COPY" for r in groups["EXTERNAL"]["required"])
    assert "synthetic private" not in str(inventory) and "tea" not in str(inventory) and consumer not in str(inventory)
    code,body,err=cli(dsn,auth,["memory-cross-owner-inventory"],request.model_dump_json())
    assert code==0 and body["inventory_sha256"]==inventory["inventory_sha256"],err
    with pytest.raises(PermissionDenied):
        call(dsn,preview_cross_owner_inventory,replace(auth,instance_id=sibling),request)
    with monkeypatch.context() as patch:
        import persona_agent.memory_cross_owner_inventory as collector
        patch.setattr(collector,"LIMIT",1)
        with pytest.raises(VersionConflict,match="bound"):
            call(dsn,preview_cross_owner_inventory,auth,request)
    baseline=call(dsn,capture_cross_owner_checkpoint,auth)
    assert baseline["cross_owner_review_count"]==0
    missing=review_command(inventory,request,groups["CONVERSATION"],decisions=[])
    bad=call(dsn,preview_cross_owner_review,auth,missing)
    assert not bad["review_recordable"] and "OWNER_DEPENDENCY_DECISIONS_MISSING" in bad["blockers"]
    cmds=[]
    receipts=[]
    for group in groups.values():
        command=review_command(inventory,request,group)
        draft=call(dsn,preview_cross_owner_review,auth,command)
        assert draft["review_recordable"],draft
        if not cmds:
            with pytest.raises(PermissionDenied):
                call(dsn,apply_cross_owner_review,replace(auth,principal_id=uuid4()),command,
                     confirmed_sha256=draft["approval_sha256"])
        result=call(dsn,apply_cross_owner_review,auth,command,confirmed_sha256=draft["approval_sha256"])
        assert result["review_recorded"] and not result["execution_authorized"]
        cmds.append(command)
        receipts.append(result)
    ids=[c.request_id for c in cmds]
    reconcile=CrossOwnerReconciliation(**request.model_dump(),review_ids=ids)
    current=call(dsn,reconcile_cross_owner_reviews,auth,reconcile)
    assert current["review_coverage_matches"],current
    assert not current["activation_ready"] and not current["dependency_closure_complete"] and not current["external_copies_verified"]
    assert current["inventory_sha256"]==inventory["inventory_sha256"]
    incomplete=CrossOwnerReconciliation(**request.model_dump(),review_ids=ids[:-1])
    assert call(dsn,reconcile_cross_owner_reviews,auth,incomplete)["missing_owners"]==["EXTERNAL"]
    code,body,err=cli(dsn,auth,["memory-cross-owner-reconcile"],incomplete.model_dump_json())
    assert code==3 and not body["review_coverage_matches"],err
    with pytest.raises(PermissionDenied):
        call(dsn,reconcile_cross_owner_reviews,replace(auth,principal_id=uuid4()),reconcile)
    with pytest.raises(IdempotencyConflict):
        call(dsn,apply_cross_owner_review,auth,cmds[0].model_copy(update={"dependency_assessment_ref":uuid4()}),
             confirmed_sha256=receipts[0]["approval_sha256"])
    latest=call(dsn,capture_cross_owner_checkpoint,auth)
    assert latest["cross_owner_review_count"]==len(OWNERS) and latest["checkpoint_sha256"]!=baseline["checkpoint_sha256"]
    code,body,err=cli(dsn,auth,["memory-governance-verify-v4","--expected-sha256",latest["checkpoint_sha256"]])
    assert code==0 and body["checkpoint_matches"] and not body["startup_authorized"],err

    # Same-count substitution must invalidate the entire snapshot.
    with psycopg.connect(dsn,autocommit=True) as conn:
        conn.execute("DELETE FROM event_deliveries WHERE delivery_id=%s",(did,))
        replacement=uuid4()
        conn.execute("INSERT INTO event_deliveries(delivery_id,event_id,consumer_id) VALUES(%s,%s,%s)",
                     (replacement,eid,consumer))
        assert conn.execute("SELECT content_state FROM memory_records WHERE memory_id=%s",(mid,)).fetchone()==("PRESENT",)
        assert conn.execute("SELECT status FROM goal_records WHERE goal_id=%s",(known["goal"],)).fetchone()==("ACTIVE",)
        assert conn.execute("SELECT status FROM goal_tasks WHERE task_id=%s",(known["task"],)).fetchone()==("PLANNED",)
        assert conn.execute("SELECT status FROM procedure_runs WHERE run_id=%s",(known["run"],)).fetchone()==("ACTIVE",)
        with pytest.raises(psycopg.Error,match="immutable"):
            conn.execute("DELETE FROM memory_cross_owner_reviews WHERE request_id=%s",(ids[0],))
    drift=call(dsn,reconcile_cross_owner_reviews,auth,reconcile)
    assert not drift["review_coverage_matches"] and set(drift["stale_owners"])==set(OWNERS)
    assert [g["count"] for g in drift["owners"]]==[g["count"] for g in inventory["owners"]]
    assert drift["inventory_sha256"]!=inventory["inventory_sha256"]
    # Historical receipt is not a renewed grant and remains readable.
    assert call(dsn,read_cross_owner_review,auth,ids[0])["historical_only"]
    assert call(dsn,apply_cross_owner_review,auth,cmds[0],
                confirmed_sha256=receipts[0]["approval_sha256"])["replayed"]
    with pytest.raises(PermissionDenied):
        call(dsn,read_cross_owner_review,replace(auth,principal_id=uuid4()),ids[0])
    record(dsn,auth,PlaceRetentionHold(action="PLACE_HOLD",request_id=uuid4(),expected_revision=1,
        hold_id=uuid4(),memory_id=mid,basis_ref=uuid4()))
    blocked=call(dsn,reconcile_cross_owner_reviews,auth,reconcile)
    assert "ACTIVE_RETENTION_HOLD" in blocked["blockers"] and not blocked["review_coverage_matches"]
    assert not call(dsn,capture_cross_owner_checkpoint,auth,
                    expected_sha256=latest["checkpoint_sha256"])["checkpoint_matches"]
    with psycopg.connect(dsn,autocommit=True,row_factory=dict_row) as conn:
        assert startup_blockers(conn,full=True)==[]
        with conn.transaction(force_rollback=True):
            conn.execute("ALTER TABLE memory_cross_owner_reviews DISABLE TRIGGER exact_memory_cross_owner_review")
            from persona_agent.memory_cross_owner_restore import cross_owner_schema_evidence
            with conn.cursor() as cur,pytest.raises(VersionConflict,match="triggers"):
                cross_owner_schema_evidence(cur)
