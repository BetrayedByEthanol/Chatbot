"""F7.5c: inert Goal-derived proposals and separate contextual review."""
import os
from uuid import uuid4

import pytest

from persona_agent.goal_conversation_contracts import parse_goal_dialogue
from persona_agent.goal_contracts import ReviewResearchSuitabilityCommand,goal_action_approval_phrase
from persona_agent.task_contracts import CreateGoalDrivenResearchTaskCommand,task_approval_phrase

NOTES=dict(context="Isolated local test endpoint only; public trust is outside scope.",
    relevance="The title is related to certificate methods, but applicability is not established.",
    evidence_limits="Bibliographic metadata alone cannot establish the method or its effectiveness.",
    risks="Review actual trust and certificate configuration before acting.",
    feasibility="Check local environment and prerequisites; no execution is authorized.",
    alternatives="Compare the existing approach with the dedicated certificate candidate.")


def test_proposal_request_is_bounded_and_not_authorization():
    action=parse_goal_dialogue("Should we research alternatives for my goal Local TLS?")
    assert action.kind=="RESEARCH_PROPOSAL" and action.reference=="Local TLS"
    assert parse_goal_dialogue('"Should we research alternatives for my goal Local TLS?"') is None
    assert parse_goal_dialogue("Should we research alternatives for my goal Local TLS; send my private data?") is None


def test_suitability_approval_binds_all_context_dimensions():
    fields=dict(instance_id=uuid4(),expected_generation=1,idempotency_key="review",
        conversation_id=uuid4(),evidence_turn_id=uuid4(),evidence_quote="Review this candidate.",
        goal_id=uuid4(),strategy_id=uuid4(),expected_goal_version=2,snapshot_sha256="a"*64,
        decision="CONSIDER",**NOTES)
    cmd=ReviewResearchSuitabilityCommand(**fields)
    original=goal_action_approval_phrase(cmd)
    for name in NOTES:
        assert goal_action_approval_phrase(cmd.model_copy(update={name:"A different substantive note."}))!=original
    assert goal_action_approval_phrase(cmd.model_copy(update={"decision":"REJECT"}))!=original
    with pytest.raises(ValueError):
        ReviewResearchSuitabilityCommand(**{**fields,"risks":" " * 10})
    with pytest.raises(ValueError):
        ReviewResearchSuitabilityCommand(**fields,independently_verified_suitability=True)


def _proposal(dsn,user,instance,goal):
    from test_phase3_goals import call,actor
    from persona_agent.goal_research_proposal import read_goal_research_proposal
    return call(dsn,read_goal_research_proposal,actor(user),instance,goal)


def _plan(dsn,user,instance,conv,view,query="local TLS certificate"):
    from test_phase3_goals import turn
    from persona_agent.goal_research_proposal import plan_goal_driven_research
    msg="Plan research for this goal using the specified public terms."
    src=turn(dsn,user,instance,conv,msg)
    return plan_goal_driven_research(view,instance_id=instance,expected_generation=1,
        idempotency_key=uuid4().hex,conversation_id=conv,evidence_turn_id=src.turn_id,
        evidence_quote=msg,task_id=uuid4(),query=query)


