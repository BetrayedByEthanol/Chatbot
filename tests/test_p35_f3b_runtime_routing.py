"""Registered runtime integration: real owners, PostgreSQL and fake transport."""
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from uuid import UUID,uuid4
import json
import os

import pytest
psycopg=pytest.importorskip("psycopg")

from persona_agent.application_auth import issue_application_session
from persona_agent.application_host import AuthenticatedTextApplication
from persona_agent.conversation import ingest_text,prepare_text_context,respond_to_text
from persona_agent.conversation_contracts import ModelReply,ModelUnavailable
from persona_agent.model_admission import release_stopped_dispatch
from persona_agent.model_probe import probe_model
from persona_agent.model_registry import replace_registry
from persona_agent.model_registry_contracts import (
    ProviderConfig,ModelProfile,RegistrySpec,RoutingPolicy,PersonaRestriction,
    Workload,RoutingMode,
)
from persona_agent.runtime_model_routing import (
    RegistryRuntime,configured_gateway,registry_mode_enabled,bind_conversation,
)
from persona_agent.runtime import PermissionDenied
from persona_agent.inspection_views import trace_turn,trace_operation
from test_p35_f3a_model_registry import operator,replace_command
from test_p35_f3a_model_contracts import fixture_spec
from test_phase1_conversation import actor,call,seed,command
from test_p35_f2a_developer_cli import credential,submit,ack,cli


def install_models(dsn,uid,iid,assignments,*,structured=(),context_limit=48000,concurrent=1):
    """assignments maps owner workload names to ordered model names."""
    provider=ProviderConfig(provider_id=uuid4(),kind="OLLAMA",endpoint="http://127.0.0.1:11434")
    by_model={}
    policies=[]
    for workload,names in assignments.items():
        ids=[]
        for name in names:
            if name not in by_model:
                by_model[name]=dict(profile_id=uuid4(),provider_id=provider.provider_id,model=name,
                    capabilities=("TEXT","STRUCTURED") if name in structured else ("TEXT",),
                    allowed_workloads=[],max_context_chars=context_limit,max_output_tokens=8192,
                    max_concurrent=concurrent)
            by_model[name]["allowed_workloads"].append(workload)
            ids.append(by_model[name]["profile_id"])
        policies.append(RoutingPolicy(workload=workload,
            mode="FIXED" if len(ids)==1 else "FALLBACK",profile_ids=tuple(ids)))
    profiles={name:ModelProfile.model_validate(value) for name,value in by_model.items()}
    spec=RegistrySpec(providers=(provider,),profiles=tuple(profiles.values()),policies=tuple(policies))
    call(dsn,replace_registry,operator(uid),replace_command(iid,spec))
    return spec,profiles


def dispatch_rows(dsn,uid,iid):
    from psycopg.rows import dict_row
    with psycopg.connect(dsn,autocommit=True,row_factory=dict_row) as conn:
        return conn.execute("""SELECT * FROM model_dispatches WHERE user_id=%s AND instance_id=%s
                               ORDER BY created_at,dispatch_id""",(uid,iid)).fetchall()


class ReplyGateway:
    def __init__(self,model,*,callback=None,text="Registered reply."):
        self.model=model
        self.callback=callback
        self.text=text

    def generate(self,messages):
        if self.callback:
            self.callback()
        return ModelReply(model_id=self.model,text=self.text)


def test_explicit_mode_and_legacy_default():
    from persona_agent.model_gateway import OllamaChatGateway
    assert not registry_mode_enabled({})
    assert registry_mode_enabled({"PERSONA_MODEL_ROUTING":"registry"})
    with pytest.raises(ValueError):
        registry_mode_enabled({"PERSONA_MODEL_ROUTING":"auto"})
    assert type(configured_gateway(None,registry=True)) is RegistryRuntime
    assert type(configured_gateway("legacy",registry=False)) is OllamaChatGateway


