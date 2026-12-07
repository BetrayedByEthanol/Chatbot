"""F8.7 real PostgreSQL: rendered method advice and material context pins."""
import json
from uuid import uuid4

import pytest
psycopg=pytest.importorskip("psycopg")
from psycopg.rows import dict_row

import test_phase3_goals as goals
import test_phase3_procedures as procedures
from test_phase3_runs import published,start_command,record
from test_phase3_tasks import make_goal
from test_goal_dependency_readiness import version
from test_mvp06d_strategy_research import select_command
from test_goal_planning import plan,plan_command,accept_plan
from test_p3_f84_contextual_goal_advice import ContextGateway,NeverInfer,request
from workflow_evidence_helpers import link_memory,invalidate

from persona_agent.goal_plan_advice import assess_goal_plan
from persona_agent.goal_planning import review_goal_plan
from persona_agent.goal_state import select_goal_strategy
from persona_agent.procedure_contracts import (ProcedureDefinition,ProcedureStep,ParameterSpec,
    ReviewProcedureContributionCommand)
from persona_agent.procedure_state import create_personalized_approach,revise_personalized_approach
from persona_agent.procedure_run_state import start_procedure_run,read_procedure_run
from persona_agent.procedure_contribution import (read_procedure_contribution,
    review_procedure_contribution,procedure_revision_issue)
from persona_agent.procedure_method_advice import AssessProcedureMethodCommand,assess_procedure_method
from persona_agent.runtime import VersionConflict,PermissionDenied


call=goals.call
actor=goals.actor


def meal_definition():
    return ProcedureDefinition(title="Prepare a balanced meal",purpose="Prepare balanced meals",
        applicability="User preparing a meal with available ingredients",
        limitations="No shopping or external tool use",
        policy="PARAMETERIZED",preconditions=("Ingredients and cooking equipment available",),
        parameters=(ParameterSpec(name="meal",kind="TEXT",max_chars=40),),
        steps=(ProcedureStep(step_id="prepare",instruction="Prepare {meal} with vegetables",
                             executor="USER",success_test="One balanced {meal} is prepared"),
               ProcedureStep(step_id="check",instruction="Check the prepared meal",
                             executor="USER",success_test="The meal includes a vegetable portion")),
        success_tests=("A balanced meal is ready",))


def linked(dsn,*,defined=None,params=None):
    user,_,instance,conv,template=published(dsn,defined=defined or meal_definition())
    goal=make_goal(dsn,user,instance,conv)
    source=goals.turn(dsn,user,instance,conv,"Try planning meals on Sundays")
    strategy,_=goals.strategy(dsn,user,instance,conv,source,goal,"Meal preparation")
    call(dsn,select_goal_strategy,actor(user),select_command(
        dsn,user,instance,conv,goal,strategy,version(dsn,user,instance,goal)))
    variant=procedures.variant_command(dsn,user,instance,conv,template,1,
        goal=goal,strategy=strategy,params={"meal":"lunch"} if params is None else params)
    call(dsn,create_personalized_approach,actor(user),variant)
    return user,instance,conv,goal,template,variant.variant_id,strategy


def assess_command(dsn,user,instance,variant):
    view=call(dsn,read_procedure_contribution,actor(user),instance,variant)
    return AssessProcedureMethodCommand(instance_id=instance,expected_generation=1,
        variant_id=variant,expected_revision=view.revision,goal_id=view.goal_id,
        expected_goal_version=view.goal_version,selection_id=view.selection_id,
        expected_previous_review_id=view.latest_review_id)


def revise(dsn,user,instance,conv,variant,expected=1,meal="dinner"):
    return call(dsn,revise_personalized_approach,actor(user),
        procedures.revise_command(dsn,user,instance,conv,variant,expected,1,params={"meal":meal}))


def begin(dsn,user,instance,conv,template,variant,revision=1):
    cmd=start_command(dsn,user,instance,conv,template,variant=variant,revision=revision)
    call(dsn,start_procedure_run,actor(user),cmd)
    return cmd