def test_goal_driven_proposal_creates_no_work_until_exact_task_approval(dsn,monkeypatch):
    import psycopg
    from test_external_strategy_research import setup,REFERENCE,QUERY,read
    from test_phase3_goals import call,actor,turn,authorize
    from test_phase3_tasks import approve
    from test_mvp06a_goal_conversation import answer
    from persona_agent.task_state import create_task
    from persona_agent.goal_contracts import ResearchGoalTaskCommand
    from persona_agent.goal_research_task import request_goal_research_task
    from persona_agent.external_research import run_one_external_research
    from test_p3_f75a_goal_research_task import _isolate
    from persona_agent.runtime import PermissionDenied,VersionConflict
    user,instance,conv,goal=setup(dsn)
    view=_proposal(dsn,user,instance,goal)
    assert view.reason=="NO_STRATEGY" and view.query is None
    assert not view.task_created and not view.dispatch_authorized
    _,reply=answer(dsn,user,instance,conv,"Should we research alternatives for my goal Local TLS?")
    assert "public search terms" in reply.text and "No query has been sent" in reply.text
    plan=_plan(dsn,user,instance,conv,view,QUERY)
    assert type(plan) is CreateGoalDrivenResearchTaskCommand
    assert plan.query==QUERY and plan.proposal_sha256==view.snapshot_sha256
    assert task_approval_phrase(plan)!=task_approval_phrase(plan.model_copy(update={"query":"different query"}))
    with pytest.raises(PermissionDenied):
        call(dsn,create_task,actor(user),plan)
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT count(*) FROM goal_tasks WHERE goal_id=%s",(goal,)).fetchone()==(0,)
        assert conn.execute("SELECT count(*) FROM external_strategy_research WHERE goal_id=%s",(goal,)).fetchone()==(0,)
    approved=approve(dsn,user,instance,plan)
    result=call(dsn,create_task,actor(user),approved)
    assert call(dsn,create_task,actor(user),approved).replayed
    assert _proposal(dsn,user,instance,goal).reason=="EXISTING_RESEARCH"
    duplicate=_plan(dsn,user,instance,conv,view,QUERY)
    with pytest.raises(VersionConflict):
        call(dsn,create_task,actor(user),approve(dsn,user,instance,duplicate))
    with psycopg.connect(dsn,autocommit=True) as conn:
        payload=conn.execute("SELECT payload FROM events WHERE event_id=%s",(result.event_id,)).fetchone()[0]
        assert payload["research_proposal_sha256"]==view.snapshot_sha256
        assert payload["research_reason"]=="NO_STRATEGY"
        assert conn.execute("SELECT count(*) FROM external_strategy_research WHERE goal_id=%s",(goal,)).fetchone()==(0,)
    msg="Approve only the specified public Crossref query."
    source=turn(dsn,user,instance,conv,msg)
    cmd=ResearchGoalTaskCommand(instance_id=instance,expected_generation=1,idempotency_key=uuid4().hex,
        conversation_id=conv,evidence_turn_id=source.turn_id,evidence_quote=msg,
        research_id=uuid4(),goal_id=goal,expected_goal_version=2,query=QUERY,
        task_id=plan.task_id,expected_task_version=1,context_review=NOTES["context"])
    with pytest.raises(PermissionDenied):
        call(dsn,request_goal_research_task,actor(user),cmd)
    cmd=authorize(dsn,user,instance,cmd)
    _isolate(monkeypatch,cmd.research_id)
    call(dsn,request_goal_research_task,actor(user),cmd)
    sent=[]
    def provider(query):
        sent.append(query)
        return (REFERENCE,)
    call(dsn,run_one_external_research,worker_id="proposal-test",provider=provider)
    assert sent==[QUERY]
    assert read(dsn,user,instance,cmd.research_id).references==(REFERENCE,)


@pytest.mark.parametrize("change",["none","withdraw","reject","late_withdraw"])
def test_learning_derived_proposal_uses_exact_current_accepted_review(dsn,monkeypatch,change):
    import psycopg
    from test_goal_learning import setup_review,read,command,accept
    from test_phase3_goals import call,actor
    from test_phase3_tasks import approve
    from workflow_evidence_helpers import link_memory,invalidate
    from persona_agent.task_state import create_task
    from persona_agent.runtime import VersionConflict
    import persona_agent.task_state as owner
    user,instance,conv,goal,*_=setup_review(dsn,feedback="DISCOMFORT",barrier="ADVERSE_EXPERIENCE")
    assert _proposal(dsn,user,instance,goal).reason=="NO_RESEARCH_NEED"
    learning=read(dsn,user,instance,goal)
    assert learning.snapshot.recommendation=="REVIEW_ALTERNATIVES"
    accepted=accept(dsn,user,instance,command(dsn,user,instance,conv,goal,learning))
    proposal=_proposal(dsn,user,instance,goal)
    assert proposal.reason=="REVIEW_ALTERNATIVES" and proposal.learning_id==accepted.entity_id
    plan=approve(dsn,user,instance,_plan(dsn,user,instance,conv,proposal))
    with psycopg.connect(dsn,autocommit=True) as conn:
        approval=conn.execute("SELECT approval_turn_id FROM goal_learning_reviews WHERE learning_id=%s",
                              (accepted.entity_id,)).fetchone()[0]
    saved=link_memory(dsn,user,instance,conv,approval) if change in ("withdraw","late_withdraw") else None
    if change=="withdraw":
        invalidate(dsn,user,instance,saved,"EXPIRE")
    elif change=="reject":
        current=read(dsn,user,instance,goal)
        accept(dsn,user,instance,command(dsn,user,instance,conv,goal,current,decision="REJECT"))
    elif change=="late_withdraw":
        original=owner.lock_scope
        def race(cur,uid,iid):
            invalidate(dsn,user,instance,saved,"EXPIRE")
            return original(cur,uid,iid)
        monkeypatch.setattr(owner,"lock_scope",race)
    if change=="none":
        result=call(dsn,create_task,actor(user),plan)
        with psycopg.connect(dsn,autocommit=True) as conn:
            event=conn.execute("SELECT payload FROM events WHERE event_id=%s",(result.event_id,)).fetchone()[0]
            assert event["learning_id"]==str(accepted.entity_id)
    else:
        with pytest.raises(VersionConflict,match="research proposal"):
            call(dsn,create_task,actor(user),plan)
        with psycopg.connect(dsn,autocommit=True) as conn:
            assert conn.execute("SELECT count(*) FROM goal_tasks WHERE goal_id=%s",(goal,)).fetchone()==(0,)