def test_authenticated_runtime_routes_and_preserves_historical_attribution(dsn,monkeypatch):
    uid,iid,other=seed(dsn,two=True)
    spec,profiles=install_models(dsn,uid,iid,{"CONVERSATION":("local-chat",)})
    seen=[]
    def factory(user,provider,profile,**kwargs):
        assert user==uid and provider.kind.value=="OLLAMA"
        seen.append(profile.model)
        return ReplyGateway(profile.model)
    monkeypatch.setattr("persona_agent.runtime_model_routing._build_gateway",factory)
    from test_p35_f1_inspection import operator as app_operator
    token=call(dsn,issue_application_session,app_operator(uid),iid,1)
    app=AuthenticatedTextApplication(dsn,RegistryRuntime())
    reply=submit(app,token,"Tell me about blue whales.","registered-first")
    assert reply["type"]=="reply" and reply["text"]=="Registered reply."
    assert ack(app,token,reply)["type"]=="ack"
    inspector=credential(dsn,uid,iid)
    trace=call(dsn,trace_turn,inspector.token,iid,UUID(reply["turn_id"]))
    assert trace["model_profile"]["profile_id"]==profiles["local-chat"].profile_id
    assert trace["model_profile"]["registry_revision"]==1
    row=trace["model_dispatches"]["records"][0]
    assert row["owner_result_id"]==UUID(reply["response_id"]) and row["status"]=="SUCCEEDED"
    assert row["workload"]=="CONVERSATION" and row["data_class"]=="PRIVATE"
    assert "Tell me about blue whales" not in repr(trace) and "Registered reply." not in repr(trace)
    edited=spec.model_dump(mode="json")
    edited["profiles"][0]["model"]="local-chat-v2"
    call(dsn,replace_registry,operator(uid),replace_command(iid,RegistrySpec.model_validate(edited),1))
    replay=submit(app,token,"Tell me about blue whales.","registered-first")
    assert replay["type"]=="reply" and replay["replayed"]
    second=submit(app,token,"Describe a starfish.","registered-second")
    assert second["type"]=="reply"
    assert seen==["local-chat","local-chat-v2"]
    old=call(dsn,trace_turn,inspector.token,iid,UUID(reply["turn_id"]))
    assert old["model_profile"]["registry_revision"]==1
    new=call(dsn,trace_turn,inspector.token,iid,UUID(second["turn_id"]))
    assert new["model_profile"]["registry_revision"]==2
    other_token=credential(dsn,uid,other)
    code,out,err=cli(dsn,other,other_token,"inspect","models","--format","json")
    assert code==0 and not err
    assert not json.loads(out)["dispatches"]["records"]
    with pytest.raises(PermissionDenied):
        call(dsn,trace_turn,other_token.token,iid,UUID(reply["turn_id"]))


@pytest.mark.parametrize("kind",["missing","disabled","cloud","narrowed"])
def test_unavailable_registry_route_never_uses_legacy_or_cloud(dsn,monkeypatch,kind):
    uid,iid=seed(dsn)
    if kind!="missing":
        spec=fixture_spec()
        data=spec.model_dump(mode="json")
        if kind=="disabled":
            data["policies"]=[{"workload":"CONVERSATION","mode":"DISABLED","profile_ids":[]}]
        elif kind=="cloud":
            # Even an explicitly conversation-enabled cloud profile is
            # synthetic-only, so private runtime dispatch cannot use it.
            data["profiles"][2]["allowed_workloads"]=["CONVERSATION"]
            data["policies"]=[{"workload":"CONVERSATION","mode":"FIXED",
                               "profile_ids":[data["profiles"][2]["profile_id"]]}]
        else:
            data["restrictions"]=[{"instance_id":str(iid),"workload":"CONVERSATION","profile_ids":[]}]
        call(dsn,replace_registry,operator(uid),replace_command(iid,RegistrySpec.model_validate(data)))
    def forbidden(*args,**kwargs):
        pytest.fail("ineligible provider must never be constructed")
    monkeypatch.setattr("persona_agent.runtime_model_routing._build_gateway",forbidden)
    entered=call(dsn,ingest_text,actor(uid),command(iid,text="Explain a garden ecosystem."))
    with pytest.raises(ModelUnavailable):
        call(dsn,respond_to_text,actor(uid),entered.turn_id,RegistryRuntime())
    row=dispatch_rows(dsn,uid,iid)[0]
    assert row["status"]=="REJECTED" and row["profile_id"] is None
    assert row["reason"]=={"missing":"NO_POLICY","disabled":"DISABLED",
                           "cloud":"DATA_DENIED","narrowed":"PERSONA_RESTRICTED"}[kind]
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT status FROM conversation_turns WHERE turn_id=%s",(entered.turn_id,)).fetchone()==("PENDING",)


