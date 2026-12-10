"""F3c owner-bound routing and authority regressions. No live cloud requests."""
from dataclasses import replace
from uuid import uuid4
import json

import pytest
psycopg=pytest.importorskip("psycopg")
from psycopg.pq import TransactionStatus

from persona_agent.application_auth import (
    issue_application_session,authenticate_application,revoke_application_session,
)
from persona_agent.conversation import ingest_text,prepare_text_context,commit_text_response,lookup_response
from persona_agent.conversation_contracts import ModelUnavailable,StaleConversation,StaleHistoricalContext
from persona_agent.lifecycle import SwitchPersonaCommand,switch_persona
from persona_agent.model_admission import release_stopped_dispatch
from persona_agent.model_probe import probe_model,PROBE_MESSAGES,STRUCTURED_MESSAGES
from persona_agent.model_registry import replace_registry
from persona_agent.model_registry_contracts import RegistrySpec
from persona_agent.registered_model_gateway import credential_environment_name
from persona_agent.runtime import PermissionDenied,StaleSelection,VersionConflict
from persona_agent.runtime_model_routing import RegistryRuntime,bind_conversation
from test_p35_f3a_model_contracts import fixture_spec
from test_p35_f3a_model_registry import operator,replace_command
from test_p35_f3b_runtime_routing import install_models,dispatch_rows,ReplyGateway
from test_phase1_conversation import actor,call,seed,command
from test_phase1_model_gateway import FakeHTTPResponse


@pytest.mark.parametrize("alignment,decision",[("ALIGNED","ACCEPTED"),("UNCERTAIN","DEFERRED")])
def test_registered_semantic_review_commits_once(dsn,monkeypatch,alignment,decision):
    import test_phase3_goals as owner
    from persona_agent.goal_semantic_review import review_pending_subgoal
    uid,iid,root,proposal=owner.pending_reading_habit(dsn)
    _,profiles=install_models(dsn,uid,iid,{"SEMANTIC_REVIEW":("fake-goal-reviewer",),
                                          "CONVERSATION":("unrelated-chat",)})
    review=owner.semantic_command(iid,proposal.proposal_id)
    with psycopg.connect(dsn,autocommit=True) as conn:
        def idle():
            assert conn.info.transaction_status==TransactionStatus.IDLE
        model=owner.FakeSemanticGateway(owner.semantic_finding(alignment=alignment),callback=idle)
        def factory(user,provider,profile,**kwargs):
            assert profile.profile_id==profiles["fake-goal-reviewer"].profile_id
            return model
        monkeypatch.setattr("persona_agent.runtime_model_routing._build_gateway",factory)
        result=review_pending_subgoal(conn,owner.semantic_reviewer(uid),review,RegistryRuntime())
        replay=review_pending_subgoal(conn,owner.semantic_reviewer(uid),review,RegistryRuntime())
    assert result.decision==decision and replay.replayed and model.calls==1
    row,=dispatch_rows(dsn,uid,iid)
    assert row["source_kind"]=="REVIEW" and row["source_id"]==proposal.proposal_id
    assert row["workload"]=="SEMANTIC_REVIEW" and row["owner_result_id"]==review.review_id
    assert row["status"]=="SUCCEEDED" and row["registry_revision"]==1


@pytest.mark.parametrize("workload",["STRATEGY_REVIEW","PROCEDURE_ADVICE"])
def test_registered_advice_is_read_only(dsn,monkeypatch,workload):
    import test_p3_f84_contextual_goal_advice as goal
    import test_p3_f87_procedure_semantic_advice as procedure
    from persona_agent.goal_plan_advice import assess_goal_plan
    from persona_agent.procedure_method_advice import assess_procedure_method
    if workload=="STRATEGY_REVIEW":
        uid,iid,conv,(target,other)=goal.setup(dsn,2)
        goal.add_task(dsn,uid,iid,conv,target,"Inspect the bracket","Bracket inspection recorded")
        view=goal.plan(dsn,uid,iid,target)
        cmd=goal.request(iid,view)
        evaluate=assess_goal_plan
        table,key="goal_plan_reviews","goal_id"
    else:
        uid,iid,conv,parent,template,target,strategy=procedure.linked(dsn)
        cmd=procedure.assess_command(dsn,uid,iid,target)
        evaluate=assess_procedure_method
        table,key="procedure_contribution_reviews","variant_id"
    _,profiles=install_models(dsn,uid,iid,{workload:("contextual-plan-fixture",),
                                          "CONVERSATION":("unrelated-chat",)})
    with psycopg.connect(dsn,autocommit=True) as conn:
        model=goal.ContextGateway(conn)
        def factory(user,provider,profile,**kwargs):
            assert profile.profile_id==profiles["contextual-plan-fixture"].profile_id
            return model
        monkeypatch.setattr("persona_agent.runtime_model_routing._build_gateway",factory)
        result=evaluate(conn,goal.actor(uid),cmd,RegistryRuntime())
        assert result.reason_code=="MODEL_ADVICE" and result.model_id=="contextual-plan-fixture"
        assert result.approval_required and not result.dispatch_authorized and model.calls==1
        # Table and column are fixed test constants, not runtime input.
        assert conn.execute(f"SELECT count(*) FROM {table} WHERE {key}=%s",(target,)).fetchone()==(0,)
    row,=dispatch_rows(dsn,uid,iid)
    assert row["source_kind"]=="REVIEW" and row["source_id"]==target
    assert row["workload"]==workload and row["status"]=="SUCCEEDED"
    assert row["owner_result_id"] is None  # advice is not an authoritative review