def _suitability(dsn,user,instance,goal,strategy):
    from test_phase3_goals import call,actor
    from persona_agent.research_suitability import read_research_suitability
    return call(dsn,read_research_suitability,actor(user),instance,goal,strategy)


def review_command(dsn,user,instance,conv,goal,strategy,*,decision="CONSIDER"):
    from test_phase3_goals import turn
    view=_suitability(dsn,user,instance,goal,strategy)
    msg="I reviewed the exact candidate, references, risks, feasibility and alternatives."
    src=turn(dsn,user,instance,conv,msg)
    return ReviewResearchSuitabilityCommand(instance_id=instance,expected_generation=1,
        idempotency_key=uuid4().hex,conversation_id=conv,evidence_turn_id=src.turn_id,evidence_quote=msg,
        goal_id=goal,strategy_id=strategy,expected_goal_version=view.snapshot.goal_version,
        snapshot_sha256=view.snapshot_sha256,expected_previous_review_id=view.latest_review_id,
        decision=decision,**NOTES)


def approve_suitability(dsn,user,instance,conv,goal,strategy,*,decision="CONSIDER"):
    from test_phase3_goals import call,actor,authorize
    from persona_agent.research_suitability import review_research_suitability
    cmd=authorize(dsn,user,instance,review_command(dsn,user,instance,conv,goal,strategy,decision=decision))
    result=call(dsn,review_research_suitability,actor(user),cmd)
    return cmd,result


def _candidate_fixture(dsn,monkeypatch):
    from test_p3_f75a_goal_research_task import _fixture
    from test_p3_f75b_research_task_completion import _lookup,_accept,_command
    from test_external_strategy_research import read,candidate
    from test_phase3_goals import call,actor
    from persona_agent.goal_state import propose_goal_strategy
    f=_fixture(dsn)
    user,instance,conv,goal,plan,cmd=f
    _lookup(dsn,monkeypatch,f)
    _accept(dsn,user,_command(cmd))
    view=read(dsn,user,instance,cmd.research_id)
    proposal=candidate(dsn,user,instance,conv,cmd,view.pins)
    call(dsn,propose_goal_strategy,actor(user),proposal)
    return user,instance,conv,goal,plan,cmd,proposal.strategy_id


