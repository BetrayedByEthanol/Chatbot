"""F7c3d17c: real reviewed exclusions and PostgreSQL late-write fences."""
from dataclasses import replace
from uuid import uuid4

import pytest
psycopg=pytest.importorskip("psycopg")
from psycopg.rows import dict_row

from persona_agent.conversation import acknowledge_text_delivery,prepare_text_context
from persona_agent.dialogue_contracts import (
    DialogueActKind,FocusThreadCommand,OfferDialogueActCommand,RegisterReferentCommand,
)
from persona_agent.dialogue_state import (
    focus_thread,load_active_dialogue,offer_dialogue_act,register_referent,
)
from persona_agent.memory_retrieval import load_topic_attention
from persona_agent.memory_owner_remediation import (
    apply_owner_remediation,preview_owner_remediation,read_owner_remediation_receipt,
)
from persona_agent.memory_owner_remediation_restore import capture_remediation_checkpoint,remediation_schema_evidence
from persona_agent.memory_removal_contracts import MemoryRemovalPlanRequest
from persona_agent.retention_governance_contracts import SetRetentionPolicy
from persona_agent.restore_startup import startup_blockers
from persona_agent.runtime import PermissionDenied,VersionConflict
from persona_agent.tool_contracts import RESOURCE_KEY,SlowTextToolCommand,ToolAuthorizationError,ToolResultNotReady
from persona_agent.tool_gateway import (
    acknowledge_tool_followup,prepare_tool_followup,reconcile_tool_followup,
    respond_to_text_analysis,run_one_text_tool,schedule_text_analysis,
)
from persona_agent.operation_scheduler import configure_resource_pool
from test_phase0_operations import isolate_operation_queue
from test_phase1_conversation import seed,call,actor
from test_phase1_dialogue import base,open_for,revision as dialogue_revision
from test_phase2_memory import turn
from test_mvp07b2_raw_foreground_lineage import delivered
from test_p35_f7c3d3_source_withdrawal import command,commit,revision
from test_p35_f7c3d4_memory_erasure_preparation import fixture,withdraw_all,preview,apply
from test_p35_f7c3d12_governance import record
from test_p35_f7c3d12_governance_contracts import policy_fields
from test_p35_f7c3d17b_conversation_remediation import review_exclusion


def prepare_target(dsn,uid,iid,auth,saved,change,source):
    with psycopg.connect(dsn,autocommit=True) as conn:
        conn.execute("""INSERT INTO memory_claim_support(memory_id,version,conversation_id,source_turn_id,
            user_id,instance_id,source_quote)
            SELECT %s,1,conversation_id,turn_id,user_id,instance_id,input_text
            FROM conversation_turns WHERE user_id=%s AND instance_id=%s AND turn_id=%s""",
            (saved.memory_id,uid,iid,source.turn_id))
    change=withdraw_all(dsn,auth,saved,change)
    assert commit(dsn,auth,command(dsn,uid,iid,saved,change.erasure_request_id,source))["source_withdrawn"]
    change=change.model_copy(update={"expected_historical_revision":revision(dsn,uid,iid)})
    assert apply(dsn,auth,change,preview(dsn,auth,change))["identity_reserved"]
    record(dsn,auth,SetRetentionPolicy(**{**policy_fields(),"policy_ref":change.policy_ref}))
    return MemoryRemovalPlanRequest(memory_id=saved.memory_id,erasure_request_id=change.erasure_request_id,
        requested_version=change.requested_version,preparation_request_id=change.request_id,
        expected_review_revision=1,expected_historical_revision=revision(dsn,uid,iid))


