"""Real scoped dependency traversal, owner rejection and late-write fencing."""
from dataclasses import replace
from uuid import uuid4

import pytest
psycopg=pytest.importorskip("psycopg")
from psycopg.rows import dict_row

from persona_agent.cognitive_engine import list_cognitive_proposals,list_eligible_cognitive_intentions
from persona_agent.memory_cross_owner_contracts import CrossOwnerInventoryRequest
from persona_agent.memory_cross_owner import (preview_cross_owner_inventory,preview_cross_owner_review,
    apply_cross_owner_review)
from persona_agent.memory_owner_remediation_contracts import OwnerRemediationRequest
from persona_agent.memory_owner_remediation import (preview_owner_remediation,apply_owner_remediation,
    read_owner_remediation_receipt)
from persona_agent.memory_owner_remediation_restore import capture_remediation_checkpoint,remediation_schema_evidence
from persona_agent.memory_removal_contracts import MemoryRemovalPlanRequest
from persona_agent.retention_governance_contracts import SetRetentionPolicy
from persona_agent.restore_startup import startup_blockers
from persona_agent.runtime import PermissionDenied,VersionConflict
from test_phase1_conversation import seed,call,actor
from test_phase2_memory import turn
from test_p35_f7c3d3_source_withdrawal import command,commit,revision
from test_p35_f7c3d4_memory_erasure_preparation import fixture,withdraw_all,preview,apply
from test_p35_f7c3d12_governance import record
from test_p35_f7c3d12_governance_contracts import policy_fields
from test_p35_f7c3d15_cross_owner_reconciliation import review_command


def insert_job(conn,uid,iid,source):
    oid=uuid4()
    seq=conn.execute("SELECT sequence FROM conversation_turns WHERE turn_id=%s",(source.turn_id,)).fetchone()[0]
    conn.execute("""INSERT INTO cognitive_jobs(operation_id,conversation_id,user_id,instance_id,
        expected_generation,start_sequence,end_sequence,committed_at,model_id,source_turn_ids,
        source_episode_ids,source_episode_hashes,source_digest)
        VALUES(%s,%s,%s,%s,1,%s,%s,clock_timestamp(),'fixture',ARRAY[%s]::uuid[],
        ARRAY[]::uuid[],ARRAY[]::text[],%s)""",(oid,source.conversation_id,uid,iid,seq,seq,source.turn_id,"0"*64))
    return oid,seq


def insert_reflection(conn,uid,iid,source,job,rid,parent=None,kind="HYPOTHESIS"):
    oid,seq=job
    conn.execute("""INSERT INTO cognitive_reflections(reflection_id,operation_id,user_id,instance_id,
        conversation_id,evidence_turn_id,related_reflection_id,content_fingerprint,evidence_quote,
        kind,subject,content,confidence,model_id,processed_through_sequence)
        VALUES(%s,%s,%s,%s,%s,%s,%s,%s,'Garden',%s,'USER','Synthetic interpretation',0.8,'fixture',%s)""",
        (rid,oid,uid,iid,source.conversation_id,source.turn_id,parent,rid.hex*2,kind,seq))


def insert_goal(conn,uid,iid,source,parent=None,depth=0):
    gid=uuid4()
    conn.execute("""INSERT INTO goal_records(goal_id,user_id,instance_id,parent_goal_id,depth,title,
        desired_outcome,success_criterion,horizon,source_conversation_id,source_turn_id,source_quote,created_event_id)
        VALUES(%s,%s,%s,%s,%s,'Garden goal','Outcome','Criterion','OPEN',%s,%s,'Garden',%s)""",
        (gid,uid,iid,parent,depth,source.conversation_id,source.turn_id,source.event_id))
    return gid


def insert_task(conn,uid,iid,goal,source,prerequisite=None):
    tid=uuid4()
    conn.execute("""INSERT INTO goal_tasks(task_id,goal_id,user_id,instance_id,title,action_description,
        completion_criterion,evidence_requirement,executor,evidence_policy,source_conversation_id,
        source_turn_id,approval_turn_id,event_id)
        VALUES(%s,%s,%s,%s,'Garden task','Action','Criterion','Evidence','USER','USER_CONFIRMATION',%s,%s,%s,%s)""",
        (tid,goal,uid,iid,source.conversation_id,source.turn_id,source.turn_id,source.event_id))
    if prerequisite is not None:
        conn.execute("""INSERT INTO task_dependencies(task_id,prerequisite_task_id,goal_id,user_id,instance_id,event_id)
            VALUES(%s,%s,%s,%s,%s,%s)""",(tid,prerequisite,goal,uid,iid,source.event_id))
    return tid


