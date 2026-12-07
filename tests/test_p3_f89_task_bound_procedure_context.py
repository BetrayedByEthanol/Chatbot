"""F8.9: actual owner commands for Task-bound shared/private Procedure work."""
import pytest
psycopg=pytest.importorskip("psycopg")

import test_phase3_goals as goals
from test_phase3_procedures import variant_command,revise_command
from test_phase3_runs import published,start_command,record,run_status
from test_phase3_tasks import make_goal,make_task
from test_goal_dependency_readiness import version
from test_goal_planning import plan,plan_command,accept_plan
from test_p3_f84_contextual_goal_advice import ContextGateway,NeverInfer,request
from test_p3_f87_procedure_semantic_advice import meal_definition,linked
from test_mvp06d_strategy_research import select_command
from workflow_evidence_helpers import link_memory,invalidate

from persona_agent.goal_plan_advice import assess_goal_plan
from persona_agent.goal_planning import review_goal_plan
from persona_agent.goal_state import select_goal_strategy
from persona_agent.procedure_state import create_personalized_approach,revise_personalized_approach
from persona_agent.procedure_run_state import start_procedure_run,read_procedure_run
from persona_agent.task_state import list_tasks
from persona_agent.runtime import VersionConflict,PermissionDenied


call=goals.call
actor=goals.actor


def fixture(dsn,binding="TASK_SHARED"):
    if binding=="GOAL_PRIVATE":
        user,instance,conv,goal,template,variant,_=linked(dsn)
    else:
        user,_,instance,conv,template=published(dsn,defined=meal_definition())
        goal=make_goal(dsn,user,instance,conv)
        variant=None
        if binding=="TASK_PRIVATE":
            command=variant_command(dsn,user,instance,conv,template,1,params={"meal":"lunch"})
            call(dsn,create_personalized_approach,actor(user),command)
            variant=command.variant_id
    task,_,_=make_task(dsn,user,instance,conv,goal,version(dsn,user,instance,goal))
    return user,instance,conv,goal,template,variant,task


def start(dsn,user,instance,conv,template,variant,task):
    cmd=start_command(dsn,user,instance,conv,template,task=task,variant=variant,
                      revision=1 if variant else None,
                      parameters={} if variant else {"meal":"lunch"})
    call(dsn,start_procedure_run,actor(user),cmd)
    return cmd


