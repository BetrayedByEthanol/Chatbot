"""F8.4 PostgreSQL integration; synthetic model, actual owner and Memory fences."""
import json
from uuid import uuid4

import pytest
psycopg=pytest.importorskip("psycopg")
from psycopg.pq import TransactionStatus

from persona_agent.conversation_contracts import ModelReply
from persona_agent.goal_plan_advice import AssessGoalPlanCommand,assess_goal_plan
from persona_agent.goal_planning import review_goal_plan
from persona_agent.goal_state import list_goals
from persona_agent.runtime import PermissionDenied,VersionConflict
from persona_agent.task_contracts import CreateTaskCommand
from persona_agent.task_state import create_task,list_tasks
from test_goal_dependency_readiness import setup,version
from test_goal_planning import (
    create_planning_goal,contribution_command,accept_contribution,plan,plan_command,accept_plan,
)
from test_phase3_goals import actor,call,authorize,alignment_projection,outcome_report
import test_phase3_goals as goals
from test_phase3_tasks import approve,edge
from workflow_evidence_helpers import link_memory,invalidate


def add_task(dsn,user,instance,conv,goal,description,criterion):
    text="Please add this agreed inspection task."
    src=goals.turn(dsn,user,instance,conv,text)
    command=CreateTaskCommand(instance_id=instance,expected_generation=1,idempotency_key=uuid4().hex,
        conversation_id=conv,evidence_turn_id=src.turn_id,evidence_quote=text,
        task_id=uuid4(),goal_id=goal,expected_goal_version=version(dsn,user,instance,goal),
        title="Inspect mounting screws",action_description=description,
        executor="USER",completion_criterion=criterion,evidence_requirement="Explicit user confirmation")
    command=approve(dsn,user,instance,command)
    call(dsn,create_task,actor(user),command)
    return command


def request(instance,view):
    return AssessGoalPlanCommand(instance_id=instance,goal_id=view.snapshot.goal_id,
        expected_generation=1,snapshot_sha256=view.snapshot_sha256,
        expected_previous_review_id=view.latest_review_id)


class ContextGateway:
    def __init__(self,connection,*,callback=None,verdict="SUPPORTS",feasible=True):
        self.connection=connection
        self.callback=callback
        self.verdict=verdict
        self.feasible=feasible
        self.calls=0
        self.data=None

    def generate(self,messages):
        assert self.connection.info.transaction_status==TransactionStatus.IDLE
        self.calls+=1
        self.data=json.loads(messages[1].content)
        data=self.data
        findings=[dict(kind=i["kind"],entity_id=i["entity_id"],verdict=self.verdict,
                       evidence_quote=i["description"][:300],parent_quote=i["parent_outcome"][:300],
                       measurable=True,**(dict(feasible=self.feasible,
                           feasibility_quote=i["method"]["preconditions"][0][:300],
                           feasibility_reason="The stated precondition needs review against current context.")
                           if i["kind"]=="PROCEDURE_STEP" else {})) for i in data["items"]]
        if self.callback:
            self.callback()
        return ModelReply(model_id="contextual-plan-fixture",text=json.dumps(dict(
            recommendation="SUFFICIENT_FOR_NOW",goal_quote=data["desired_outcome"],
            reason="The current inspection work is sufficient for now, not a completed repair.",
            findings=findings,changes_parent_objective=False,requires_new_permissions=False,
            creates_new_user_commitment=False)))


class NeverInfer:
    def generate(self,messages):
        raise AssertionError("an owner stop must not invoke a model")