def test_registry_edit_between_context_binding_and_admission_is_rejected(dsn,monkeypatch):
    uid,iid=seed(dsn)
    spec,profiles=install_models(dsn,uid,iid,{"CONVERSATION":("local-chat",)})
    entered=call(dsn,ingest_text,actor(uid),command(iid,text="Explain a plant cell."))
    with psycopg.connect(dsn,autocommit=True) as conn:
        context=prepare_text_context(conn,actor(uid),entered.turn_id)
        bound=bind_conversation(conn,RegistryRuntime(),actor(uid),context)
        disabled=spec.model_dump(mode="json")
        disabled["policies"]=[{"workload":"CONVERSATION","mode":"DISABLED","profile_ids":[]}]
        call(dsn,replace_registry,operator(uid),replace_command(iid,RegistrySpec.model_validate(disabled),1))
        monkeypatch.setattr("persona_agent.runtime_model_routing._build_gateway",
                            lambda *a,**k:pytest.fail("revoked route constructed"))
        with pytest.raises(ModelUnavailable):
            bound.generate(context.messages)
    row=dispatch_rows(dsn,uid,iid)[0]
    assert row["status"]=="REJECTED" and row["reason"]=="STALE_REGISTRY"
    assert row["registry_revision"]==1


@pytest.mark.parametrize("fallback",[False,True])
def test_profile_capacity_shared_by_private_requests_and_probes(dsn,monkeypatch,fallback):
    uid,iid=seed(dsn)
    names=("primary","backup") if fallback else ("primary",)
    spec,profiles=install_models(dsn,uid,iid,{"CONVERSATION":names})
    first=call(dsn,ingest_text,actor(uid),command(iid,text="Explain an oak tree."))
    second=call(dsn,ingest_text,actor(uid),command(iid,text="Explain a maple tree."))
    entered,release=Event(),Event()
    seen=[]
    def blocked():
        entered.set()
        if not release.wait(10):
            raise AssertionError("test did not release model request")
    def factory(user,provider,profile,**kwargs):
        seen.append(profile.model)
        return ReplyGateway(profile.model,callback=blocked if profile.model=="primary" else None)
    monkeypatch.setattr("persona_agent.runtime_model_routing._build_gateway",factory)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future=pool.submit(call,dsn,respond_to_text,actor(uid),first.turn_id,RegistryRuntime())
        try:
            assert entered.wait(5)
            # If a transaction or registry lock were held over IO, these
            # independent admission reads/updates could not finish.
            rows=dispatch_rows(dsn,uid,iid)
            assert len(rows)==1 and rows[0]["status"]=="ACTIVE"
            monkeypatch.setattr("persona_agent.model_probe._build_gateway",
                lambda *a,**k:ReplyGateway("primary",callback=lambda:pytest.fail("full profile probe dispatched")))
            probe=call(dsn,probe_model,operator(uid),iid,profile_id=profiles["primary"].profile_id)
            assert probe.outcome=="UNAVAILABLE"
            # Bind a genuine second pending-turn owner context without
            # committing it, so it cannot change the first turn's lineage.
            with psycopg.connect(dsn,autocommit=True) as conn:
                ctx=prepare_text_context(conn,actor(uid),second.turn_id)
                bound=bind_conversation(conn,RegistryRuntime(),actor(uid),ctx)
                if fallback:
                    assert bound.generate(ctx.messages).model_id=="backup"
                else:
                    with pytest.raises(ModelUnavailable):
                        bound.generate(ctx.messages)
            rows=dispatch_rows(dsn,uid,iid)
            other=next(r for r in rows if r["source_id"]==second.turn_id)
            assert other["decisions"][0]["reason"]=="CAPACITY"
            assert other["status"]==("SUCCEEDED" if fallback else "REJECTED")
        finally:
            release.set()
        assert future.result(timeout=10).model_id=="primary"
    assert seen==(["primary","backup"] if fallback else ["primary"])