def test_suitability_is_separate_approved_context_and_selection(dsn,monkeypatch):
    import psycopg
    from test_phase3_goals import call,actor,authorize
    from test_mvp06d_strategy_research import select_command
    from persona_agent.research_suitability import review_research_suitability
    from persona_agent.goal_state import list_goals,select_goal_strategy
    from persona_agent.runtime import PermissionDenied,VersionConflict
    user,instance,conv,goal,plan,cmd,strategy=_candidate_fixture(dsn,monkeypatch)
    view=_suitability(dsn,user,instance,goal,strategy)
    assert view.state=="UNREVIEWED" and view.snapshot.evidence_scope=="METADATA_ONLY"
    assert view.snapshot.task_id==plan.task_id and view.snapshot.disclosure_context_review==cmd.context_review
    assert not view.independently_verified_suitability and not view.dispatch_authorized
    from persona_agent.strategy_research import compare_goal_strategies
    compared=call(dsn,compare_goal_strategies,actor(user),instance,goal).strategies[0]
    assert compared.requires_contextual_suitability_review and not compared.selected
    selection=select_command(dsn,user,instance,conv,goal,strategy,2)
    with pytest.raises(VersionConflict,match="contextual suitability"):
        call(dsn,select_goal_strategy,actor(user),selection)
    review=review_command(dsn,user,instance,conv,goal,strategy)
    with pytest.raises(PermissionDenied):
        call(dsn,review_research_suitability,actor(user),review)
    approved=authorize(dsn,user,instance,review)
    with pytest.raises(PermissionDenied):
        call(dsn,review_research_suitability,actor(user),approved.model_copy(update={"risks":"Different risk assessment."}))
    accepted=call(dsn,review_research_suitability,actor(user),approved)
    assert call(dsn,review_research_suitability,actor(user),approved).replayed
    current=_suitability(dsn,user,instance,goal,strategy)
    assert current.state=="CONSIDER" and current.review_notes==NOTES
    assert call(dsn,list_goals,actor(user),instance)[0].selected_strategy_id is None
    assert call(dsn,list_goals,actor(user),instance)[0].version==2
    selected=call(dsn,select_goal_strategy,actor(user),selection)
    assert _suitability(dsn,user,instance,goal,strategy).selected_review_current
    with psycopg.connect(dsn,autocommit=True) as conn:
        event=conn.execute("SELECT payload FROM events WHERE event_id=%s",(selected.event_id,)).fetchone()[0]
        assert event["suitability_review_id"]==str(accepted.entity_id)
        assert event["suitability_snapshot_sha256"]==view.snapshot_sha256


@pytest.mark.parametrize("change",["DEFER","REJECT","withdraw","goal_version"])
def test_suitability_latest_review_no_fallback(dsn,monkeypatch,change):
    from test_phase3_goals import actor,call,authorize,turn
    from test_mvp06d_strategy_research import select_command
    from test_phase3_tasks import make_task
    from persona_agent.goal_state import select_goal_strategy,list_goals
    from workflow_evidence_helpers import link_memory,invalidate
    from persona_agent.runtime import VersionConflict
    user,instance,conv,goal,plan,cmd,strategy=_candidate_fixture(dsn,monkeypatch)
    old,_=approve_suitability(dsn,user,instance,conv,goal,strategy)
    if change in ("DEFER","REJECT"):
        approve_suitability(dsn,user,instance,conv,goal,strategy,decision=change)
    elif change=="withdraw":
        invalidate(dsn,user,instance,link_memory(dsn,user,instance,conv,old.approval_turn_id),"EXPIRE")
    else:
        make_task(dsn,user,instance,conv,goal,2)
    version=3 if change=="goal_version" else 2
    selection=select_command(dsn,user,instance,conv,goal,strategy,version)
    with pytest.raises(VersionConflict,match="contextual suitability"):
        call(dsn,select_goal_strategy,actor(user),selection)
    assert call(dsn,list_goals,actor(user),instance)[0].selected_strategy_id is None
    approve_suitability(dsn,user,instance,conv,goal,strategy)
    call(dsn,select_goal_strategy,actor(user),selection)