def test_registered_method_advice_discards_inflight_revision_change(dsn,monkeypatch):
    import test_p3_f87_procedure_semantic_advice as owner
    from persona_agent.procedure_method_advice import assess_procedure_method
    uid,iid,conv,goal,template,variant,_=owner.linked(dsn)
    cmd=owner.assess_command(dsn,uid,iid,variant)
    install_models(dsn,uid,iid,{"PROCEDURE_ADVICE":("contextual-plan-fixture",)})
    with psycopg.connect(dsn,autocommit=True) as conn:
        model=owner.ContextGateway(conn,callback=lambda:owner.revise(dsn,uid,iid,conv,variant))
        monkeypatch.setattr("persona_agent.runtime_model_routing._build_gateway",lambda *a,**k:model)
        with pytest.raises(VersionConflict,match="procedure method"):
            assess_procedure_method(conn,owner.actor(uid),cmd,RegistryRuntime())
        assert model.calls==1
        assert conn.execute("SELECT count(*) FROM procedure_contribution_reviews WHERE variant_id=%s",
                            (variant,)).fetchone()==(0,)
    row,=dispatch_rows(dsn,uid,iid)
    assert row["status"]=="SUCCEEDED" and row["owner_result_id"] is None


@pytest.mark.parametrize("change",["run","linked_dialogue"])
def test_stale_procedure_context_never_dispatched(dsn,monkeypatch,change):
    import test_mvp03b2_procedure_dialogue_context as owner
    if change=="run":
        uid,iid,old,run,_=owner.setup_run(dsn)
        owner.link_focus(dsn,uid,iid,old,run)
        _,ctx=owner.context_for(dsn,uid,iid,old,"What should I do next?")
    else:
        uid,iid,old,run,_=owner._prior_pending(dsn)
        _,ctx=owner.context_for(dsn,uid,iid,uuid4(),"Can we resume the Nginx TLS setup?")
        assert ctx.procedure_fence.prior_conversation_id==old
    assert ctx.procedure_fence is not None
    install_models(dsn,uid,iid,{"CONVERSATION":("local-chat",)})
    monkeypatch.setattr("persona_agent.runtime_model_routing._build_gateway",
                        lambda *a,**k:pytest.fail("stale procedure context sent"))
    with psycopg.connect(dsn,autocommit=True) as conn:
        bound=bind_conversation(conn,RegistryRuntime(),owner.actor(uid),ctx)
        if change=="run":
            owner.run_status(dsn,uid,iid,uuid4(),run,2,"PAUSE")
        else:
            owner.turn(dsn,uid,iid,old,"I have a new answer about hostname.")
        with pytest.raises(StaleConversation,match="procedure context|linked dialogue"):
            bound.generate(ctx.messages)
    assert dispatch_rows(dsn,uid,iid)==[]


@pytest.mark.parametrize("action",["DISABLE","RESET"])
def test_predictive_authority_rechecked_before_registered_dispatch(dsn,monkeypatch,action):
    import test_p2f11_predictive_admission as owner
    local_actor,local_call,incoming,local_seed=owner.helpers()
    uid,iid=local_seed(dsn)
    owner.set_enabled(dsn,uid,iid,0,True)
    source=incoming(dsn,uid,iid,uuid4(),"I walked yesterday.")
    turn=incoming(dsn,uid,iid,uuid4(),"What should we discuss?")
    context=local_call(dsn,prepare_text_context,local_actor(uid),turn.turn_id,max_turns=1)
    fence=owner.capture(dsn,uid,iid,source)
    assert fence is not None and context.predictive_fence is None
    prepared=replace(context,predictive_fence=fence)
    install_models(dsn,uid,iid,{"CONVERSATION":("local-chat",)})
    monkeypatch.setattr("persona_agent.runtime_model_routing._build_gateway",
                        lambda *a,**k:pytest.fail("withdrawn predictive context sent"))
    with psycopg.connect(dsn,autocommit=True) as conn:
        bound=bind_conversation(conn,RegistryRuntime(),local_actor(uid),prepared)
        if action=="DISABLE":
            owner.set_enabled(dsn,uid,iid,1,False)
        else:
            owner.reset(dsn,uid,iid,1)
        with pytest.raises(StaleHistoricalContext):
            bound.generate(prepared.messages)
    assert dispatch_rows(dsn,uid,iid)==[]