def test_transitive_known_inventory_and_confirmed_cognitive_rejection(dsn,monkeypatch):
    uid,iid,sibling=seed(dsn,two=True)
    _,_,auth,_,saved,change=fixture(dsn,uid,iid)
    conv=uuid4()
    root,mid,leaf,independent=[turn(dsn,uid,iid,conv,text) for text in
        ("Garden root.","Garden middle.","Garden leaf.","Garden independent.")]
    root_id,mid_id,leaf_id,independent_id,intention=[uuid4() for _ in range(5)]
    with psycopg.connect(dsn,autocommit=True) as conn:
        with conn.transaction():
            conn.execute("""INSERT INTO memory_claim_support(memory_id,version,conversation_id,source_turn_id,
                user_id,instance_id,source_quote) VALUES(%s,1,%s,%s,%s,%s,'Garden root.')""",
                (saved.memory_id,conv,root.turn_id,uid,iid))
            for source,rid,parent,kind in (
                (root,root_id,None,"HYPOTHESIS"),(mid,mid_id,root_id,"HYPOTHESIS"),
                (leaf,leaf_id,mid_id,"INTENTION"),(independent,independent_id,None,"HYPOTHESIS")):
                job=insert_job(conn,uid,iid,source)
                insert_reflection(conn,uid,iid,source,job,rid,parent,kind)
                if rid==independent_id:
                    independent_job=job
            conn.execute("""INSERT INTO cognitive_intentions(intention_id,reflection_id,user_id,instance_id,
                trigger_text,expires_at) VALUES(%s,%s,%s,%s,'Garden question',clock_timestamp()+interval '1 day')""",
                (intention,leaf_id,uid,iid))
            g0=insert_goal(conn,uid,iid,root)
            g1=insert_goal(conn,uid,iid,mid,g0,1)
            g2=insert_goal(conn,uid,iid,leaf,g1,2)
            unrelated1=insert_goal(conn,uid,iid,independent)
            unrelated2=insert_goal(conn,uid,iid,independent)
            t0=insert_task(conn,uid,iid,g0,root)
            t1=insert_task(conn,uid,iid,unrelated1,independent,t0)
            t2=insert_task(conn,uid,iid,unrelated2,independent,t1)
            other_task=insert_task(conn,uid,iid,unrelated2,independent)
        # A newly authored cycle is never eligible for commit.
        cyclic=uuid4()
        with pytest.raises(psycopg.Error,match="transitive cognitive evidence"):
            insert_reflection(conn,uid,iid,independent,independent_job,cyclic,cyclic)
    def proposals():
        return {r["reflection_id"] for r in call(dsn,list_cognitive_proposals,actor(uid),iid)}
    def intentions():
        return {r["intention_id"] for r in call(dsn,list_eligible_cognitive_intentions,actor(uid),iid)}
    assert proposals()=={root_id,mid_id,leaf_id,independent_id}
    assert intentions()=={intention}

    change=withdraw_all(dsn,auth,saved,change)
    assert commit(dsn,auth,command(dsn,uid,iid,saved,change.erasure_request_id,root))["source_withdrawn"]
    change=change.model_copy(update={"expected_historical_revision":revision(dsn,uid,iid)})
    assert apply(dsn,auth,change,preview(dsn,auth,change))["identity_reserved"]
    target=MemoryRemovalPlanRequest(memory_id=saved.memory_id,erasure_request_id=change.erasure_request_id,
        requested_version=change.requested_version,preparation_request_id=change.request_id,
        expected_review_revision=1,expected_historical_revision=revision(dsn,uid,iid))
    record(dsn,auth,SetRetentionPolicy(**{**policy_fields(),"policy_ref":change.policy_ref}))
    assert proposals()=={independent_id}
    assert not intentions()
    with psycopg.connect(dsn,autocommit=True) as conn:
        # The immediate parent has live direct input; the older ancestor
        # makes this insertion invalid even without persisted rejection.
        with pytest.raises(psycopg.Error,match="transitive cognitive evidence"):
            insert_reflection(conn,uid,iid,independent,independent_job,uuid4(),leaf_id)
        with pytest.raises(psycopg.Error,match="ancestry is immutable"):
            conn.execute("UPDATE cognitive_reflections SET related_reflection_id=NULL WHERE reflection_id=%s",(leaf_id,))
        goals_before=conn.execute("SELECT goal_id,version,status FROM goal_records WHERE user_id=%s ORDER BY goal_id",(uid,)).fetchall()
        tasks_before=conn.execute("SELECT task_id,version,status FROM goal_tasks WHERE user_id=%s ORDER BY task_id",(uid,)).fetchall()
    req=CrossOwnerInventoryRequest(target=target,expected_governance_revision=1)
    inventory=call(dsn,preview_cross_owner_inventory,auth,req)
    assert not inventory["blockers"],inventory
    ids={surface:{r["identity"]["object_id"] for group in inventory["owners"] for r in group["required"]
                  if r["identity"]["surface"]==surface}
         for surface in ("reflection","intention","goal","task")}
    assert ids["reflection"]=={str(root_id),str(mid_id),str(leaf_id)}
    assert ids["intention"]=={str(intention)}
    assert {str(g0),str(g1),str(g2)}<=ids["goal"]
    assert {str(t0),str(t1),str(t2)}<=ids["task"] and str(other_task) not in ids["task"]
    assert not inventory["dependency_closure_complete"]
    group=next(g for g in inventory["owners"] if g["owner"]=="COGNITION")
    review=review_command(inventory,req,group)
    review=review.model_copy(update={"decisions":tuple(
        d.model_copy(update={"disposition":"REAPPRAISE_OR_REBUILD_REQUIRED"})
        if d.identity.surface=="reflection" and d.identity.object_id==leaf_id else d
        for d in review.decisions)})
    reviewed=call(dsn,preview_cross_owner_review,auth,review)
    assert reviewed["review_recordable"],reviewed
    call(dsn,apply_cross_owner_review,auth,review,confirmed_sha256=reviewed["approval_sha256"])
    request=OwnerRemediationRequest(request_id=uuid4(),review_id=review.request_id,
        owner="COGNITION",object_id=leaf_id,expected_version=1)
    with pytest.raises(PermissionDenied):
        call(dsn,preview_owner_remediation,auth,request.model_copy(update={"object_id":independent_id}))
    draft=call(dsn,preview_owner_remediation,auth,request)
    assert draft["remediation_allowed"],draft
    with pytest.raises(PermissionDenied):
        call(dsn,apply_owner_remediation,replace(auth,principal_id=uuid4()),request,
            confirmed_sha256=draft["approval_sha256"])
    import persona_agent.memory_owner_remediation as remediation
    def reject_event(*args,**kwargs):
        raise VersionConflict("fixture rejected receipt")
    with monkeypatch.context() as patch:
        patch.setattr(remediation,"_event",reject_event)
        with pytest.raises(VersionConflict,match="fixture rejected receipt"):
            call(dsn,apply_owner_remediation,auth,request,confirmed_sha256=draft["approval_sha256"])
    assert revision(dsn,uid,iid)==target.expected_historical_revision
    assert call(dsn,preview_owner_remediation,auth,request)["approval_sha256"]==draft["approval_sha256"]
    result=call(dsn,apply_owner_remediation,auth,request,confirmed_sha256=draft["approval_sha256"])
    assert result["remediation_committed"] and result["outcome"]=="EVIDENCE_REJECTED"
    assert result["final_version"]==2 and not result["execution_authorized"]
    assert not result["dependency_closure_complete"] and not result["erasure_confirmed"]
    assert revision(dsn,uid,iid)==target.expected_historical_revision+1
    assert call(dsn,apply_owner_remediation,auth,request,confirmed_sha256=draft["approval_sha256"])["replayed"]
    assert call(dsn,read_owner_remediation_receipt,auth,request.request_id)["historical_only"]
    assert proposals()=={independent_id} and not intentions()
    with psycopg.connect(dsn,autocommit=True,row_factory=dict_row) as conn:
        assert conn.execute("""SELECT review_status,review_version,content FROM cognitive_reflections
            WHERE reflection_id=%s""",(leaf_id,)).fetchone()==dict(
                review_status="REJECTED",review_version=2,content="Synthetic interpretation")
        assert conn.execute("SELECT status FROM cognitive_intentions WHERE intention_id=%s",(intention,)).fetchone()["status"]=="PROPOSED"
        assert [tuple(r.values()) for r in conn.execute("SELECT goal_id,version,status FROM goal_records WHERE user_id=%s ORDER BY goal_id",(uid,))]==goals_before
        assert [tuple(r.values()) for r in conn.execute("SELECT task_id,version,status FROM goal_tasks WHERE user_id=%s ORDER BY task_id",(uid,))]==tasks_before
        assert startup_blockers(conn,full=True)==[]
        with conn.transaction(force_rollback=True):
            conn.execute("ALTER TABLE cognitive_reflections DISABLE TRIGGER zz_transitive_cognitive_reflection")
            with conn.cursor() as cur,pytest.raises(VersionConflict,match="trigger"):
                remediation_schema_evidence(cur)
    assert call(dsn,capture_remediation_checkpoint,auth)["owner_remediation_count"]==1