def test_interrupted_request_not_released_on_registry_revision_change(dsn,monkeypatch):
    uid,iid=seed(dsn)
    spec,profiles=install_models(dsn,uid,iid,{"CONVERSATION":("primary",)})
    turn=call(dsn,ingest_text,actor(uid),command(iid,text="Explain photosynthesis."))
    class HostStopped(BaseException):
        pass
    def stopped():
        raise HostStopped()
    monkeypatch.setattr("persona_agent.runtime_model_routing._build_gateway",
                        lambda *a,**k:ReplyGateway("primary",callback=stopped))
    with pytest.raises(HostStopped):
        call(dsn,respond_to_text,actor(uid),turn.turn_id,RegistryRuntime())
    active=dispatch_rows(dsn,uid,iid)[0]
    assert active["status"]=="ACTIVE"
    call(dsn,replace_registry,operator(uid),replace_command(iid,spec,1))
    with pytest.raises(ModelUnavailable):
        call(dsn,respond_to_text,actor(uid),turn.turn_id,RegistryRuntime())
    assert dispatch_rows(dsn,uid,iid)[-1]["reason"]=="SOURCE_BUSY"
    with pytest.raises(PermissionDenied):
        call(dsn,release_stopped_dispatch,actor(uid),iid,active["dispatch_id"])
    foreign,other=seed(dsn)
    assert not call(dsn,release_stopped_dispatch,operator(foreign),other,active["dispatch_id"])
    assert call(dsn,release_stopped_dispatch,operator(uid),iid,active["dispatch_id"])
    assert not call(dsn,release_stopped_dispatch,operator(uid),iid,active["dispatch_id"])
    monkeypatch.setattr("persona_agent.runtime_model_routing._build_gateway",
                        lambda *a,**k:ReplyGateway("primary"))
    reply=call(dsn,respond_to_text,actor(uid),turn.turn_id,RegistryRuntime())
    rows=dispatch_rows(dsn,uid,iid)
    assert rows[0]["status"]=="STOPPED"
    assert rows[-1]["registry_revision"]==2 and rows[-1]["owner_result_id"]==reply.response_id


def test_no_fallback_after_provider_failure(dsn,monkeypatch):
    uid,iid=seed(dsn)
    install_models(dsn,uid,iid,{"CONVERSATION":("primary","backup")})
    seen=[]
    def factory(user,provider,profile,**kwargs):
        seen.append(profile.model)
        def fail():
            raise ModelUnavailable("sanitized provider failure")
        return ReplyGateway(profile.model,callback=fail)
    monkeypatch.setattr("persona_agent.runtime_model_routing._build_gateway",factory)
    turn=call(dsn,ingest_text,actor(uid),command(iid,text="Explain a bird nest."))
    with pytest.raises(ModelUnavailable):
        call(dsn,respond_to_text,actor(uid),turn.turn_id,RegistryRuntime())
    assert seen==["primary"]
    row=dispatch_rows(dsn,uid,iid)[0]
    assert row["status"]=="FAILED" and row["owner_result_id"] is None