@pytest.mark.parametrize("boundary",["BEFORE_DISPATCH","BEFORE_COMMIT"])
@pytest.mark.parametrize("change",["SWITCH","REVOKE_SESSION"])
def test_registered_conversation_authority_fences(dsn,monkeypatch,boundary,change):
    uid,iid,other=seed(dsn,two=True)
    install_models(dsn,uid,iid,{"CONVERSATION":("local-chat",)})
    credential=call(dsn,issue_application_session,operator(uid),iid,1)
    identity=call(dsn,authenticate_application,credential.token)
    turn=call(dsn,ingest_text,identity.actor,command(iid,identity.conversation_id,"Explain an oak tree."))
    context=call(dsn,prepare_text_context,identity.actor,turn.turn_id)
    seen=[]
    def factory(user,provider,profile,**kwargs):
        seen.append(profile.profile_id)
        return ReplyGateway(profile.model)
    monkeypatch.setattr("persona_agent.runtime_model_routing._build_gateway",factory)
    def withdraw():
        if change=="SWITCH":
            call(dsn,switch_persona,actor(uid),SwitchPersonaCommand(
                expected_instance_id=iid,target_instance_id=other,expected_generation=1,idempotency_key=uuid4().hex))
        else:
            call(dsn,revoke_application_session,operator(uid),identity.session_id)
    error=StaleSelection if change=="SWITCH" else PermissionDenied
    with psycopg.connect(dsn,autocommit=True) as conn:
        bound=bind_conversation(conn,RegistryRuntime(),identity.actor,context)
        if boundary=="BEFORE_DISPATCH":
            withdraw()
            with pytest.raises(error):
                bound.generate(context.messages)
            assert not seen and dispatch_rows(dsn,uid,iid)==[]
        else:
            generated=bound.generate(context.messages)
            withdraw()
            with pytest.raises(error):
                commit_text_response(conn,identity.actor,context,generated,model_generated=True)
            row,=dispatch_rows(dsn,uid,iid)
            assert row["status"]=="SUCCEEDED" and row["owner_result_id"] is None
            assert len(seen)==1
        assert conn.execute("SELECT count(*) FROM conversation_responses WHERE turn_id=%s",
                            (turn.turn_id,)).fetchone()==(0,)


@pytest.mark.parametrize("boundary",["BEFORE_DISPATCH","IN_FLIGHT"])
def test_cancelled_summary_does_not_commit_registered_result(dsn,monkeypatch,boundary):
    import test_phase2_summaries as owner
    import persona_agent.runtime_model_routing as routing
    from persona_agent.operation_control import CancelOperationCommand,cancel_operation,acknowledge_cancel
    from persona_agent.operation_contracts import StaleOperation
    from persona_agent.summary_memory import run_summary
    uid,iid,_=owner.seed(dsn)
    conv=uuid4()
    owner.history(dsn,uid,iid,conv)
    owner.schedule(dsn,uid,iid,conv,max_turns=5)
    lease=owner.claim(dsn)
    install_models(dsn,uid,iid,{"SHORT_SUMMARY":("fake-summary-v1",)})
    model=owner.FixedSummary()
    def cancel():
        with psycopg.connect(dsn,autocommit=True) as conn:
            version=conn.execute("SELECT version FROM operations WHERE operation_id=%s",
                                 (lease.operation_id,)).fetchone()[0]
        call(dsn,cancel_operation,owner.actor(uid),CancelOperationCommand(
            operation_id=lease.operation_id,expected_version=version,idempotency_key=uuid4().hex))
    if boundary=="BEFORE_DISPATCH":
        original=routing.bind_operation
        def bound_then_cancel(*args,**kwargs):
            result=original(*args,**kwargs)
            cancel()
            return result
        monkeypatch.setattr(routing,"bind_operation",bound_then_cancel)
        monkeypatch.setattr(routing,"_build_gateway",lambda *a,**k:pytest.fail("cancelled claim sent"))
    else:
        original=model.generate
        def generate(messages):
            result=original(messages)
            cancel()
            return result
        model.generate=generate
        monkeypatch.setattr(routing,"_build_gateway",lambda *a,**k:model)
    with pytest.raises(StaleOperation):
        owner.call(dsn,run_summary,lease,RegistryRuntime())
    rows=dispatch_rows(dsn,uid,iid)
    if boundary=="BEFORE_DISPATCH":
        assert rows==[] and model.calls==0
    else:
        row,=rows
        assert model.calls==1 and row["status"]=="SUCCEEDED" and row["owner_result_id"] is None
    call(dsn,acknowledge_cancel,lease)
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT summary_watermark FROM conversations WHERE conversation_id=%s",
                            (conv,)).fetchone()==(0,)
        assert conn.execute("SELECT status FROM operations WHERE operation_id=%s",
                            (lease.operation_id,)).fetchone()==("CANCELLED",)