def test_recursive_context_to_explicit_review_and_leaf_report_revocation(dsn):
    user,instance,conv,(parent,independent)=setup(dsn,2)
    child=create_planning_goal(dsn,user,instance,conv,"inspect damaged bracket",parent=parent)
    accept_contribution(dsn,user,instance,contribution_command(dsn,user,instance,conv,parent,child))
    grandchild=create_planning_goal(dsn,user,instance,conv,"inspect mounting screws",parent=child)
    accept_contribution(dsn,user,instance,contribution_command(dsn,user,instance,conv,child,grandchild))
    first=add_task(dsn,user,instance,conv,grandchild,"Inspect four mounting screws",
                   "All four screws inspected for looseness")
    second=add_task(dsn,user,instance,conv,grandchild,"Record which mounting screws are loose",
                    "List of loose screws recorded")
    edge(dsn,user,instance,conv,second.task_id,first.task_id,version(dsn,user,instance,grandchild))
    report,_=outcome_report(dsn,user,instance,conv,grandchild,version(dsn,user,instance,grandchild),
                            "I found a loose mounting screw.","OBSTACLE")
    saved=link_memory(dsn,user,instance,conv,report.evidence_turn_id)
    accept_plan(dsn,user,instance,plan_command(dsn,user,instance,conv,
                plan(dsn,user,instance,child),"SUFFICIENT_FOR_NOW"))
    root=plan(dsn,user,instance,parent)
    assert root.snapshot.reviewable
    with psycopg.connect(dsn,autocommit=True) as conn:
        gateway=ContextGateway(conn)
        result=assess_goal_plan(conn,actor(user),request(instance,root),gateway)
        assert gateway.calls==1
        assert result.recommendation=="SUFFICIENT_FOR_NOW" and result.reason_code=="MODEL_ADVICE"
        assert result.snapshot_sha256==root.snapshot_sha256 and result.context_sha256
        assert not result.dispatch_authorized and not result.parent_outcome_assessed and result.approval_required
        items={i["entity_id"]:i for i in gateway.data["items"]}
        assert set(items)=={str(x) for x in (child,grandchild,first.task_id,second.task_id)}
        assert items[str(first.task_id)]["description"]=="Inspect four mounting screws"
        assert items[str(second.task_id)]["blockers"]==["PREREQUISITE_NOT_CONFIRMED"]
        assert gateway.data["coverage_supported"]
        assert gateway.data["reports"]==[dict(goal_id=str(grandchild),evidence_id=str(report.evidence_id),
                 kind="OBSTACLE",user_reported_quote="I found a loose mounting screw.")]
        divergent=ContextGateway(conn,verdict="DIVERGES")
        caution=assess_goal_plan(conn,actor(user),request(instance,root),divergent)
        assert caution.recommendation=="NEEDS_CLARIFICATION"
        assert plan(dsn,user,instance,parent).latest_review_id is None
        assert conn.execute("SELECT count(*) FROM goal_plan_reviews WHERE goal_id=%s",(parent,)).fetchone()==(0,)
    approved=authorize(dsn,user,instance,plan_command(dsn,user,instance,conv,root,result.recommendation))
    committed=call(dsn,review_goal_plan,actor(user),approved)
    assert call(dsn,review_goal_plan,actor(user),approved).replayed
    assert plan(dsn,user,instance,parent).latest_review_id==committed.entity_id
    assert plan(dsn,user,instance,parent).review_state=="CURRENT"
    before={gid:version(dsn,user,instance,gid) for gid in (parent,child,grandchild)}
    invalidate(dsn,user,instance,saved,"EXPIRE")
    stale=plan(dsn,user,instance,parent)
    assert stale.review_state=="REASSESSMENT_REQUIRED" and not stale.snapshot.reviewable
    assert {gid:version(dsn,user,instance,gid) for gid in before}==before
    assert alignment_projection(dsn,user,instance,independent)[:2]==("ELIGIBLE","VALIDATED")
    assert all(t.status=="PLANNED" for t in call(dsn,list_tasks,actor(user),instance,grandchild))
    assert next(g for g in call(dsn,list_goals,actor(user),instance) if g.goal_id==parent).status=="ACTIVE"
    stop=call(dsn,assess_goal_plan,actor(user),request(instance,stale),NeverInfer())
    assert stop.recommendation=="NEEDS_CLARIFICATION" and stop.reason_code=="OWNER_STOP"


@pytest.mark.parametrize("source_kind",["report","task"])
def test_context_withdrawal_during_model_discards_advice_before_approval(dsn,source_kind):
    user,instance,conv,(parent,other)=setup(dsn,2)
    child=create_planning_goal(dsn,user,instance,conv,"inspect bracket",parent=parent)
    accept_contribution(dsn,user,instance,contribution_command(dsn,user,instance,conv,parent,child))
    task=add_task(dsn,user,instance,conv,child,"Inspect the bracket","Bracket inspection recorded")
    report,_=outcome_report(dsn,user,instance,conv,child,version(dsn,user,instance,child),
                            "The bracket has a scratch.","PROGRESS")
    source=report.evidence_turn_id if source_kind=="report" else task.approval_turn_id
    saved=link_memory(dsn,user,instance,conv,source)
    view=plan(dsn,user,instance,parent)
    assert view.snapshot.reviewable
    approved=authorize(dsn,user,instance,plan_command(dsn,user,instance,conv,view,"SUFFICIENT_FOR_NOW"))
    with psycopg.connect(dsn,autocommit=True) as conn:
        gateway=ContextGateway(conn,callback=lambda:invalidate(dsn,user,instance,saved,"EXPIRE"))
        with pytest.raises(VersionConflict,match="semantic planning"):
            assess_goal_plan(conn,actor(user),request(instance,view),gateway)
        assert gateway.calls==1
        assert conn.execute("SELECT count(*) FROM goal_plan_reviews WHERE goal_id=%s",(parent,)).fetchone()==(0,)
    with pytest.raises(VersionConflict,match="requires reassessment"):
        call(dsn,review_goal_plan,actor(user),approved)
    assert alignment_projection(dsn,user,instance,other)[:2]==("ELIGIBLE","VALIDATED")