def exclude(dsn,auth,target,surface,oid,outcome,*,monkeypatch=None):
    target=target.model_copy(update={"expected_historical_revision":revision(dsn,auth.user_id,auth.instance_id)})
    request=review_exclusion(dsn,auth,target,"CONVERSATION",surface,oid)
    p=call(dsn,preview_owner_remediation,auth,request)
    assert p["remediation_allowed"],p
    assert p["plan"]["outcome"]==outcome
    with pytest.raises(PermissionDenied):
        call(dsn,apply_owner_remediation,replace(auth,principal_id=uuid4()),request,
            confirmed_sha256=p["approval_sha256"])
    if monkeypatch is not None:
        import persona_agent.memory_owner_remediation as remediation
        def fail_receipt(*args,**kwargs):
            raise VersionConflict("forced receipt rollback")
        with monkeypatch.context() as patch:
            patch.setattr(remediation,"_receipt",fail_receipt)
            with pytest.raises(VersionConflict,match="forced receipt rollback"):
                call(dsn,apply_owner_remediation,auth,request,confirmed_sha256=p["approval_sha256"])
        assert revision(dsn,auth.user_id,auth.instance_id)==target.expected_historical_revision
        assert call(dsn,preview_owner_remediation,auth,request)["approval_sha256"]==p["approval_sha256"]
    result=call(dsn,apply_owner_remediation,auth,request,confirmed_sha256=p["approval_sha256"])
    assert result["remediation_committed"] and result["outcome"]==outcome
    assert not result["execution_authorized"] and not result["erasure_confirmed"]
    assert not result["dependency_closure_complete"] and not result["propagation_complete"]
    assert revision(dsn,auth.user_id,auth.instance_id)==target.expected_historical_revision+1
    assert call(dsn,apply_owner_remediation,auth,request,confirmed_sha256=p["approval_sha256"])["replayed"]
    assert call(dsn,read_owner_remediation_receipt,auth,request.request_id)["historical_only"]
    return target


def marker(conn,uid,iid,oid,surface):
    return conn.execute("SELECT conversation_retention_excluded(%s,%s,%s,%s)",
        (uid,iid,oid,surface)).fetchone()[0]


def add_referent(dsn,uid,iid,conv,source,thread,label):
    oid=uuid4()
    call(dsn,register_referent,actor(uid),RegisterReferentCommand(
        **base(uid,iid,conv,source,dialogue_revision(dsn,uid,conv)),thread_id=thread,
        referent_id=oid,kind="TOPIC",label=label))
    return oid