def approve_contribution(dsn,user,instance,conv,variant,*,meal="dinner"):
    view=call(dsn,read_procedure_contribution,actor(user),instance,variant)
    text="I reviewed the current method and latest context against the meal goal."
    src=goals.turn(dsn,user,instance,conv,text)
    cmd=ReviewProcedureContributionCommand(instance_id=instance,expected_generation=1,
        idempotency_key=uuid4().hex,conversation_id=conv,evidence_turn_id=src.turn_id,evidence_quote=text,
        variant_id=variant,expected_revision=view.revision,goal_id=view.goal_id,
        expected_goal_version=view.goal_version,selection_id=view.selection_id,
        expected_previous_review_id=view.latest_review_id,goal_quote="Balanced meals",
        method_quote=f"Prepare {meal} with vegetables",
        reason="The current method and its declared requirements contribute to the approved meal goal.")
    return procedures.approve(dsn,user,instance,cmd)


def issue(dsn,user,instance,goal,run):
    with psycopg.connect(dsn,autocommit=True) as conn:
        with conn.transaction(),conn.cursor(row_factory=dict_row) as cur:
            return procedure_revision_issue(cur,user,instance,run,goal)


def report(dsn,user,instance,conv,goal,text,kind):
    cmd,_=goals.outcome_report(dsn,user,instance,conv,goal,version(dsn,user,instance,goal),text,kind)
    return cmd


@pytest.mark.parametrize("verdict,feasible,expected",[
    ("SUPPORTS",True,"SUITABLE_FOR_REVIEW"),("DIVERGES",True,"NEEDS_CLARIFICATION"),
    ("SUPPORTS",False,"NEEDS_CLARIFICATION")])
def test_pre_run_method_advice_uses_rendered_revision_not_template_placeholders(dsn,verdict,feasible,expected):
    user,instance,conv,goal,template,variant,_=linked(dsn)
    revise(dsn,user,instance,conv,variant)
    cmd=assess_command(dsn,user,instance,variant)
    with psycopg.connect(dsn,autocommit=True) as conn:
        gateway=ContextGateway(conn,verdict=verdict,feasible=feasible)
        result=assess_procedure_method(conn,actor(user),cmd,gateway)
        assert gateway.calls==1 and result.recommendation==expected
        assert result.context_sha256 and result.revision==2
        assert result.approval_required and not result.dispatch_authorized and not result.parent_outcome_assessed
        assert gateway.data["assessment_scope"]=="METHOD"
        first,second=gateway.data["items"]
        assert first["description"]=="Prepare dinner with vegetables"
        assert first["criterion"]=="One balanced dinner is prepared"
        assert first["method"]["variant_revision"]==2
        assert first["method"]["run_id"] is None
        assert first["method"]["preconditions"]==["Ingredients and cooking equipment available"]
        assert first["method"]["contribution_state"]=="UNREVIEWED"
        assert second["method"]["position"]==2
        assert not first["actionable"] and not first["effective_completion"]
        assert conn.execute("SELECT count(*) FROM procedure_contribution_reviews WHERE variant_id=%s",(variant,)).fetchone()==(0,)
        assert conn.execute("SELECT count(*) FROM procedure_runs WHERE variant_id=%s",(variant,)).fetchone()==(0,)
        assert conn.execute("SELECT count(*) FROM operations WHERE user_id=%s",(user,)).fetchone()==(0,)