def test_registered_summary_and_cognition_use_distinct_owner_workloads(dsn,monkeypatch):
    import test_phase2_summaries as summaries
    import test_phase2_cognition as cognition
    from persona_agent.summary_memory import run_summary
    from persona_agent.cognitive_engine import run_cognition,schedule_cognition
    from persona_agent.operation_scheduler import configure_resource_pool
    from persona_agent.cognitive_contracts import COGNITIVE_RESOURCE
    uid,iid,_=summaries.seed(dsn)
    call(dsn,configure_resource_pool,COGNITIVE_RESOURCE,capacity_units=3,p0_reserved_units=1)
    spec,profiles=install_models(dsn,uid,iid,{"SHORT_SUMMARY":("fake-summary-v1",),
                                          "LONG_SUMMARY":("long-summary",),
                                          "COGNITIVE_REFLECTION":("fake-cognitive-model",)})
    small=uuid4()
    summaries.history(dsn,uid,iid,small)
    summaries.schedule(dsn,uid,iid,small,max_turns=5)
    short_lease=summaries.claim(dsn)
    long=uuid4()
    for i in range(6):
        summaries.add_turn(dsn,uid,iid,long,("Garden discussion "+str(i)+" ")*200)
    summaries.schedule(dsn,uid,iid,long,max_turns=5)
    long_lease=summaries.claim(dsn)
    reflective=uuid4()
    cognition.turns(dsn,uid,iid,reflective,4)
    call(dsn,schedule_cognition,cognition.platform(uid),reflective,iid,1)
    seen=[]
    def factory(user,provider,profile,**kwargs):
        seen.append(profile.model)
        if profile.model=="fake-summary-v1":
            return summaries.FixedSummary()
        if profile.model=="long-summary":
            return ReplyGateway(profile.model,text='{"summary":"Discussed the garden.","episodes":[]}')
        if profile.model=="fake-cognitive-model":
            return cognition.FixedCognition()
        pytest.fail("unexpected workload model")
    monkeypatch.setattr("persona_agent.runtime_model_routing._build_gateway",factory)
    one=call(dsn,run_summary,short_lease,RegistryRuntime())
    two=call(dsn,run_summary,long_lease,RegistryRuntime())
    cognitive_lease=cognition.claim(dsn)
    reflected=call(dsn,run_cognition,cognitive_lease,RegistryRuntime())
    assert seen==["fake-summary-v1","long-summary","fake-cognitive-model"]
    rows=dispatch_rows(dsn,uid,iid)
    assert [r["workload"] for r in rows]==["SHORT_SUMMARY","LONG_SUMMARY","COGNITIVE_REFLECTION"]
    assert rows[1]["context_chars"]>12000
    assert [r["owner_result_id"] for r in rows]==[one.summary_id,two.summary_id,cognitive_lease.operation_id]
    assert all(r["status"]=="SUCCEEDED" and r["claim_generation"] is not None for r in rows)
    assert reflected.reflection_count==2
    token=credential(dsn,uid,iid)
    report=call(dsn,trace_operation,token.token,iid,cognitive_lease.operation_id)
    assert report["model_dispatches"]["records"][0]["profile_id"]==profiles["fake-cognitive-model"].profile_id
    from persona_agent.admin_execution import read_operation
    for lease,workload,model in (
        (short_lease,"SHORT_SUMMARY","fake-summary-v1"),
        (long_lease,"LONG_SUMMARY","long-summary"),
        (cognitive_lease,"COGNITIVE_REFLECTION","fake-cognitive-model"),
    ):
        redacted=call(dsn,read_operation,token.token,iid,lease.operation_id)
        assert redacted.model_dispatches[0].attribution.model is None
        detail=call(dsn,read_operation,token.token,iid,lease.operation_id,configuration_user_id=uid)
        dispatch,=detail.model_dispatches
        assert dispatch.status=="SUCCEEDED"
        assert dispatch.claim_generation is not None
        assert dispatch.attribution.workload==workload
        assert dispatch.attribution.model==model
        assert dispatch.attribution.profile_id==profiles[model].profile_id
        assert dispatch.attribution.registry_revision=="1"


def test_live_registered_conversation(dsn):
    if os.environ.get("P35_F3A_LIVE_OLLAMA")!="1":
        pytest.skip("explicit registered Ollama smoke not enabled")
    uid,iid=seed(dsn)
    model=os.environ["P35_F3A_MODEL"]
    install_models(dsn,uid,iid,{"CONVERSATION":(model,)})
    # F4d: exercise configured admission against the real provider, not
    # only a synthetic transport. This is a request limit, not a measured
    # token or hardware capacity claim.
    from persona_agent.budget_contracts import BudgetRule,BudgetSpec,ReplaceBudgets
    from persona_agent.execution_budgets import replace_budgets,BUDGET_OPERATOR
    from persona_agent.lifecycle import TrustedPlatformActor
    call(dsn,replace_budgets,TrustedPlatformActor(user_id=uid,source_id=BUDGET_OPERATOR),
         ReplaceBudgets(instance_id=iid,request_id=uuid4(),expected_revision=0,
           spec=BudgetSpec(rules=(BudgetRule(scope="INSTANCE",target_id=iid,
               metric="REQUESTS",window_seconds=2678400,hard_limit=1,p0_reserved=1),))))
    turn=call(dsn,ingest_text,actor(uid),command(iid,text="Reply with one short greeting."))
    reply=call(dsn,respond_to_text,actor(uid),turn.turn_id,RegistryRuntime())
    assert reply.model_id==model and reply.text
    rows=dispatch_rows(dsn,uid,iid)
    assert len(rows)==1 and rows[0]["owner_result_id"]==reply.response_id
    assert rows[0]["status"]=="SUCCEEDED"
    # The real nonstreaming Ollama response should report generated tokens.
    assert rows[0]["usage_version"]==1 and rows[0]["invocation_duration_ms"]>=0
    assert rows[0]["output_tokens_reported"] is not None and rows[0]["output_tokens_reported"]>0
    allocation=rows[0]["context_allocation"]
    assert sum(allocation["categories"].values())==rows[0]["context_chars"]
    assert rows[0]["priority_class"]=="P0" and rows[0]["budget_policy_revision"]==1
    token=credential(dsn,uid,iid)
    from persona_agent.execution_budgets import inspect_budgets
    budgets=call(dsn,inspect_budgets,token.token,iid)
    assert budgets["rules"][0]["hard_remaining"]==0
    assert budgets["rules"][0]["instance_totals"]["output_tokens_reported"]==rows[0]["output_tokens_reported"]
    denied=call(dsn,ingest_text,actor(uid),command(iid,text="Explain oak trees."))
    with pytest.raises(ModelUnavailable,match="budget"):
        call(dsn,respond_to_text,actor(uid),denied.turn_id,RegistryRuntime())
    rows=dispatch_rows(dsn,uid,iid)
    assert [r["status"] for r in rows]==["SUCCEEDED","REJECTED"]
    assert rows[1]["reason"]=="BUDGET" and rows[1]["usage_version"] is None