def test_dialogue_exclusion_keeps_original_state_and_independent_evidence(dsn,monkeypatch):
    uid,iid,sibling=seed(dsn,two=True)
    _,_,auth,_,saved,change=fixture(dsn,uid,iid)
    conv=uuid4()
    origin=turn(dsn,uid,iid,conv,"Garden planning.")
    thread,_=open_for(dsn,uid,iid,conv,origin,"Garden planning")
    good_ref=add_referent(dsn,uid,iid,conv,origin,thread,"Garden design")
    delivered(dsn,uid,origin,"We can discuss the garden.",max_turns=1)
    source=turn(dsn,uid,iid,conv,"Garden progress was slow.")
    call(dsn,focus_thread,actor(uid),FocusThreadCommand(
        **base(uid,iid,conv,source,dialogue_revision(dsn,uid,conv)),thread_id=thread))
    response=delivered(dsn,uid,source,"Which plant was slow?",max_turns=1)
    bad_ref=add_referent(dsn,uid,iid,conv,source,thread,"Slow plant")
    act=uuid4()
    call(dsn,offer_dialogue_act,actor(uid),OfferDialogueActCommand(
        **base(uid,iid,conv,source,dialogue_revision(dsn,uid,conv)),thread_id=thread,
        act_id=act,source_response_id=response.response_id,kind=DialogueActKind.QUESTION,
        label="Which plant was slow?"))
    state=call(dsn,load_active_dialogue,actor(uid),conv)
    assert state.focus_thread_id==thread
    assert {r.referent_id for r in state.referents}=={good_ref,bad_ref}
    assert [a.act_id for a in state.pending_acts]==[act]
    independent=turn(dsn,uid,iid,uuid4(),"Orchid care.")
    clean_thread,_=open_for(dsn,uid,iid,independent.conversation_id,independent,"Orchid care")
    clean_ref=add_referent(dsn,uid,iid,independent.conversation_id,independent,clean_thread,"Orchid")
    target=prepare_target(dsn,uid,iid,auth,saved,change,source)
    # This thread has an independent origin: the linked later withdrawal
    # does not by itself mark the entire thread as excluded.
    assert call(dsn,load_active_dialogue,actor(uid),conv).focus_thread_id==thread
    pending=turn(dsn,uid,iid,conv,"Explain plant care.")
    stale_context=call(dsn,prepare_text_context,actor(uid),pending.turn_id,max_turns=1)
    checkpoint=call(dsn,capture_remediation_checkpoint,auth)
    with psycopg.connect(dsn,autocommit=True) as conn:
        before=(
            conn.execute("SELECT * FROM dialogue_threads WHERE thread_id=%s",(thread,)).fetchone(),
            conn.execute("SELECT * FROM dialogue_referents WHERE referent_id=%s",(bad_ref,)).fetchone(),
            conn.execute("SELECT * FROM dialogue_pending_acts WHERE act_id=%s",(act,)).fetchone(),
            conn.execute("SELECT focus_thread_id,revision FROM conversations WHERE conversation_id=%s",(conv,)).fetchone(),
        )
        assert conn.execute("SELECT dialogue_tool_withdrawn_dependency(%s,%s,%s,%s,'referent')",
            (uid,iid,good_ref,saved.memory_id)).fetchone()==(False,)
    # Parent association is a review obligation, not independent proof.
    rejected=review_exclusion(dsn,auth,target,"CONVERSATION","referent",good_ref)
    assert "OWNER_REMEDIATION_NOT_ELIGIBLE" in call(dsn,preview_owner_remediation,auth,rejected)["blockers"]
    for surface,oid,outcome in (
        ("referent",bad_ref,"REFERENT_EXCLUDED"),
        ("pending_act",act,"PENDING_ACT_EXCLUDED"),
        ("thread",thread,"THREAD_EXCLUDED"),
    ):
        target=exclude(dsn,auth,target,surface,oid,outcome,
            monkeypatch=monkeypatch if surface=="thread" else None)
        with psycopg.connect(dsn,autocommit=True) as conn:
            assert marker(conn,uid,iid,oid,surface)
            assert not marker(conn,uid,sibling,oid,surface)
    state=call(dsn,load_active_dialogue,actor(uid),conv)
    assert state.focus_thread_id is None and not state.pending_acts and not state.referents
    assert thread not in {t.thread_id for t in state.threads}
    assert thread not in {t.thread_id for t in call(dsn,load_topic_attention,actor(uid),conv).topics}
    clean=call(dsn,load_active_dialogue,actor(uid),independent.conversation_id)
    assert clean.focus_thread_id==clean_thread and [r.referent_id for r in clean.referents]==[clean_ref]
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert before[:3]==(
            conn.execute("SELECT * FROM dialogue_threads WHERE thread_id=%s",(thread,)).fetchone(),
            conn.execute("SELECT * FROM dialogue_referents WHERE referent_id=%s",(bad_ref,)).fetchone(),
            conn.execute("SELECT * FROM dialogue_pending_acts WHERE act_id=%s",(act,)).fetchone(),
        )
        assert conn.execute("SELECT focus_thread_id,revision FROM conversations WHERE conversation_id=%s",
            (conv,)).fetchone()==(before[3][0],before[3][1]+3)
        assert not marker(conn,uid,iid,good_ref,"referent")
    from persona_agent.conversation import commit_text_response
    from persona_agent.conversation_contracts import ModelReply,StaleConversation
    with pytest.raises(StaleConversation):
        call(dsn,commit_text_response,actor(uid),stale_context,
            ModelReply(model_id="stale-fixture",text="Old dialogue."),model_generated=True)
    fresh=pending
    with pytest.raises(PermissionDenied):
        call(dsn,focus_thread,actor(uid),FocusThreadCommand(
            **base(uid,iid,conv,fresh,dialogue_revision(dsn,uid,conv)),thread_id=thread))
    with psycopg.connect(dsn,autocommit=True) as conn:
        late=uuid4()
        with pytest.raises(psycopg.Error) as error:
            conn.execute("""INSERT INTO dialogue_referents(referent_id,conversation_id,thread_id,user_id,
                instance_id,kind,label,source_turn_id) VALUES(%s,%s,%s,%s,%s,'TOPIC','stale',%s)""",
                (late,conv,thread,uid,iid,fresh.turn_id))
        assert error.value.sqlstate=="P7501"
        assert conn.execute("SELECT count(*) FROM dialogue_referents WHERE referent_id=%s",(late,)).fetchone()==(0,)
        with pytest.raises(psycopg.Error) as error:
            conn.execute("""INSERT INTO dialogue_turn_links(turn_id,conversation_id,thread_id,user_id,instance_id)
                VALUES(%s,%s,%s,%s,%s)""",(fresh.turn_id,conv,thread,uid,iid))
        assert error.value.sqlstate=="P7501"
    with psycopg.connect(dsn,autocommit=True,row_factory=dict_row) as conn:
        assert startup_blockers(conn,full=True)==[]
        with conn.transaction(force_rollback=True):
            conn.execute("ALTER TABLE dialogue_referents DISABLE TRIGGER zz_dialogue_retention_dialogue_referents")
            with conn.cursor() as cur,pytest.raises(VersionConflict,match="trigger"):
                remediation_schema_evidence(cur)
    now=call(dsn,capture_remediation_checkpoint,auth)
    assert now["owner_remediation_count"]==3 and now["checkpoint_sha256"]!=checkpoint["checkpoint_sha256"]
    target=target.model_copy(update={"expected_historical_revision":revision(dsn,uid,iid)})
    duplicate=review_exclusion(dsn,auth,target,"CONVERSATION","thread",thread)
    assert "OWNER_REMEDIATION_NOT_ELIGIBLE" in call(dsn,preview_owner_remediation,auth,duplicate)["blockers"]