def test_current_goal_plan_advice_and_coverage_pin_change_after_step_obstacle(dsn):
    user,instance,conv,goal,template,variant,_=linked(dsn)
    run=begin(dsn,user,instance,conv,template,variant)
    view=plan(dsn,user,instance,goal)
    assert view.snapshot.has_procedure_work and view.snapshot.procedure_work_sha256
    assert view.snapshot.task_readiness is None
    before=version(dsn,user,instance,goal)
    with psycopg.connect(dsn,autocommit=True) as conn:
        gateway=ContextGateway(conn)
        result=assess_goal_plan(conn,actor(user),request(instance,view),gateway)
        assert result.recommendation=="SUFFICIENT_FOR_NOW"
        items=gateway.data["items"]
        assert all(i["kind"]=="PROCEDURE_STEP" for i in items)
        assert items[0]["method"]["run_id"]==str(run.run_id)
        assert items[0]["actionable"] and not items[1]["actionable"]
        assert not any(i["independently_verified"] for i in items)
    accepted=accept_plan(dsn,user,instance,plan_command(dsn,user,instance,conv,view,"SUFFICIENT_FOR_NOW"))
    current=plan(dsn,user,instance,goal)
    assert current.review_state=="CURRENT"
    stale_cmd=goals.authorize(dsn,user,instance,plan_command(dsn,user,instance,conv,current,"SUFFICIENT_FOR_NOW"))
    record(dsn,user,instance,conv,run.run_id,1,"prepare",1,"BLOCKED","The stove stopped working.")
    after=plan(dsn,user,instance,goal)
    assert version(dsn,user,instance,goal)==before
    assert after.latest_review_id==accepted.entity_id
    assert after.review_state=="REASSESSMENT_REQUIRED"
    assert after.snapshot.procedure_work_sha256!=view.snapshot.procedure_work_sha256
    with pytest.raises(VersionConflict,match="requires reassessment"):
        call(dsn,review_goal_plan,actor(user),stale_cmd)
    with psycopg.connect(dsn,autocommit=True) as conn:
        gateway=ContextGateway(conn,feasible=True)
        result=assess_goal_plan(conn,actor(user),request(instance,after),gateway)
        assert result.recommendation=="NEEDS_CLARIFICATION"
        step=gateway.data["items"][0]
        assert step["status"]=="BLOCKED" and "STEP_REQUIRES_REVIEW" in step["blockers"]
        assert step["method"]["reported_detail"]=="The stove stopped working."
        assert step["method"]["run_version"]==2 and step["method"]["step_version"]==2
        assert not step["effective_completion"]
    assert call(dsn,read_procedure_run,actor(user),instance,run.run_id).version==2


@pytest.mark.parametrize("change",["step","source"])
def test_run_context_changed_during_inference_discards_advice(dsn,change):
    user,instance,conv,goal,template,variant,_=linked(dsn)
    run=begin(dsn,user,instance,conv,template,variant)
    view=plan(dsn,user,instance,goal)
    if change=="source":
        saved=link_memory(dsn,user,instance,conv,run.approval_turn_id)
    def mutate():
        if change=="step":
            record(dsn,user,instance,conv,run.run_id,1,"prepare",1,"ATTEMPTED")
        else:
            invalidate(dsn,user,instance,saved,"EXPIRE")
    with psycopg.connect(dsn,autocommit=True) as conn:
        gateway=ContextGateway(conn,callback=mutate)
        with pytest.raises(VersionConflict,match="semantic planning"):
            assess_goal_plan(conn,actor(user),request(instance,view),gateway)
        assert gateway.calls==1
        assert conn.execute("SELECT count(*) FROM goal_plan_reviews WHERE goal_id=%s",(goal,)).fetchone()==(0,)
    if change=="source":
        result=call(dsn,assess_goal_plan,actor(user),request(instance,plan(dsn,user,instance,goal)),NeverInfer())
        assert result.reason_code=="PROCEDURE_CONTEXT_REQUIRED"


@pytest.mark.parametrize("change",["revision","report"])
def test_pre_run_advice_rechecks_revision_and_report_sources(dsn,change):
    user,instance,conv,goal,template,variant,_=linked(dsn)
    if change=="report":
        evidence=report(dsn,user,instance,conv,goal,"I have ingredients for lunch.","PROGRESS")
        saved=link_memory(dsn,user,instance,conv,evidence.evidence_turn_id)
    cmd=assess_command(dsn,user,instance,variant)
    def mutate():
        if change=="revision":
            revise(dsn,user,instance,conv,variant)
        else:
            invalidate(dsn,user,instance,saved,"EXPIRE")
    with psycopg.connect(dsn,autocommit=True) as conn:
        gateway=ContextGateway(conn,callback=mutate)
        with pytest.raises(VersionConflict,match="procedure method"):
            assess_procedure_method(conn,actor(user),cmd,gateway)
        assert gateway.calls==1