@pytest.mark.parametrize("binding",["TASK_SHARED","TASK_PRIVATE","GOAL_PRIVATE"])
def test_task_bound_run_pins_invalidate_coverage_and_project_exact_steps(dsn,monkeypatch,binding):
    import persona_agent.goal_planning as planning
    user,instance,conv,goal,template,variant,task=fixture(dsn,binding)
    other=make_goal(dsn,user,instance,conv)
    other_task,_,_=make_task(dsn,user,instance,conv,other,version(dsn,user,instance,other))
    unrelated=plan(dsn,user,instance,other)
    before=plan(dsn,user,instance,goal)
    assert before.snapshot.has_procedure_work is None
    original=accept_plan(dsn,user,instance,plan_command(dsn,user,instance,conv,before,"SUFFICIENT_FOR_NOW"))
    current=plan(dsn,user,instance,goal)
    stale_request=request(instance,current)
    stale_approval=goals.authorize(dsn,user,instance,
        plan_command(dsn,user,instance,conv,current,"SUFFICIENT_FOR_NOW"))
    run=start(dsn,user,instance,conv,template,variant,task)
    # Both bindings on the same Goal must consume one run budget, not two.
    monkeypatch.setattr(planning,"_MAX_PLAN_RUNS",1)
    after=plan(dsn,user,instance,goal)
    assert after.snapshot.goal_version==before.snapshot.goal_version
    assert after.snapshot.task_readiness==before.snapshot.task_readiness
    assert after.latest_review_id==original.entity_id
    assert after.review_state=="REASSESSMENT_REQUIRED"
    assert after.snapshot.has_procedure_work and after.snapshot.procedure_work_sha256
    assert after.snapshot_sha256!=before.snapshot_sha256
    with pytest.raises(VersionConflict,match="requires reassessment"):
        call(dsn,review_goal_plan,actor(user),stale_approval)
    with pytest.raises(VersionConflict,match="semantic planning"):
        call(dsn,assess_goal_plan,actor(user),stale_request,NeverInfer())
    with psycopg.connect(dsn,autocommit=True) as conn:
        gateway=ContextGateway(conn)
        result=assess_goal_plan(conn,actor(user),request(instance,after),gateway)
        assert gateway.calls==1 and result.recommendation=="SUFFICIENT_FOR_NOW"
        assert not result.dispatch_authorized and not result.parent_outcome_assessed
        items=gateway.data["items"]
        assert [i["kind"] for i in items]==["TASK","PROCEDURE_STEP","PROCEDURE_STEP"]
        assert items[0]["entity_id"]==str(task)
        first,second=items[1:]
        assert first["description"]=="Prepare lunch with vegetables"
        assert first["criterion"]=="One balanced lunch is prepared"
        assert first["actionable"] and not second["actionable"]
        assert not first["independently_verified"] and not first["effective_completion"]
        for item in (first,second):
            meta=item["method"]
            assert meta["binding"]==binding and meta["task_id"]==str(task)
            assert meta["run_id"]==str(run.run_id)
            assert meta["template_id"]==str(template) and meta["template_version"]==1
            assert meta["variant_id"]==(str(variant) if variant else None)
            assert meta["variant_revision"]==(1 if variant else None)
            if binding!="GOAL_PRIVATE":
                assert meta["selection_id"] is None and meta["strategy_id"] is None
                assert meta["intended_contribution"] is None and meta["strategy_approach"] is None
    approved=accept_plan(dsn,user,instance,plan_command(dsn,user,instance,conv,after,"SUFFICIENT_FOR_NOW"))
    review=plan(dsn,user,instance,goal)
    assert review.review_state=="CURRENT"
    record(dsn,user,instance,conv,run.run_id,1,"prepare",1,"BLOCKED","The stove stopped working.")
    blocked=plan(dsn,user,instance,goal)
    assert blocked.latest_review_id==approved.entity_id and blocked.review_state=="REASSESSMENT_REQUIRED"
    assert blocked.snapshot.task_readiness==review.snapshot.task_readiness
    assert blocked.snapshot.procedure_work_sha256!=review.snapshot.procedure_work_sha256
    with psycopg.connect(dsn,autocommit=True) as conn:
        gateway=ContextGateway(conn,feasible=True)
        result=assess_goal_plan(conn,actor(user),request(instance,blocked),gateway)
        assert result.recommendation=="NEEDS_CLARIFICATION"
        step=gateway.data["items"][1]
        assert step["status"]=="BLOCKED" and "STEP_REQUIRES_REVIEW" in step["blockers"]
        assert step["method"]["reported_detail"]=="The stove stopped working."
        assert step["method"]["run_version"]==2 and step["method"]["step_version"]==2
        assert conn.execute("SELECT count(*) FROM operations WHERE user_id=%s",(user,)).fetchone()==(0,)
    assert plan(dsn,user,instance,other).snapshot_sha256==unrelated.snapshot_sha256
    assert call(dsn,list_tasks,actor(user),instance,other)[0].task_id==other_task
    assert call(dsn,list_tasks,actor(user),instance,other)[0].actionable
    assert call(dsn,list_tasks,actor(user),instance,goal)[0].actionable
    # Cancellation removes only that run from planning; the Task stays.
    run_status(dsn,user,instance,conv,run.run_id,2,"CANCEL")
    cancelled=plan(dsn,user,instance,goal)
    assert cancelled.snapshot.has_procedure_work is None
    assert cancelled.snapshot.procedure_work_sha256 is None
    assert cancelled.snapshot.task_readiness==before.snapshot.task_readiness
    assert call(dsn,read_procedure_run,actor(user),instance,run.run_id).status=="CANCELLED"


@pytest.mark.parametrize("withdraw",["run","step"])
def test_task_bound_source_withdrawal_changes_coverage_and_rejects_inflight_advice(dsn,withdraw):
    user,instance,conv,goal,template,variant,task=fixture(dsn)
    run=start(dsn,user,instance,conv,template,variant,task)
    record(dsn,user,instance,conv,run.run_id,1,"prepare",1,"ATTEMPTED")
    if withdraw=="step":
        with psycopg.connect(dsn,autocommit=True) as conn:
            turn=conn.execute("SELECT source_turn_id FROM procedure_run_step_events WHERE run_id=%s",
                              (run.run_id,)).fetchone()[0]
    else:
        turn=run.approval_turn_id
    memory=link_memory(dsn,user,instance,conv,turn)
    view=plan(dsn,user,instance,goal)
    accepted=accept_plan(dsn,user,instance,plan_command(dsn,user,instance,conv,view,"SUFFICIENT_FOR_NOW"))
    current=plan(dsn,user,instance,goal)
    with psycopg.connect(dsn,autocommit=True) as conn:
        gateway=ContextGateway(conn,callback=lambda:invalidate(dsn,user,instance,memory,"EXPIRE"))
        with pytest.raises(VersionConflict,match="semantic planning"):
            assess_goal_plan(conn,actor(user),request(instance,current),gateway)
        assert gateway.calls==1
    after=plan(dsn,user,instance,goal)
    assert after.latest_review_id==accepted.entity_id
    assert after.review_state=="REASSESSMENT_REQUIRED"
    assert after.snapshot.task_readiness==current.snapshot.task_readiness
    assert after.snapshot.procedure_work_sha256!=current.snapshot.procedure_work_sha256
    result=call(dsn,assess_goal_plan,actor(user),request(instance,after),NeverInfer())
    assert result.reason_code=="PROCEDURE_CONTEXT_REQUIRED" and result.finding is None