@pytest.mark.parametrize("already_delivered",[False,True])
def test_tool_call_and_delivered_followup_exclusion_are_distinct(dsn,isolate_operation_queue,already_delivered):
    uid,iid,sibling=seed(dsn,two=True)
    _,_,auth,_,saved,change=fixture(dsn,uid,iid)
    conv=uuid4()
    source=turn(dsn,uid,iid,conv,"garden garden rose orchid")
    call(dsn,configure_resource_pool,RESOURCE_KEY,capacity_units=2)
    cmd=SlowTextToolCommand(turn_id=source.turn_id,max_words=2)
    response=call(dsn,respond_to_text_analysis,actor(uid),cmd,await_seconds=0.01)
    call(dsn,acknowledge_text_delivery,actor(uid),response.response_id)
    lease=call(dsn,run_one_text_tool,worker_id="retention-tool-fixture")
    assert lease is not None
    oid=lease.operation_id
    assert call(dsn,reconcile_tool_followup,actor(uid),oid).followup_state=="READY"
    prepared=call(dsn,prepare_tool_followup,actor(uid),oid)
    if already_delivered:
        assert call(dsn,acknowledge_tool_followup,actor(uid),oid).text==prepared.text
    target=prepare_target(dsn,uid,iid,auth,saved,change,source)
    with psycopg.connect(dsn,autocommit=True) as conn:
        before=(
            conn.execute("SELECT * FROM conversation_tool_calls WHERE tool_call_id=%s",(oid,)).fetchone(),
            conn.execute("SELECT * FROM conversation_tool_results WHERE operation_id=%s",(oid,)).fetchall(),
            conn.execute("SELECT * FROM conversation_assistant_followups WHERE tool_call_id=%s",(oid,)).fetchone(),
            conn.execute("SELECT * FROM operations WHERE operation_id=%s",(oid,)).fetchone(),
        )
    if already_delivered:
        target=exclude(dsn,auth,target,"followup",oid,"FOLLOWUP_EXCLUDED")
        with psycopg.connect(dsn,autocommit=True) as conn:
            assert marker(conn,uid,iid,oid,"followup") and not marker(conn,uid,iid,oid,"tool_call")
    target=exclude(dsn,auth,target,"tool_call",oid,"TOOL_CALL_EXCLUDED")
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert marker(conn,uid,iid,oid,"tool_call") and not marker(conn,uid,sibling,oid,"tool_call")
        assert marker(conn,uid,iid,oid,"followup")==already_delivered
        assert before==(
            conn.execute("SELECT * FROM conversation_tool_calls WHERE tool_call_id=%s",(oid,)).fetchone(),
            conn.execute("SELECT * FROM conversation_tool_results WHERE operation_id=%s",(oid,)).fetchall(),
            conn.execute("SELECT * FROM conversation_assistant_followups WHERE tool_call_id=%s",(oid,)).fetchone(),
            conn.execute("SELECT * FROM operations WHERE operation_id=%s",(oid,)).fetchone(),
        )
        assert conn.execute("SELECT count(*) FROM current_conversation_followups WHERE tool_call_id=%s",(oid,)).fetchone()==(0,)
        with pytest.raises(psycopg.Error) as error:
            conn.execute("""INSERT INTO conversation_tool_results(operation_id,claim_generation,result_text)
                VALUES(%s,%s,'late invalidated result')""",(oid,lease.claim_generation+1))
        assert error.value.sqlstate=="P7501"
        if not already_delivered:
            with pytest.raises(psycopg.Error) as error:
                conn.execute("""INSERT INTO conversation_assistant_followups(tool_call_id,conversation_id,turn_id,
                    delivery_turn_id,user_id,instance_id,response_text) VALUES(%s,%s,%s,%s,%s,%s,'late')""",
                    (oid,conv,source.turn_id,source.turn_id,uid,iid))
            assert error.value.sqlstate=="P7501"
    with pytest.raises(ToolResultNotReady):
        call(dsn,acknowledge_tool_followup,actor(uid),oid)
    with pytest.raises(ToolResultNotReady):
        call(dsn,prepare_tool_followup,actor(uid),oid)
    with pytest.raises(ToolAuthorizationError):
        call(dsn,schedule_text_analysis,actor(uid),cmd)
    assert call(dsn,reconcile_tool_followup,actor(uid),oid).followup_state==(
        "DELIVERED" if already_delivered else "SUPPRESSED")
    fresh=turn(dsn,uid,iid,conv,"Explain plant care.")
    context=call(dsn,prepare_text_context,actor(uid),fresh.turn_id)
    assert prepared.text not in [m.content for m in context.messages]


