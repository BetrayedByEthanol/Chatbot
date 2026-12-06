"""F7.6: one approved Goal history across the existing domain owners.

Real PostgreSQL and actual P0 worker. Synthetic public reference metadata
and bounded direct dialogue; no actual certificate generation, provider
network, or target-model behavioral quality claim. Each call opens a
fresh connection. Only provisioning helpers write fixture state directly.
"""
from uuid import uuid4

import pytest

psycopg=pytest.importorskip("psycopg")

from persona_agent.external_research_contracts import RESEARCH_RESOURCE
from persona_agent.goal_contracts import ResearchGoalTaskCommand,GoalOutcomeWindow
from persona_agent.goal_state import list_goals,list_goal_evidence,propose_goal_strategy,select_goal_strategy
from persona_agent.goal_outcome import review_goal_outcome
from persona_agent.operation_scheduler import configure_resource_pool
from persona_agent.procedure_state import (
    create_personalized_approach,publish_shared_procedure,read_personalized_approach,read_shared_procedure,
)
from persona_agent.procedure_run_state import start_procedure_run,read_procedure_run
from persona_agent.procedure_learning_state import (
    evaluate_procedure_run,propose_procedure_adaptation,decide_procedure_adaptation,read_procedure_evaluations,
)
from persona_agent.task_state import create_task
from persona_agent.runtime import PermissionDenied,VersionConflict

from test_phase3_procedures import actor,seed,turn,definition,publication,variant_command
from test_phase3_goals import call,authorize,outcome_review
from test_phase3_tasks import approve,edge
from test_phase3_runs import start_command
from test_phase3_learning import evaluation_command,proposal_command,decide_command
from test_phase3_integrated_acceptance import approved_task,assert_exact_event_outbox
from test_mvp06a_goal_conversation import answer as goal_answer,APPROVE
from test_mvp06b_guided_procedures import answer as guidance,CasualModel
from test_mvp06d_strategy_research import select_command
from test_external_strategy_research import QUERY,REFERENCE,read as read_research,candidate
from test_p3_f75c_goal_research_suitability import _proposal,_plan,approve_suitability,NOTES
from test_p3_f75b_research_task_completion import _lookup,_command,_accept,_views
from test_strategy_effectiveness import _review,_accept as accept_effectiveness
from test_goal_learning import read as read_learning,command as learning_command,accept as accept_learning
from workflow_evidence_helpers import link_memory,invalidate