def test_new_report_pin_gates_revised_method_but_not_ordinary_progress_or_initial_method(dsn):
    user,instance,conv,goal,template,variant,strategy=linked(dsn)
    revise(dsn,user,instance,conv,variant)
    first=report(dsn,user,instance,conv,goal,"I have vegetables and rice.","PROGRESS")
    run=begin(dsn,user,instance,conv,template,variant,revision=2)
    other=procedures.variant_command(dsn,user,instance,conv,template,1,
        goal=goal,strategy=strategy,params={"meal":"breakfast"})
    call(dsn,create_personalized_approach,actor(user),other)
    other_run=begin(dsn,user,instance,conv,template,other.variant_id)
    first_cmd=approve_contribution(dsn,user,instance,conv,variant)
    result=call(dsn,review_procedure_contribution,actor(user),first_cmd)
    assert call(dsn,review_procedure_contribution,actor(user),first_cmd).replayed
    assert call(dsn,read_procedure_contribution,actor(user),instance,variant).reviewed_report_id==first.evidence_id
    assert issue(dsn,user,instance,goal,run.run_id) is None
    saved=link_memory(dsn,user,instance,conv,first.evidence_turn_id)
    report(dsn,user,instance,conv,goal,"I washed the vegetables.","PROGRESS")
    assert issue(dsn,user,instance,goal,run.run_id) is None
    invalidate(dsn,user,instance,saved,"EXPIRE")
    assert issue(dsn,user,instance,goal,run.run_id)=="PROCEDURE_CONTRIBUTION_REVIEW"
    second=approve_contribution(dsn,user,instance,conv,variant)
    renewed=call(dsn,review_procedure_contribution,actor(user),second)
    assert second.expected_previous_review_id==result.entity_id
    assert issue(dsn,user,instance,goal,run.run_id) is None
    obstacle=report(dsn,user,instance,conv,goal,"The stove is unavailable.","OBSTACLE")
    assert issue(dsn,user,instance,goal,run.run_id)=="PROCEDURE_CONTRIBUTION_REVIEW"
    assert issue(dsn,user,instance,goal,other_run.run_id) is None
    # A new current review explicitly binds the material report and the same
    # immutable method revision; no automatic change to method or Goal.
    third=approve_contribution(dsn,user,instance,conv,variant)
    assert third.expected_previous_review_id==renewed.entity_id
    final=call(dsn,review_procedure_contribution,actor(user),third)
    view=call(dsn,read_procedure_contribution,actor(user),instance,variant)
    assert view.state=="CURRENT" and view.latest_review_id==final.entity_id
    assert view.reviewed_report_id==obstacle.evidence_id and not view.dispatch_authorized
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT payload->>'reviewed_report_id' FROM events WHERE event_id=%s",
                            (final.event_id,)).fetchone()==(str(obstacle.evidence_id),)
        assert conn.execute("SELECT count(*) FROM operations WHERE user_id=%s",(user,)).fetchone()==(0,)


def test_agent_method_without_separate_permission_cannot_receive_positive_advice(dsn):
    from test_phase3_agent_operations import agent_method
    user,instance,conv,goal,template,variant,_=linked(dsn,defined=agent_method(),params={})
    with psycopg.connect(dsn,autocommit=True) as conn:
        gateway=ContextGateway(conn)
        result=assess_procedure_method(conn,actor(user),assess_command(dsn,user,instance,variant),gateway)
        assert result.recommendation=="NEEDS_CLARIFICATION"
        step,=gateway.data["items"]
        assert step["executor"]=="AGENT" and step["method"]["capability"]
        assert "AGENT_PERMISSION_NOT_ESTABLISHED" in step["blockers"]
        assert not result.dispatch_authorized
        assert conn.execute("SELECT count(*) FROM operations WHERE user_id=%s",(user,)).fetchone()==(0,)


def test_method_context_budget_stops_without_partial_input(dsn,monkeypatch):
    import persona_agent.procedure_method_advice as advice
    user,instance,conv,goal,template,variant,_=linked(dsn)
    monkeypatch.setattr(advice,"MAX_ITEMS",1)
    result=call(dsn,assess_procedure_method,actor(user),assess_command(dsn,user,instance,variant),NeverInfer())
    assert result.reason_code=="CONTEXT_BUDGET" and result.finding is None

def test_withdrawn_strategy_source_not_sent_to_method_model(dsn):
    user,instance,conv,goal,template,variant,strategy=linked(dsn)
    with psycopg.connect(dsn,autocommit=True) as conn:
        source=conn.execute("SELECT source_turn_id FROM goal_strategies WHERE strategy_id=%s",
                            (strategy,)).fetchone()[0]
    saved=link_memory(dsn,user,instance,conv,source)
    cmd=assess_command(dsn,user,instance,variant)
    invalidate(dsn,user,instance,saved,"EXPIRE")
    result=call(dsn,assess_procedure_method,actor(user),cmd,NeverInfer())
    assert result.reason_code=="PROCEDURE_CONTEXT_REQUIRED" and result.finding is None