def test_tool_surface_mapping_requires_one_exact_review_decision():
    from types import SimpleNamespace
    from persona_agent.conversation_retention import exclusion_surface,EXCLUSION_OUTCOMES
    oid=uuid4()
    change=SimpleNamespace(owner="CONVERSATION",object_id=oid)
    def decision(surface,disposition="EXCLUDE_FROM_RECALL_REQUIRED",object_id=oid):
        return SimpleNamespace(identity=SimpleNamespace(surface=surface,object_id=object_id),
            disposition=disposition)
    for surface,outcome in (
        ("thread","THREAD_EXCLUDED"),("referent","REFERENT_EXCLUDED"),
        ("pending_act","PENDING_ACT_EXCLUDED"),("tool_call","TOOL_CALL_EXCLUDED"),
        ("followup","FOLLOWUP_EXCLUDED"),
    ):
        review=SimpleNamespace(owner="CONVERSATION",decisions=[decision(surface)])
        assert exclusion_surface(change,review)==surface
        assert EXCLUSION_OUTCOMES[surface]==outcome
    # Tool call and delivered follow-up deliberately share an ID but have
    # separate outcomes; the review must select just one.
    with pytest.raises(PermissionDenied):
        exclusion_surface(change,SimpleNamespace(owner="CONVERSATION",decisions=[
            decision("tool_call"),decision("followup")]))
    assert exclusion_surface(change,SimpleNamespace(owner="CONVERSATION",decisions=[
        decision("tool_call"),decision("followup","PRESERVE_WITH_REVIEW")]))=="tool_call"
    for review in (SimpleNamespace(owner="MEMORY",decisions=[decision("tool_call")]),
                   SimpleNamespace(owner="CONVERSATION",decisions=[decision("followup",object_id=uuid4())])):
        with pytest.raises(PermissionDenied):
            exclusion_surface(change,review)