def test_conversational_goal_research_procedure_learning_and_revocation(dsn,monkeypatch):
    user,persona,instance=seed(dsn,grant=True)
    conv,second,third=uuid4(),uuid4(),uuid4()
    who=actor(user)
    call(dsn,configure_resource_pool,RESEARCH_RESOURCE,capacity_units=8)

    # Natural bounded Goal proposal, delivered confirmation, no implicit work.
    _,draft=goal_answer(dsn,user,instance,conv,
        "Set a goal to configure a local TLS test endpoint; success means a local client negotiates TLS.")
    assert APPROVE in draft.text
    assert call(dsn,list_goals,who,instance)==()
    goal_answer(dsn,user,instance,conv,APPROVE)
    root,=call(dsn,list_goals,who,instance)
    goal=root.goal_id
    assert root.version==1 and root.status=="ACTIVE"
    request=f"Should we research alternatives for my goal {goal}?"
    _,reply=goal_answer(dsn,user,instance,conv,request)
    assert "public search terms" in reply.text
    assert not _views(dsn,user,instance,goal)

    # Goal-derived planning, separate Task and disclosure approvals, actual
    # worker lookup, separate Task-owner result acceptance.
    proposal=_proposal(dsn,user,instance,goal)
    assert proposal.reason=="NO_STRATEGY" and proposal.query is None
    plan=_plan(dsn,user,instance,conv,proposal,QUERY)
    with pytest.raises(PermissionDenied):
        call(dsn,create_task,who,plan)
    plan=approve(dsn,user,instance,plan)
    planned=call(dsn,create_task,who,plan)
    msg="Approve only the specified public Crossref query."
    source=turn(dsn,user,instance,conv,msg)
    research=ResearchGoalTaskCommand(instance_id=instance,expected_generation=1,idempotency_key=uuid4().hex,
        conversation_id=conv,evidence_turn_id=source.turn_id,evidence_quote=msg,
        research_id=uuid4(),goal_id=goal,expected_goal_version=2,query=QUERY,
        task_id=plan.task_id,expected_task_version=1,context_review=NOTES["context"])
    from persona_agent.goal_research_task import request_goal_research_task
    with pytest.raises(PermissionDenied):
        call(dsn,request_goal_research_task,who,research)
    research=authorize(dsn,user,instance,research)
    _lookup(dsn,monkeypatch,(user,instance,conv,goal,plan,research))
    assert _views(dsn,user,instance,goal)[plan.task_id].status=="PLANNED"
    completion_cmd=_command(research)
    completed=_accept(dsn,user,completion_cmd)
    assert _accept(dsn,user,completion_cmd).replayed
    assert _views(dsn,user,instance,goal)[plan.task_id].effective_completion
    result=read_research(dsn,user,instance,research.research_id)
    assert result.references==(REFERENCE,) and not result.independently_verified

    # An approved candidate remains inert until review and selection.
    strategy=candidate(dsn,user,instance,conv,research,result.pins)
    proposed=call(dsn,propose_goal_strategy,who,strategy)
    assert call(dsn,list_goals,who,instance)[0].selected_strategy_id is None
    selection=select_command(dsn,user,instance,conv,goal,strategy.strategy_id,2)
    with pytest.raises(VersionConflict,match="contextual suitability"):
        call(dsn,select_goal_strategy,who,selection)
    review,suitability=approve_suitability(dsn,user,instance,conv,goal,strategy.strategy_id)
    selected=call(dsn,select_goal_strategy,who,selection)
    assert selected.goal_version==3
    with psycopg.connect(dsn,autocommit=True) as db:
        selection_id,start_at=db.execute(
            "SELECT selection_id,recorded_at FROM goal_strategy_selections WHERE event_id=%s",
            (selected.event_id,)).fetchone()

    # Real downstream Task dependency on the verified research identity.
    task,created_task=approved_task(dsn,user,instance,conv,goal,3,
        title="Configure local certificate",
        description="Configure and check a certificate for the isolated endpoint",
        criterion="Local client completes the test handshake")
    linked=edge(dsn,user,instance,conv,task,plan.task_id,4)
    assert _views(dsn,user,instance,goal)[task].actionable
    template=uuid4()
    published=call(dsn,publish_shared_procedure,who,
        publication(dsn,user,persona,instance,conv,template,0,definition("PARAMETERIZED")))
    private=variant_command(dsn,user,instance,conv,template,1,
        params={"hostname":"unresolvable.test","days":30},goal=goal,strategy=strategy.strategy_id)
    variant=call(dsn,create_personalized_approach,who,private)
    run=start_command(dsn,user,instance,conv,template,variant=private.variant_id,revision=1,task=task)
    started=call(dsn,start_procedure_run,who,run)
    name=f"Continue procedure: {run.run_id}."
    _,guide=guidance(dsn,user,instance,conv,name)
    assert "unresolvable.test" in guide.text and "30 days" in guide.text
    instructed=call(dsn,read_procedure_run,who,instance,run.run_id)
    assert instructed.steps[0].status=="INSTRUCTED"
    guidance(dsn,user,instance,conv,"I tried it.")
    guidance(dsn,user,instance,conv,"This step failed: The hostname does not resolve in this environment.")
    failed=call(dsn,read_procedure_run,who,instance,run.run_id)
    assert failed.steps[0].status=="FAILED"
    guidance(dsn,user,instance,conv,"Let's discuss gardening.",model=CasualModel())
    guidance(dsn,user,instance,second,"I did it.",model=CasualModel())
    assert call(dsn,read_procedure_run,who,instance,run.run_id)==failed
    # Recovery is from persisted run/parameters, not from stale completion.
    guidance(dsn,user,instance,second,name)
    _,repeat=guidance(dsn,user,instance,second,"Repeat this step.")
    assert failed.steps[0].step.instruction in repeat.text
    assert failed.steps[0].step.success_test in repeat.text
    assert call(dsn,read_procedure_run,who,instance,run.run_id)==failed

    # Reported failure, explicit Goal evidence and an independently accepted
    # learning review. None implies a verified physical outcome.
    assessment_cmd=evaluation_command(dsn,user,instance,second,run.run_id,failed.version,
        outcome="USER_REPORTED_FAILURE",cause="ENVIRONMENT",
        step_events=(failed.steps[0].last_step_event_id,),criteria=((1,"USER_REPORTED_UNMET"),))
    assessed=call(dsn,evaluate_procedure_run,who,assessment_cmd)
    evaluation,=call(dsn,read_procedure_evaluations,who,instance,run.run_id)
    assert evaluation.evidence_current and not evaluation.independently_verified
    goal_answer(dsn,user,instance,second,
        f"For my goal {goal}, I hit an obstacle: The hostname did not resolve.")
    report,=call(dsn,list_goal_evidence,who,instance,goal)
    assert report.kind=="OBSTACLE" and report.epistemic_status=="USER_REPORTED"
    with psycopg.connect(dsn,autocommit=True) as db:
        end_at=db.execute("SELECT clock_timestamp()").fetchone()[0]
    window=GoalOutcomeWindow(start_at=start_at,end_at=end_at)
    version=call(dsn,list_goals,who,instance)[0].version
    outcome=outcome_review(dsn,user,instance,second,goal,version,window,
        disposition="NOT_MET",basis="USER_REPORTS",report_ids=(report.evidence_id,))
    reviewed=call(dsn,review_goal_outcome,who,authorize(dsn,user,instance,outcome))
    effect=accept_effectiveness(dsn,user,instance,_review(dsn,user,instance,second,goal,
        strategy.strategy_id,selection_id,window,reviewed.entity_id,
        feedback="MIXED",barrier="CONTEXT_CONSTRAINT"))
    learning=read_learning(dsn,user,instance,goal)
    assert learning.snapshot.recommendation=="DIAGNOSE_BARRIERS" and learning.snapshot.reviewable
    accepted=accept_learning(dsn,user,instance,learning_command(dsn,user,instance,second,goal,learning))
    _,advice=goal_answer(dsn,user,instance,third,f"What should I change for my goal {goal}?")
    assert "Identify the barrier" in advice.text
    assert "No strategy or procedure has been changed" in advice.text
    assert _views(dsn,user,instance,goal)[task].status=="PLANNED"
    assert call(dsn,list_goals,who,instance)[0].status=="ACTIVE"

    # Separate private parameter revision after reported diagnosis. Old
    # run and shared template stay pinned, new run uses new settings.
    adaptation=proposal_command(dsn,user,instance,second,assessment_cmd.evaluation_id,
        private.variant_id,1,params={"hostname":"localhost","days":30})
    adapted_proposal=call(dsn,propose_procedure_adaptation,who,adaptation)
    decision=decide_command(dsn,user,instance,second,adaptation.proposal_id,1,"APPLY")
    with pytest.raises(PermissionDenied):
        call(dsn,decide_procedure_adaptation,who,decision.model_copy(update={"approval_turn_id":None}))
    applied=call(dsn,decide_procedure_adaptation,who,decision)
    assert applied.revision==2 and call(dsn,decide_procedure_adaptation,who,decision).replayed
    assert call(dsn,read_personalized_approach,who,instance,private.variant_id).parameters["hostname"]=="localhost"
    assert call(dsn,read_shared_procedure,who,instance,template).version==1
    old=call(dsn,read_procedure_run,who,instance,run.run_id)
    assert old.variant_revision==1 and old.steps==failed.steps
    next_run=start_command(dsn,user,instance,third,template,variant=private.variant_id,revision=2)
    resumed=call(dsn,start_procedure_run,who,next_run)
    next_view=call(dsn,read_procedure_run,who,instance,next_run.run_id)
    assert next_view.variant_revision==2 and "localhost" in next_view.steps[0].step.instruction
    assert next_view.steps[0].status=="NOT_STARTED"

    # Withdrawal of contextual suitability invalidates reuse, not unrelated
    # research retrieval or the historical approved objective/selection.
    saved=link_memory(dsn,user,instance,conv,review.approval_turn_id)
    invalidate(dsn,user,instance,saved,"EXPIRE")
    with psycopg.connect(dsn,autocommit=True) as db:
        assert db.execute("SELECT strategy_research_usable(%s,%s,%s)",
            (user,instance,strategy.strategy_id)).fetchone()==(False,)
        assert db.execute("SELECT workflow_variant_current(%s,%s,%s,%s)",
            (user,instance,private.variant_id,2)).fetchone()==(False,)
    _,denied=guidance(dsn,user,instance,third,f"Continue procedure: {next_run.run_id}.")
    assert "requires reassessment" in denied.text
    assert call(dsn,read_procedure_run,who,instance,next_run.run_id).steps[0].status=="NOT_STARTED"
    assert read_learning(dsn,user,instance,goal).review_state=="REASSESSMENT_REQUIRED"
    assert _views(dsn,user,instance,goal)[plan.task_id].effective_completion
    assert read_research(dsn,user,instance,research.research_id).references==(REFERENCE,)
    current,=call(dsn,list_goals,who,instance)
    assert current.status=="ACTIVE" and current.selected_strategy_id==strategy.strategy_id
    assert (current.desired_outcome,current.success_criterion)==(root.desired_outcome,root.success_criterion)
    assert_exact_event_outbox(dsn,user,instance,[planned.event_id,completed.event_id,proposed.event_id,
        suitability.event_id,selected.event_id,created_task.event_id,linked.event_id,
        published.event_id,variant.event_id,started.event_id,assessed.event_id,reviewed.event_id,
        effect.event_id,accepted.event_id,adapted_proposal.event_id,applied.event_id,resumed.event_id])