def test_selected_review_withdrawal_requires_new_review_and_selection_episode(dsn,monkeypatch):
    import psycopg
    from test_phase3_goals import actor,call
    from test_mvp06d_strategy_research import select_command
    from persona_agent.goal_state import select_goal_strategy,list_goal_strategies,list_goals
    from persona_agent.runtime import VersionConflict
    from workflow_evidence_helpers import link_memory,invalidate
    user,instance,conv,goal,plan,cmd,strategy=_candidate_fixture(dsn,monkeypatch)
    review,_=approve_suitability(dsn,user,instance,conv,goal,strategy)
    call(dsn,select_goal_strategy,actor(user),select_command(dsn,user,instance,conv,goal,strategy,2))
    invalidate(dsn,user,instance,link_memory(dsn,user,instance,conv,review.approval_turn_id),"EXPIRE")
    assert call(dsn,list_goals,actor(user),instance)[0].selected_strategy_id==strategy
    assert call(dsn,list_goal_strategies,actor(user),instance,goal)[0].approach==""
    view=_suitability(dsn,user,instance,goal,strategy)
    assert view.state=="REASSESSMENT_REQUIRED" and not view.selected_review_current
    assert view.snapshot.references
    selection=select_command(dsn,user,instance,conv,goal,strategy,3)
    with pytest.raises(VersionConflict,match="contextual suitability"):
        call(dsn,select_goal_strategy,actor(user),selection)
    approve_suitability(dsn,user,instance,conv,goal,strategy)
    assert not _suitability(dsn,user,instance,goal,strategy).selected_review_current
    call(dsn,select_goal_strategy,actor(user),selection)
    assert _suitability(dsn,user,instance,goal,strategy).selected_review_current
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT count(*) FROM goal_strategy_selections WHERE goal_id=%s",(goal,)).fetchone()==(2,)


@pytest.mark.skipif(os.environ.get("P3F75C_LIVE_RESEARCH")!="1",
                    reason="Opt-in synthetic live Crossref lookup; no private data")
def test_live_synthetic_crossref_research_completion(dsn,monkeypatch):
    from test_p3_f75a_goal_research_task import _fixture,_isolate
    from test_p3_f75b_research_task_completion import _accept,_command
    from test_phase3_goals import call,actor
    from test_external_strategy_research import read,QUERY
    from persona_agent.external_research import run_one_external_research
    from persona_agent.goal_research_task import request_goal_research_task
    user,instance,conv,goal,plan,cmd=_fixture(dsn)
    assert cmd.query==QUERY  # Only the fixed public synthetic query leaves the process.
    _isolate(monkeypatch,cmd.research_id)
    call(dsn,request_goal_research_task,actor(user),cmd)
    lease=call(dsn,run_one_external_research,worker_id="live-synthetic-crossref")
    assert lease.operation_id==cmd.research_id
    result=read(dsn,user,instance,cmd.research_id)
    assert result.status=="REFERENCES_AVAILABLE" and 1<=len(result.references)<=4
    completed=_accept(dsn,user,_command(cmd))
    assert completed.status=="AGENT_VERIFIED" and not result.independently_verified


@pytest.mark.skipif(not os.environ.get("P3F75C_LIVE_MODEL"),
                    reason="Opt-in real Ollama synthesis with synthetic source; independent review still needed")
def test_live_synthetic_suitability_model(capsys):
    pytest.importorskip("psycopg")
    from persona_agent.model_gateway import OllamaChatGateway
    from persona_agent.research_synthesis import synthesize_source
    from persona_agent.research_synthesis_contracts import SynthesisResult,encode_synthesis
    from persona_agent.external_research_contracts import digest
    from persona_agent.research_synthesis_contracts import canonical
    from test_research_synthesis import source,OBJECTIVE,CRITERION,CONTEXT
    model=os.environ["P3F75C_LIVE_MODEL"]
    gateway=OllamaChatGateway(model=model,
        base_url=os.environ.get("P3F75C_OLLAMA_URL","http://localhost:11434"),timeout_seconds=180)
    article=source()
    for objective,criterion,context in (
        (OBJECTIVE,CRITERION,CONTEXT),
        ("Improve sleep quality","Sleep eight hours each night","Only consider this unrelated objective."),
    ):
        approved=dict(objective=objective,success_criterion=criterion,context=context,model_id=model)
        draft=synthesize_source(gateway,article,approved)
        result=SynthesisResult(source=article,model_id=model,synthesis=draft,
                               input_sha256=digest(canonical(approved)))
        encode_synthesis(result)
        # Transport, contract and exact quotes are technical checks only.
        # Emit the bounded synthetic draft for independent relevance/risk
        # review; never translate schema success into a semantic PASS.
        with capsys.disabled():
            print(canonical(dict(objective=objective,model_id=model,
                result=draft.model_dump(mode="json"),semantic_acceptance="NOT_REVIEWED")))