@pytest.mark.parametrize("structured",[False,True])
def test_inflight_cloud_probe_retains_revision_and_revocation_blocks_next(dsn,monkeypatch,structured):
    uid,iid=seed(dsn)
    spec=fixture_spec()
    cloud=spec.providers[1]
    ref=cloud.credential
    profile=spec.profiles[2]
    call(dsn,replace_registry,operator(uid),replace_command(iid,spec))
    env={credential_environment_name(uid,ref):"synthetic-test-secret"}
    seen=[]
    def transport(req,timeout):
        assert req.full_url=="https://api.openai.com/v1/chat/completions"
        assert req.get_header("Authorization")=="Bearer synthetic-test-secret"
        data=json.loads(req.data)
        seen.append(data)
        assert data["messages"]==[{"role":m.role,"content":m.content}
            for m in (STRUCTURED_MESSAGES if structured else PROBE_MESSAGES)]
        assert data["store"] is False
        active,=dispatch_rows(dsn,uid,iid)
        assert active["status"]=="ACTIVE" and active["registry_revision"]==1
        changed=spec.model_dump(mode="json")
        changed["providers"][1]["enabled"]=False
        changed["revoked_credentials"]=[str(ref.credential_id)]
        call(dsn,replace_registry,operator(uid),replace_command(iid,RegistrySpec.model_validate(changed),1))
        return FakeHTTPResponse(json.dumps({"choices":[{"finish_reason":"stop",
            "message":{"content":'{"ok":true}' if structured else "OK"}}]}).encode())
    monkeypatch.setattr("persona_agent.registered_model_gateway.restricted_open",transport)
    result=call(dsn,probe_model,operator(uid),iid,profile_id=profile.profile_id,structured=structured,env=env)
    assert result.outcome=="SUCCESS" and result.registry_revision==1 and len(seen)==1
    assert call(dsn,probe_model,operator(uid),iid,profile_id=profile.profile_id,
                structured=structured,env=env).outcome=="UNAVAILABLE"
    row,=dispatch_rows(dsn,uid,iid)
    assert row["registry_revision"]==1 and row["status"]=="SUCCEEDED"
    assert row["data_class"]=="SYNTHETIC" and row["owner_result_id"] is None
    assert "synthetic-test-secret" not in repr(row) and len(seen)==1


def test_stopped_dispatch_fences_late_transport_completion(dsn,monkeypatch):
    uid,iid=seed(dsn)
    install_models(dsn,uid,iid,{"CONVERSATION":("local-chat",)})
    turn=call(dsn,ingest_text,actor(uid),command(iid,text="Explain a garden ecosystem."))
    context=call(dsn,prepare_text_context,actor(uid),turn.turn_id)
    def reconcile():
        active,=dispatch_rows(dsn,uid,iid)
        # Simulate a delayed reply racing an operator-confirmed stop.
        # This is NOT a procedure for stopping a genuinely running provider.
        assert call(dsn,release_stopped_dispatch,operator(uid),iid,active["dispatch_id"])
    monkeypatch.setattr("persona_agent.runtime_model_routing._build_gateway",
        lambda *a,**k:ReplyGateway("local-chat",callback=reconcile))
    with psycopg.connect(dsn,autocommit=True) as conn:
        bound=bind_conversation(conn,RegistryRuntime(),actor(uid),context)
        with pytest.raises(ModelUnavailable,match="no longer current"):
            bound.generate(context.messages)
    row,=dispatch_rows(dsn,uid,iid)
    assert row["status"]=="STOPPED" and row["owner_result_id"] is None
    assert call(dsn,lookup_response,actor(uid),turn.turn_id) is None