@pytest.mark.parametrize("propose",[False,True])
def test_registered_goal_evaluation_preserves_goal_owner(dsn,monkeypatch,propose):
    import test_mvp03a4_goal_autonomy as goals
    uid,iid,root=goals.closed_goal(dsn,monkeypatch)
    goals.ready(dsn,uid,iid)
    install_models(dsn,uid,iid,{"GOAL_EVALUATION":("goal-opportunity-fake",)})
    job=call(dsn,goals.schedule_goal_evaluation,goals.stage_actor(uid),iid,1)
    goals.prioritize_goal_operation(dsn,job.operation_id)
    model=goals.OpportunityModel(goals.outcome() if propose else None)
    monkeypatch.setattr("persona_agent.runtime_model_routing._build_gateway",lambda *a,**k:model)
    assert call(dsn,goals.run_one_goal_evaluation,RegistryRuntime(),worker_id="registered-goal")==(
        "PROPOSED" if propose else "NO_PROPOSAL")
    assert model.calls==1
    row=dispatch_rows(dsn,uid,iid)[0]
    assert row["source_kind"]=="OPERATION" and row["source_id"]==job.operation_id
    assert row["workload"]=="GOAL_EVALUATION" and row["status"]=="SUCCEEDED"
    with psycopg.connect(dsn,autocommit=True) as conn:
        status,proposal_id=conn.execute(
            "SELECT status,proposal_id FROM goal_autonomy_jobs WHERE operation_id=%s",
            (job.operation_id,)).fetchone()
    assert status==("PROPOSED" if propose else "NO_PROPOSAL")
    assert row["owner_result_id"]==(proposal_id if propose else job.operation_id)


def test_registered_memory_extraction_remains_reviewed_candidate(dsn,monkeypatch):
    import test_mvp02c2_reviewed_model_memory as memory
    host,_,consumer=memory.fixture(dsn)
    identity=host.begin_session("registered-memory")
    host.send("I've gotten into gardening lately.",idempotency_key="registered-source")
    assert host.tick_explicit_memory_worker()["admitted"]==0
    uid,iid=identity.user_id,identity.instance_id
    install_models(dsn,uid,iid,{"MEMORY_EXTRACTION":("memory.mock",)})
    with psycopg.connect(dsn,autocommit=True) as conn:
        model=memory.MemoryProposer(conn)
        monkeypatch.setattr("persona_agent.runtime_model_routing._build_gateway",lambda *a,**k:model)
        result=memory.run_model_memory_tick(conn,RegistryRuntime(),consumer_id=consumer,
                                            worker_id="registered-memory")
    assert result.proposed==1 and result.retry_pending==0 and len(model.calls)==1
    pending=call(dsn,memory.list_model_memory_candidates,actor(uid),iid)
    assert len(pending)==1
    assert call(dsn,memory.search_memories,actor(uid),iid,"gardening")==()
    row=dispatch_rows(dsn,uid,iid)[0]
    assert row["workload"]=="MEMORY_EXTRACTION" and row["source_kind"]=="DELIVERY"
    assert row["status"]=="SUCCEEDED" and row["owner_result_id"]==pending[0].candidate_id