def test_new_task_bound_run_during_task_only_inference_discards_advice(dsn):
    user,instance,conv,goal,template,variant,task=fixture(dsn)
    before=plan(dsn,user,instance,goal)
    with psycopg.connect(dsn,autocommit=True) as conn:
        gateway=ContextGateway(conn,callback=lambda:start(dsn,user,instance,conv,template,variant,task))
        with pytest.raises(VersionConflict,match="semantic planning"):
            assess_goal_plan(conn,actor(user),request(instance,before),gateway)
        assert gateway.calls==1
        assert [i["kind"] for i in gateway.data["items"]]==["TASK"]
        assert conn.execute("SELECT count(*) FROM goal_plan_reviews WHERE goal_id=%s",(goal,)).fetchone()==(0,)
    after=plan(dsn,user,instance,goal)
    assert after.snapshot.goal_version==before.snapshot.goal_version
    assert after.snapshot.task_readiness==before.snapshot.task_readiness
    assert after.snapshot.has_procedure_work


def test_standalone_revision_change_does_not_substitute_new_method_for_existing_run(dsn):
    user,instance,conv,goal,template,variant,task=fixture(dsn,"TASK_PRIVATE")
    run=start(dsn,user,instance,conv,template,variant,task)
    before=plan(dsn,user,instance,goal)
    accept_plan(dsn,user,instance,plan_command(dsn,user,instance,conv,before,"SUFFICIENT_FOR_NOW"))
    call(dsn,revise_personalized_approach,actor(user),
         revise_command(dsn,user,instance,conv,variant,1,1,params={"meal":"dinner"}))
    after=plan(dsn,user,instance,goal)
    assert after.review_state=="REASSESSMENT_REQUIRED"
    assert after.snapshot.procedure_work_sha256!=before.snapshot.procedure_work_sha256
    assert call(dsn,read_procedure_run,actor(user),instance,run.run_id).variant_revision==1
    result=call(dsn,assess_goal_plan,actor(user),request(instance,after),NeverInfer())
    assert result.reason_code=="PROCEDURE_CONTEXT_REQUIRED"


def test_task_bound_shared_method_does_not_invent_selected_strategy_link(dsn):
    user,instance,conv,goal,template,variant,task=fixture(dsn)
    start(dsn,user,instance,conv,template,variant,task)
    source=goals.turn(dsn,user,instance,conv,"Try planning meals on Sundays")
    strategy,_=goals.strategy(dsn,user,instance,conv,source,goal,"Meal preparation")
    call(dsn,select_goal_strategy,actor(user),select_command(
        dsn,user,instance,conv,goal,strategy,version(dsn,user,instance,goal)))
    after=plan(dsn,user,instance,goal)
    assert after.snapshot.has_procedure_work
    result=call(dsn,assess_goal_plan,actor(user),request(instance,after),NeverInfer())
    assert result.reason_code=="PROCEDURE_CONTEXT_REQUIRED" and result.finding is None


def test_distinct_goal_bindings_are_pinned_in_both_but_not_projected_as_contribution(dsn):
    user,instance,conv,goal,template,variant,_=linked(dsn)
    other=make_goal(dsn,user,instance,conv)
    task,_,_=make_task(dsn,user,instance,conv,other,version(dsn,user,instance,other))
    run=start(dsn,user,instance,conv,template,variant,task)
    for gid in (goal,other):
        view=plan(dsn,user,instance,gid)
        assert view.snapshot.has_procedure_work and view.snapshot.procedure_work_sha256
        result=call(dsn,assess_goal_plan,actor(user),request(instance,view),NeverInfer())
        assert result.reason_code=="PROCEDURE_CONTEXT_REQUIRED" and result.finding is None
    # Existing Foreground run remains pinned; advisory scope never mutates it.
    assert call(dsn,read_procedure_run,actor(user),instance,run.run_id).status=="ACTIVE"


def test_task_bound_inventory_budget_is_not_truncated(dsn,monkeypatch):
    import persona_agent.goal_planning as planning
    user,instance,conv,goal,template,variant,task=fixture(dsn)
    start(dsn,user,instance,conv,template,variant,task)
    second,_,_=make_task(dsn,user,instance,conv,goal,version(dsn,user,instance,goal))
    start(dsn,user,instance,conv,template,None,second)
    monkeypatch.setattr(planning,"_MAX_PLAN_RUNS",1)
    with pytest.raises(VersionConflict,match="Procedure review budget exceeded"):
        plan(dsn,user,instance,goal)