def test_expired_summary_lease_rechecked_after_binding(dsn,monkeypatch):
    import test_phase2_summaries as owner
    import persona_agent.runtime_model_routing as routing
    from persona_agent.operation_control import (
        CancelOperationCommand,cancel_operation,reap_stale_operations,
    )
    from persona_agent.operation_contracts import StaleOperation,Status
    from persona_agent.summary_memory import run_summary
    uid,iid,_=owner.seed(dsn)
    conv=uuid4()
    owner.history(dsn,uid,iid,conv)
    scheduled=owner.schedule(dsn,uid,iid,conv,max_turns=5)
    lease=owner.claim(dsn)
    assert lease.operation_id==scheduled.operation_id
    install_models(dsn,uid,iid,{"SHORT_SUMMARY":("fake-summary-v1",)})
    original=routing.bind_operation
    def expire(*args,**kwargs):
        bound=original(*args,**kwargs)
        # Existing recovery fixture uses the same server-clock expiry
        # injection; no sleep or modification of the runtime clock.
        with psycopg.connect(dsn,autocommit=True) as conn:
            conn.execute("UPDATE operations SET lease_until=clock_timestamp()-interval '1 second' WHERE operation_id=%s",
                         (lease.operation_id,))
        return bound
    monkeypatch.setattr(routing,"bind_operation",expire)
    monkeypatch.setattr(routing,"_build_gateway",lambda *a,**k:pytest.fail("expired lease sent"))
    with pytest.raises(StaleOperation):
        owner.call(dsn,run_summary,lease,RegistryRuntime())
    assert dispatch_rows(dsn,uid,iid)==[]
    assert call(dsn,reap_stale_operations)>=1
    with psycopg.connect(dsn,autocommit=True) as conn:
        status,version=conn.execute(
            "SELECT status,version FROM operations WHERE operation_id=%s",
            (lease.operation_id,),
        ).fetchone()
        assert status=="RETRY_WAIT"
        assert conn.execute(
            "SELECT summary_watermark FROM conversations WHERE conversation_id=%s",
            (conv,),
        ).fetchone()==(0,)
    # Recovery deliberately makes this operation eligible for another claim.
    # Retire only our synthetic operation through the normal owner API:
    # the session-scoped test DB shares its queue with later Background tests.
    assert call(dsn,cancel_operation,owner.actor(uid),CancelOperationCommand(
        operation_id=lease.operation_id,expected_version=version,
        idempotency_key=uuid4().hex))==Status.CANCELLED
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute(
            "SELECT status FROM operations WHERE operation_id=%s",
            (lease.operation_id,),
        ).fetchone()==("CANCELLED",)


def test_inflight_registry_change_preserves_exact_committed_revision(dsn,monkeypatch):
    from persona_agent.conversation import respond_to_text
    from persona_agent.inspection_views import trace_turn
    from test_p35_f2a_developer_cli import credential
    uid,iid=seed(dsn)
    spec,profiles=install_models(dsn,uid,iid,{"CONVERSATION":("original",)})
    turn=call(dsn,ingest_text,actor(uid),command(iid,text="Explain a garden ecosystem."))
    def edit():
        data=spec.model_dump(mode="json")
        data["profiles"][0]["model"]="replacement"
        call(dsn,replace_registry,operator(uid),replace_command(iid,RegistrySpec.model_validate(data),1))
    seen=[]
    def factory(user,provider,profile,**kwargs):
        seen.append(profile.model)
        return ReplyGateway(profile.model,callback=edit if profile.model=="original" else None)
    monkeypatch.setattr("persona_agent.runtime_model_routing._build_gateway",factory)
    first=call(dsn,respond_to_text,actor(uid),turn.turn_id,RegistryRuntime())
    assert first.model_id=="original"
    next_turn=call(dsn,ingest_text,actor(uid),command(iid,text="Describe an oak tree."))
    second=call(dsn,respond_to_text,actor(uid),next_turn.turn_id,RegistryRuntime())
    assert second.model_id=="replacement" and seen==["original","replacement"]
    inspector=credential(dsn,uid,iid)
    # Fresh connections resolve the original immutable dispatch, not the
    # current revision of the same profile UUID.
    old=call(dsn,trace_turn,inspector.token,iid,turn.turn_id)
    new=call(dsn,trace_turn,inspector.token,iid,next_turn.turn_id)
    assert old["model_profile"]["registry_revision"]==1
    assert new["model_profile"]["registry_revision"]==2
    assert old["model_profile"]["profile_id"]==new["model_profile"]["profile_id"]==profiles["original"].profile_id
    rows=dispatch_rows(dsn,uid,iid)
    assert [r["owner_result_id"] for r in rows]==[first.response_id,second.response_id]