@pytest.mark.parametrize("method,flags",[
    ("generate_interpreted",{}),
    ("generate_with_goal_suggestion",{"suggest_goal":True}),
    ("generate_with_cognitive_goal_suggestion",{"suggest_cognitive_goal":True}),
])
@pytest.mark.parametrize("fits",[True,False])
def test_optional_enrichment_admits_exact_wire_context_or_plain(dsn,monkeypatch,method,flags,fits):
    from persona_agent.model_gateway import interpreted_messages
    from test_phase1_model_gateway import FakeHTTPResponse
    uid,iid=seed(dsn)
    entered=call(dsn,ingest_text,actor(uid),command(iid,text="I've been thinking about gardening."))
    context=call(dsn,prepare_text_context,actor(uid),entered.turn_id)
    full=interpreted_messages(context.messages,**flags)
    base_chars=sum(len(m.content) for m in context.messages)
    full_chars=sum(len(m.content) for m in full)
    limit=full_chars if fits else full_chars-1
    assert 512<=limit and base_chars<limit
    install_models(dsn,uid,iid,{"CONVERSATION":("local-enriched",)},
                   structured=("local-enriched",),context_limit=limit)
    requests=[]
    def opener(req,timeout):
        payload=json.loads(req.data)
        requests.append(payload)
        reply='{"reply":"Garden reply.","intent":null}' if payload.get("format")=="json" else "Garden reply."
        return FakeHTTPResponse(json.dumps({"message":{"content":reply}}).encode())
    monkeypatch.setattr("persona_agent.registered_model_gateway.restricted_open",opener)
    with psycopg.connect(dsn,autocommit=True) as conn:
        bound=bind_conversation(conn,RegistryRuntime(),actor(uid),context)
        assert getattr(bound,method)(context.messages).text=="Garden reply."
    assert len(requests)==1
    request=requests[0]
    assert request.get("format")==("json" if fits else None)
    expected=full if fits else context.messages
    assert request["messages"]==[{"role":m.role,"content":m.content} for m in expected]
    row,=dispatch_rows(dsn,uid,iid)
    assert row["context_chars"]==sum(len(m["content"]) for m in request["messages"])
    assert row["context_chars"]==(full_chars if fits else base_chars)
    assert row["capability"]==("STRUCTURED" if fits else "TEXT")
    assert row["status"]=="SUCCEEDED"
    assert row["decisions"][0]["optional_enrichment"]==("SELECTED" if fits else "CONTEXT_LIMIT")


@pytest.mark.parametrize("structured_backup",[False,True])
def test_optional_enrichment_uses_capacity_eligible_fallback(dsn,monkeypatch,structured_backup):
    from persona_agent.intent_interpretation import should_interpret_with_model
    from test_phase1_model_gateway import FakeHTTPResponse
    uid,iid=seed(dsn)
    structured=("primary","backup") if structured_backup else ("primary",)
    install_models(dsn,uid,iid,{"CONVERSATION":("primary","backup")},structured=structured)
    first=call(dsn,ingest_text,actor(uid),command(iid,text="Explain an oak tree."))
    text="I've been thinking about gardening."
    assert should_interpret_with_model(text)
    second=call(dsn,ingest_text,actor(uid),command(iid,text=text))
    entered,release=Event(),Event()
    requests=[]
    def opener(req,timeout):
        payload=json.loads(req.data)
        requests.append(payload)
        if payload["model"]=="primary":
            entered.set()
            assert release.wait(10)
        reply='{"reply":"Garden reply.","intent":null}' if payload.get("format")=="json" else "Garden reply."
        return FakeHTTPResponse(json.dumps({"message":{"content":reply}}).encode())
    monkeypatch.setattr("persona_agent.registered_model_gateway.restricted_open",opener)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future=pool.submit(call,dsn,respond_to_text,actor(uid),first.turn_id,RegistryRuntime())
        try:
            assert entered.wait(5)
            reply=call(dsn,respond_to_text,actor(uid),second.turn_id,RegistryRuntime())
            assert reply.model_id=="backup" and reply.text=="Garden reply."
            row=next(r for r in dispatch_rows(dsn,uid,iid) if r["source_id"]==second.turn_id)
            assert row["decisions"][0]["reason"]=="CAPACITY"
            assert row["decisions"][1]["optional_enrichment"]==(
                "SELECTED" if structured_backup else "CAPABILITY_MISSING")
            assert row["capability"]==("STRUCTURED" if structured_backup else "TEXT")
            assert row["owner_result_id"]==reply.response_id
            assert row["context_chars"]==sum(len(m["content"]) for m in requests[1]["messages"])
        finally:
            release.set()
        assert future.result(timeout=10).model_id=="primary"
    assert [r["model"] for r in requests]==["primary","backup"]
    assert requests[1].get("format")==("json" if structured_backup else None)


