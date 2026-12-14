"""Persisted owner exclusions preserve history and deny exact stale reuse."""
from dataclasses import replace
from uuid import uuid4

import pytest
psycopg=pytest.importorskip("psycopg")
from psycopg.rows import dict_row

from persona_agent.conversation import lookup_response,prepare_text_context
from persona_agent.conversation_contracts import InvalidatedResponse
from persona_agent.memory_read_policy import summary_range_current_sql,eligible_episode_source_sql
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
from persona_agent.summary_memory import search_episodes
from persona_agent.raw_context import OMITTED_ASSISTANT
from test_phase1_conversation import seed,call,actor
from test_phase2_memory import turn
from test_mvp07b2_raw_foreground_lineage import delivered
from test_p35_f7c3d3_source_withdrawal import command,commit,revision
from test_p35_f7c3d4_memory_erasure_preparation import fixture,withdraw_all,preview,apply
from test_p35_f7c3d12_governance import record
from test_p35_f7c3d12_governance_contracts import policy_fields
from test_p35_f7c3d15_cross_owner_reconciliation import review_command


def insert_summary(conn,uid,iid,first,last,sources,text):
    sid=uuid4()
    lo,hi=(conn.execute("SELECT sequence FROM conversation_turns WHERE turn_id=%s",
                        (t.turn_id,)).fetchone()[0] for t in (first,last))
    conn.execute("""INSERT INTO conversation_summaries(summary_id,conversation_id,user_id,instance_id,
        start_sequence,end_sequence,first_turn_id,last_turn_id,source_digest,summary_text,model_id,source_turn_ids)
        VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'fixture',%s)""",
        (sid,first.conversation_id,uid,iid,lo,hi,first.turn_id,last.turn_id,"0"*64,text,sources))
    return sid


def insert_episode(conn,uid,iid,sid,source):
    eid=uuid4()
    conn.execute("""INSERT INTO memory_episodes(episode_id,summary_id,conversation_id,user_id,instance_id,
        source_turn_id,source_sequence,source_quote,source_turn_at,topic,description,confidence)
        SELECT %s,%s,conversation_id,user_id,instance_id,turn_id,sequence,input_text,created_at,
               'Garden','Garden progress interpretation',0.8
        FROM conversation_turns WHERE user_id=%s AND instance_id=%s AND turn_id=%s""",
        (eid,sid,uid,iid,source.turn_id))
    return eid


def review_exclusion(dsn,auth,target,owner,surface,oid):
    request=CrossOwnerInventoryRequest(target=target,expected_governance_revision=1)
    inventory=call(dsn,preview_cross_owner_inventory,auth,request)
    assert not inventory["blockers"],inventory
    group=next(g for g in inventory["owners"] if g["owner"]==owner)
    cmd=review_command(inventory,request,group)
    matching=[d for d in cmd.decisions if d.identity.surface==surface and d.identity.object_id==oid]
    assert len(matching)==1
    cmd=cmd.model_copy(update={"decisions":tuple(
        d.model_copy(update={"disposition":"EXCLUDE_FROM_RECALL_REQUIRED"})
        if d in matching else d for d in cmd.decisions)})
    p=call(dsn,preview_cross_owner_review,auth,cmd)
    assert p["review_recordable"],p
    call(dsn,apply_cross_owner_review,auth,cmd,confirmed_sha256=p["approval_sha256"])
    return OwnerRemediationRequest(request_id=uuid4(),review_id=cmd.request_id,
        owner=owner,object_id=oid,expected_version=0)