def test_context_budget_and_missing_agent_permissions_stop_before_inference(dsn,monkeypatch):
    from test_phase3_tasks import make_task
    import persona_agent.goal_plan_advice as advice
    user,instance,conv,(parent,other)=setup(dsn,2)
    add_task(dsn,user,instance,conv,parent,"Inspect the bracket","Bracket inspection recorded")
    view=plan(dsn,user,instance,parent)
    monkeypatch.setattr(advice,"MAX_ITEMS",0)
    result=call(dsn,assess_goal_plan,actor(user),request(instance,view),NeverInfer())
    assert result.reason_code=="CONTEXT_BUDGET" and result.finding is None
    make_task(dsn,user,instance,conv,other,version(dsn,user,instance,other),
              executor="AGENT",capability="browser.search")
    blocked=plan(dsn,user,instance,other)
    result=call(dsn,assess_goal_plan,actor(user),request(instance,blocked),NeverInfer())
    assert result.reason_code=="OWNER_STOP" and not result.dispatch_authorized


def test_stale_ancestor_retires_pending_legacy_semantic_candidate_before_inference(dsn):
    from persona_agent.goal_decomposition import propose_derived_subgoal
    from persona_agent.goal_semantic_review import review_pending_subgoal
    user,instance,conv,root=goals.approved_book_goal(dsn)
    parent_proposal=goals.generalized_command(dsn,instance,root,outcome="Read 15 pages per day",
                                             criterion="Read 15 pages per day")
    assert call(dsn,propose_derived_subgoal,goals.goal_evaluator(user),parent_proposal).status=="PENDING_REVIEW"
    assert call(dsn,review_pending_subgoal,goals.semantic_reviewer(user),
                goals.semantic_command(instance,parent_proposal.proposal_id),
                goals.FakeSemanticGateway(goals.semantic_finding())).decision=="ACCEPTED"
    parent=parent_proposal.proposed_goal_id
    candidate=goals.generalized_command(dsn,instance,parent,outcome="Read 5 pages after breakfast",
                                        criterion="Read 5 pages after breakfast")
    assert call(dsn,propose_derived_subgoal,goals.goal_evaluator(user),candidate).status=="PENDING_REVIEW"
    before=version(dsn,user,instance,parent)
    outcome_report(dsn,user,instance,conv,root,version(dsn,user,instance,root),
                   "My reading schedule no longer works.","OBSTACLE")
    assert version(dsn,user,instance,parent)==before
    assert alignment_projection(dsn,user,instance,parent)[0]=="REVIEW"
    command=goals.semantic_command(instance,candidate.proposal_id)
    result=call(dsn,review_pending_subgoal,goals.semantic_reviewer(user),command,NeverInfer())
    assert result.decision=="SUPERSEDED" and result.alignment is None
    assert call(dsn,review_pending_subgoal,goals.semantic_reviewer(user),command,NeverInfer()).replayed
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT count(*) FROM goal_records WHERE goal_id=%s",
                            (candidate.proposed_goal_id,)).fetchone()==(0,)
        assert conn.execute("SELECT payload->>'reason' FROM events WHERE event_id=%s",
                            (result.event_id,)).fetchone()==("PARENT_ALIGNMENT_REASSESSMENT",)


def test_procedure_only_context_reviews_rendered_steps_instead_of_assuming_contribution(dsn):
    from test_phase3_runs import published,start_command
    from test_phase3_tasks import make_goal
    from test_mvp06d_strategy_research import select_command
    from persona_agent.goal_state import select_goal_strategy
    from persona_agent.procedure_state import create_personalized_approach
    from persona_agent.procedure_run_state import start_procedure_run
    import test_phase3_procedures as procedures

    user,_,instance,conv,template=published(dsn)
    goal=make_goal(dsn,user,instance,conv)
    source=goals.turn(dsn,user,instance,conv,"Try planning meals on Sundays")
    strategy,_=goals.strategy(dsn,user,instance,conv,source,goal,"Meal preparation")
    call(dsn,select_goal_strategy,actor(user),select_command(
        dsn,user,instance,conv,goal,strategy,version(dsn,user,instance,goal)))
    variant=procedures.variant_command(dsn,user,instance,conv,template,1,goal=goal,strategy=strategy)
    call(dsn,create_personalized_approach,actor(user),variant)
    before=plan(dsn,user,instance,goal)
    run=start_command(dsn,user,instance,conv,template,variant=variant.variant_id,revision=1)
    call(dsn,start_procedure_run,actor(user),run)
    after=plan(dsn,user,instance,goal)
    assert after.snapshot.has_procedure_work is True
    assert after.snapshot_sha256!=before.snapshot_sha256 and after.snapshot.reviewable
    with psycopg.connect(dsn,autocommit=True) as conn:
        gateway=ContextGateway(conn,verdict="DIVERGES")
        result=assess_goal_plan(conn,actor(user),request(instance,after),gateway)
        assert gateway.calls==1
        assert {i["description"] for i in gateway.data["items"]}=={
            "Generate the certificate","Verify certificate"}
        assert all(i["method"]["run_id"]==str(run.run_id) for i in gateway.data["items"])
        assert result.reason_code=="MODEL_ADVICE"
        assert result.recommendation=="NEEDS_CLARIFICATION" and result.finding is not None
        assert not result.dispatch_authorized and not result.parent_outcome_assessed