def test_proactive_enrichment_downgrade_restores_ordinary_context(dsn,monkeypatch):
    from persona_agent.cognitive_goal_discovery import prepare_proactive_context
    from persona_agent.response_orchestrator import respond_to_user_text
    from test_phase1_model_gateway import FakeHTTPResponse
    from test_phase2_cognition import proactive_discussion,PROACTIVE_REPORT
    from test_mvp06a_goal_conversation import candidates,goals
    uid,iid,conv,_,_=proactive_discussion(dsn)
    turn=call(dsn,ingest_text,actor(uid),command(iid,conversation=conv,text=PROACTIVE_REPORT))
    ordinary=call(dsn,prepare_text_context,actor(uid),turn.turn_id)
    enriched=call(dsn,prepare_proactive_context,actor(uid),ordinary,max_context_chars=12000)
    assert enriched.cognitive_goal_source is not None
    ordinary_chars=sum(len(m.content) for m in ordinary.messages)
    install_models(dsn,uid,iid,{"CONVERSATION":("small",)},structured=("small",),
                   context_limit=max(512,ordinary_chars))
    requests=[]
    def opener(req,timeout):
        requests.append(json.loads(req.data))
        return FakeHTTPResponse(b'{"message":{"content":"That sounds difficult."}}')
    monkeypatch.setattr("persona_agent.registered_model_gateway.restricted_open",opener)
    reply=call(dsn,respond_to_user_text,actor(uid),turn.turn_id,RegistryRuntime())
    assert reply.text=="That sounds difficult."
    request,=requests
    assert "format" not in request
    assert request["messages"]==[{"role":m.role,"content":m.content} for m in ordinary.messages]
    assert "Optional cognitive Goal discovery evidence" not in repr(request)
    assert candidates(dsn,uid,iid)==() and goals(dsn,uid,iid)==()
    row,=dispatch_rows(dsn,uid,iid)
    assert row["context_chars"]==ordinary_chars and row["owner_result_id"]==reply.response_id
    with psycopg.connect(dsn,autocommit=True) as conn:
        ids,reusable=conn.execute(
            "SELECT source_turn_ids,reusable FROM conversation_response_raw_lineage WHERE response_id=%s",
            (reply.response_id,)).fetchone()
    assert set(ids)==set(ordinary.raw_context_fence.source_turn_ids)
    assert reusable==ordinary.raw_context_fence.reusable


def test_public_model_timeout_preserves_admitted_turn_and_no_fallback(dsn,monkeypatch):
    uid,iid=seed(dsn)
    install_models(dsn,uid,iid,{"CONVERSATION":("primary","backup")})
    seen=[]
    def factory(user,provider,profile,**kwargs):
        seen.append(profile.model)
        def fail():
            raise ModelUnavailable("model gateway request failed (timeout)")
        return ReplyGateway(profile.model,callback=fail)
    monkeypatch.setattr("persona_agent.runtime_model_routing._build_gateway",factory)
    from test_p35_f1_inspection import operator as app_operator
    token=call(dsn,issue_application_session,app_operator(uid),iid,1)
    app=AuthenticatedTextApplication(dsn,RegistryRuntime())
    result=submit(app,token,"Explain a bird nest.","known-timeout-detail")
    assert result=={"type":"error","code":"MODEL_UNAVAILABLE","detail":"TIMEOUT"}
    assert seen==["primary"]
    row=dispatch_rows(dsn,uid,iid)[0]
    assert row["status"]=="FAILED" and row["owner_result_id"] is None