def test_persisted_response_summary_episode_exclusion(dsn,monkeypatch):
    uid,iid,sibling=seed(dsn,two=True)
    _,_,auth,_,saved,change=fixture(dsn,uid,iid)
    conv=uuid4()
    root=turn(dsn,uid,iid,conv,"Garden progress was slow.")
    delivered(dsn,uid,root,"The earlier garden progress.",max_turns=1)
    middle=turn(dsn,uid,iid,conv,"I planted a rose.")
    delivered(dsn,uid,middle,"Remember the earlier garden discussion.",max_turns=2)
    leaf=turn(dsn,uid,iid,conv,"Explain basic garden care.")
    leaf_reply=delivered(dsn,uid,leaf,"The nested garden discussion.",max_turns=2)
    independent=turn(dsn,uid,iid,conv,"Water the orchid.")
    independent_reply=delivered(dsn,uid,independent,"Orchids need drainage.",max_turns=1)
    with psycopg.connect(dsn,autocommit=True) as conn:
        ids=conn.execute("""SELECT source_turn_ids FROM conversation_response_raw_lineage
            WHERE response_id=%s""",(leaf_reply.response_id,)).fetchone()[0]
        assert set(ids)=={root.turn_id,middle.turn_id,leaf.turn_id}
        summary=insert_summary(conn,uid,iid,root,leaf,sorted(ids),"Garden derived summary.")
        episode=insert_episode(conn,uid,iid,summary,leaf)
        clean_summary=insert_summary(conn,uid,iid,independent,independent,[independent.turn_id],"Independent orchid summary.")
        clean_episode=insert_episode(conn,uid,iid,clean_summary,independent)
        conn.execute("""INSERT INTO memory_claim_support(memory_id,version,conversation_id,source_turn_id,
            user_id,instance_id,source_quote) VALUES(%s,1,%s,%s,%s,%s,'Garden progress was slow.')""",
            (saved.memory_id,conv,root.turn_id,uid,iid))
        response_before=conn.execute("SELECT * FROM conversation_responses WHERE response_id=%s",
                                     (leaf_reply.response_id,)).fetchone()
        summary_before=conn.execute("SELECT * FROM conversation_summaries WHERE summary_id=%s",(summary,)).fetchone()
        episode_before=conn.execute("SELECT * FROM memory_episodes WHERE episode_id=%s",(episode,)).fetchone()
    assert call(dsn,lookup_response,actor(uid),leaf.turn_id).response_id==leaf_reply.response_id
    assert {e.episode_id for e in call(dsn,search_episodes,actor(uid),iid,"Garden")}=={episode,clean_episode}
    change=withdraw_all(dsn,auth,saved,change)
    assert commit(dsn,auth,command(dsn,uid,iid,saved,change.erasure_request_id,root))["source_withdrawn"]
    change=change.model_copy(update={"expected_historical_revision":revision(dsn,uid,iid)})
    assert apply(dsn,auth,change,preview(dsn,auth,change))["identity_reserved"]
    target=MemoryRemovalPlanRequest(memory_id=saved.memory_id,erasure_request_id=change.erasure_request_id,
        requested_version=change.requested_version,preparation_request_id=change.request_id,
        expected_review_revision=1,expected_historical_revision=revision(dsn,uid,iid))
    record(dsn,auth,SetRetentionPolicy(**{**policy_fields(),"policy_ref":change.policy_ref}))
    with pytest.raises(InvalidatedResponse):
        call(dsn,lookup_response,actor(uid),leaf.turn_id)
    assert {e.episode_id for e in call(dsn,search_episodes,actor(uid),iid,"Garden")}=={clean_episode}
    assert call(dsn,lookup_response,actor(uid),independent.turn_id).response_id==independent_reply.response_id
    previous=call(dsn,capture_remediation_checkpoint,auth)
    assert previous["owner_remediation_count"]==0

    for owner,surface,oid,outcome,clean in (
        ("CONVERSATION","response",leaf_reply.response_id,"RESPONSE_EXCLUDED",independent_reply.response_id),
        ("CONVERSATION","summary",summary,"SUMMARY_EXCLUDED",clean_summary),
        ("MEMORY","episode",episode,"EPISODE_EXCLUDED",clean_episode)):
        target=target.model_copy(update={"expected_historical_revision":revision(dsn,uid,iid)})
        request=review_exclusion(dsn,auth,target,owner,surface,oid)
        p=call(dsn,preview_owner_remediation,auth,request)
        assert p["remediation_allowed"],p
        assert p["plan"]["outcome"]==outcome
        with pytest.raises(PermissionDenied):
            call(dsn,preview_owner_remediation,auth,request.model_copy(update={"object_id":clean}))
        with pytest.raises(PermissionDenied):
            call(dsn,apply_owner_remediation,replace(auth,principal_id=uuid4()),request,
                confirmed_sha256=p["approval_sha256"])
        if surface=="response":
            # Force failure after insertion of the authoritative marker.
            import persona_agent.memory_owner_remediation as remediation
            def reject_receipt(*args,**kwargs):
                raise VersionConflict("fixture rejected receipt")
            with monkeypatch.context() as patch:
                patch.setattr(remediation,"_receipt",reject_receipt)
                with pytest.raises(VersionConflict,match="fixture rejected receipt"):
                    call(dsn,apply_owner_remediation,auth,request,confirmed_sha256=p["approval_sha256"])
            assert revision(dsn,uid,iid)==target.expected_historical_revision
            assert call(dsn,preview_owner_remediation,auth,request)["approval_sha256"]==p["approval_sha256"]
        result=call(dsn,apply_owner_remediation,auth,request,confirmed_sha256=p["approval_sha256"])
        assert result["remediation_committed"] and result["outcome"]==outcome
        assert result["previous_version"]==0 and result["final_version"]==1
        assert not result["execution_authorized"] and not result["dependency_closure_complete"]
        assert not result["erasure_confirmed"] and not result["propagation_complete"]
        assert revision(dsn,uid,iid)==target.expected_historical_revision+1
        assert call(dsn,apply_owner_remediation,auth,request,confirmed_sha256=p["approval_sha256"])["replayed"]
        assert call(dsn,read_owner_remediation_receipt,auth,request.request_id)["historical_only"]
        with psycopg.connect(dsn,autocommit=True) as conn:
            for obj,expected in ((oid,True),(clean,False)):
                assert conn.execute("SELECT conversation_retention_excluded(%s,%s,%s,%s)",
                    (uid,iid,obj,surface)).fetchone()==(expected,)
            assert conn.execute("SELECT conversation_retention_excluded(%s,%s,%s,%s)",
                (uid,sibling,oid,surface)).fetchone()==(False,)
            with pytest.raises(psycopg.Error):
                conn.execute("DELETE FROM memory_owner_remediation_receipts WHERE request_id=%s",
                             (request.request_id,))
        # A fresh otherwise valid review cannot commit a duplicate marker.
        target=target.model_copy(update={"expected_historical_revision":revision(dsn,uid,iid)})
        duplicate=review_exclusion(dsn,auth,target,owner,surface,oid)
        assert "OWNER_REMEDIATION_NOT_ELIGIBLE" in call(dsn,preview_owner_remediation,auth,duplicate)["blockers"]

    assert call(dsn,lookup_response,actor(uid),independent.turn_id).response_id==independent_reply.response_id
    pending=turn(dsn,uid,iid,conv,"Explain plant care.")
    context=call(dsn,prepare_text_context,actor(uid),pending.turn_id,max_turns=3)
    assert OMITTED_ASSISTANT in [m.content for m in context.messages]
    assert leaf_reply.text not in [m.content for m in context.messages]
    assert root.turn_id not in context.raw_context_fence.source_turn_ids
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT * FROM conversation_responses WHERE response_id=%s",
                            (leaf_reply.response_id,)).fetchone()==response_before
        assert conn.execute("SELECT * FROM conversation_summaries WHERE summary_id=%s",(summary,)).fetchone()==summary_before
        assert conn.execute("SELECT * FROM memory_episodes WHERE episode_id=%s",(episode,)).fetchone()==episode_before
        assert conn.execute(f"""SELECT {summary_range_current_sql("s")} FROM conversation_summaries s
            WHERE s.summary_id=%s""",(clean_summary,)).fetchone()==(True,)
        assert conn.execute(f"""SELECT {eligible_episode_source_sql()} FROM memory_episodes
            WHERE episode_id=%s""",(clean_episode,)).fetchone()==(True,)
        with pytest.raises(psycopg.Error) as error:
            insert_episode(conn,uid,iid,summary,leaf)
        assert error.value.sqlstate=="P7501"
    with psycopg.connect(dsn,autocommit=True,row_factory=dict_row) as conn:
        assert startup_blockers(conn,full=True)==[]
        with conn.transaction(force_rollback=True):
            conn.execute("ALTER TABLE memory_owner_remediation_receipts DISABLE TRIGGER historical_recall_owner_exclusion")
            with conn.cursor() as cur,pytest.raises(VersionConflict,match="trigger"):
                remediation_schema_evidence(cur)
    current=call(dsn,capture_remediation_checkpoint,auth)
    assert current["owner_remediation_count"]==3
    assert current["checkpoint_sha256"]!=previous["checkpoint_sha256"]