@pytest.mark.parametrize("resume_mode",["explicit","automatic"])
@pytest.mark.parametrize("hint_kind",["withdrawn_turn","excluded_act"])
def test_clean_thread_progress_preserves_but_does_not_read_ineligible_hint(dsn,resume_mode,hint_kind):
    """An old hint is not renewed evidence when only thread progress changes."""
    from persona_agent.dialogue_contracts import ResolveDialogueActCommand
    from persona_agent.dialogue_state import resolve_dialogue_act
    from test_mvp07b2_dialogue_entity_lineage import set_hint

    uid,iid=seed(dsn)
    _,_,auth,_,saved,change=fixture(dsn,uid,iid)
    conv=uuid4()
    origin=turn(dsn,uid,iid,conv,"Switch the topic to walking.")
    reply=delivered(dsn,uid,origin,
        "Which day would work for you?" if hint_kind=="excluded_act"
        else "We can discuss walking.",max_turns=1)
    active=call(dsn,load_active_dialogue,actor(uid),conv)
    thread=active.focus_thread_id
    assert thread is not None
    assert active.threads[0].title=="walking"
    if hint_kind=="withdrawn_turn":
        source=turn(dsn,uid,iid,conv,"The walking path is paved.")
        set_hint(dsn,uid,iid,conv,source,thread,"Discuss the walking path")
    else:
        # Keep the question's response independent of the withdrawal.
        # Its explicitly cancelled act acquires a later resolution source;
        # cancellation preserves the stored next-action hint.
        act=active.pending_acts[0].act_id
        source=turn(dsn,uid,iid,conv,"Switch the topic to cooking.")
        call(dsn,resolve_dialogue_act,actor(uid),ResolveDialogueActCommand(
            **base(uid,iid,conv,source,dialogue_revision(dsn,uid,conv)),
            act_id=act,outcome=None,cancel=True))
    delivered(dsn,uid,source,"Understood.",max_turns=1)
    switch=turn(dsn,uid,iid,conv,"Switch the topic to gardening.")
    delivered(dsn,uid,switch,"We can discuss gardening.",max_turns=1)
    state=call(dsn,load_active_dialogue,actor(uid),conv)
    assert state.focus_thread_id!=thread
    with psycopg.connect(dsn,autocommit=True) as conn:
        old_hint=conn.execute("""SELECT next_conversational_action,next_action_turn_id,
            next_action_response_id FROM dialogue_threads WHERE thread_id=%s""",
            (thread,)).fetchone()
        assert old_hint[0] is not None
        if hint_kind=="withdrawn_turn":
            assert old_hint[1:]==(source.turn_id,None)
        else:
            assert old_hint[1:]==(None,reply.response_id)

    target=prepare_target(dsn,uid,iid,auth,saved,change,source)
    if hint_kind=="excluded_act":
        # The response itself is still eligible. Only the exact act
        # exclusion is responsible for hiding this hint.
        with psycopg.connect(dsn,autocommit=True) as conn:
            assert conn.execute("""SELECT dialogue_response_sources(%s,%s,%s,%s)
                IS NOT NULL""",(uid,iid,conv,reply.response_id)).fetchone()==(True,)
        target=exclude(dsn,auth,target,"pending_act",act,"PENDING_ACT_EXCLUDED")
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("""SELECT title,next_conversational_action FROM current_dialogue_threads
            WHERE thread_id=%s""",(thread,)).fetchone()==("walking",None)
        assert not marker(conn,uid,iid,thread,"thread")

    resumed=turn(dsn,uid,iid,conv,"Switch the topic to walking.")
    if resume_mode=="explicit":
        call(dsn,focus_thread,actor(uid),FocusThreadCommand(
            **base(uid,iid,conv,resumed,dialogue_revision(dsn,uid,conv)),thread_id=thread))
    else:
        # Real acknowledgement invokes dialogue_integration._focus in its
        # transaction. A rejected deferred trigger would roll back delivery.
        resumed_reply=delivered(dsn,uid,resumed,"We can resume walking.",max_turns=1)
        with psycopg.connect(dsn,autocommit=True) as conn:
            assert conn.execute("""SELECT delivery_status FROM conversation_responses
                WHERE response_id=%s""",(resumed_reply.response_id,)).fetchone()==("DELIVERED",)
    state=call(dsn,load_active_dialogue,actor(uid),conv)
    assert state.focus_thread_id==thread
    assert state.threads[0].next_conversational_action is None
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("""SELECT last_turn_id,next_conversational_action,
            next_action_turn_id,next_action_response_id FROM dialogue_threads WHERE thread_id=%s""",
            (thread,)).fetchone()==(resumed.turn_id,*old_hint)
        assert conn.execute("SELECT thread_id FROM dialogue_turn_links WHERE turn_id=%s",
            (resumed.turn_id,)).fetchone()==(thread,)
        # Changing only the text must not re-admit the old, ineligible pins.
        with pytest.raises(psycopg.Error) as error:
            conn.execute("""UPDATE dialogue_threads SET next_conversational_action='Reintroduced hint'
                WHERE thread_id=%s""",(thread,))
        assert error.value.sqlstate=="P7501"
        assert conn.execute("SELECT next_conversational_action FROM dialogue_threads WHERE thread_id=%s",
            (thread,)).fetchone()==(old_hint[0],)

    # A new hint with current evidence is accepted. Changing just its
    # provenance back to the stale source is independently rejected.
    set_hint(dsn,uid,iid,conv,resumed,thread,"Discuss a fresh walking plan")
    with psycopg.connect(dsn,autocommit=True) as conn:
        with pytest.raises(psycopg.Error) as error:
            conn.execute("""UPDATE dialogue_threads SET next_action_turn_id=%s,
                next_action_response_id=%s WHERE thread_id=%s""",
                (*old_hint[1:],thread))
        assert error.value.sqlstate=="P7501"
        assert conn.execute("""SELECT next_conversational_action FROM current_dialogue_threads
            WHERE thread_id=%s""",(thread,)).fetchone()==("Discuss a fresh walking plan",)
