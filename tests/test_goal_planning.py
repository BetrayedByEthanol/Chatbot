"""F7.3a Goal-owned contribution/coverage contracts on real PostgreSQL."""
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
psycopg=pytest.importorskip("psycopg")

from persona_agent.goal_contracts import (
    CreateGoalCommand,ReviewGoalContributionCommand,ReviewGoalPlanCommand,ReadGoalOutcome,
)
from persona_agent.goal_contribution import review_goal_contribution
from persona_agent.goal_planning import read_goal_plan,review_goal_plan
from persona_agent.goal_outcome import read_goal_outcome
from persona_agent.goal_state import create_goal,list_goals
from persona_agent.runtime import PermissionDenied,VersionConflict
from test_goal_dependency_readiness import setup,version,achieved
from test_goal_relationships import change
from test_phase3_goals import actor,call,authorize,alignment_projection,outcome_report,outcome_window
import test_phase3_goals as goals
from workflow_evidence_helpers import link_memory,invalidate


def create_planning_goal(dsn,user,instance,conv,title,*,parent=None):
    text="I want to complete "+title
    source=goals.turn(dsn,user,instance,conv,text)
    cmd=CreateGoalCommand(instance_id=instance,expected_generation=1,idempotency_key=uuid4().hex,
        conversation_id=conv,evidence_turn_id=source.turn_id,evidence_quote=text,
        goal_id=uuid4(),parent_goal_id=parent,
        expected_parent_version=version(dsn,user,instance,parent) if parent else None,
        title=title,desired_outcome=title+" completed",
        success_criterion="User confirms the agreed work is complete",horizon="SHORT")
    call(dsn,create_goal,actor(user),authorize(dsn,user,instance,cmd))
    return cmd.goal_id


def contribution_command(dsn,user,instance,conv,parent,child,*,decision="ACCEPT",
                         previous=None,evidence=(),**changes):
    rows={g.goal_id:g for g in call(dsn,list_goals,actor(user),instance)}
    text="I reviewed whether this subgoal supports the parent objective."
    src=goals.turn(dsn,user,instance,conv,text)
    fields=dict(instance_id=instance,expected_generation=1,idempotency_key=uuid4().hex,
        conversation_id=conv,evidence_turn_id=src.turn_id,evidence_quote=text,
        parent_goal_id=parent,child_goal_id=child,expected_parent_version=rows[parent].version,
        expected_child_version=rows[child].version,expected_previous_review_id=previous,
        decision=decision,reason="This is a distinct contribution, not a replacement objective.",
        parent_quote=rows[parent].desired_outcome if decision=="ACCEPT" else None,
        child_quote=rows[child].desired_outcome if decision=="ACCEPT" else None,
        parent_evidence_ids=evidence)
    fields.update(changes)
    return ReviewGoalContributionCommand(**fields)


def accept_contribution(dsn,user,instance,cmd):
    return call(dsn,review_goal_contribution,actor(user),authorize(dsn,user,instance,cmd))


def plan(dsn,user,instance,goal):
    return call(dsn,read_goal_plan,actor(user),instance,goal)


def plan_command(dsn,user,instance,conv,view,decision):
    text="I reviewed coverage of the approved parent objective."
    src=goals.turn(dsn,user,instance,conv,text)
    return ReviewGoalPlanCommand(instance_id=instance,expected_generation=1,idempotency_key=uuid4().hex,
        conversation_id=conv,evidence_turn_id=src.turn_id,evidence_quote=text,
        goal_id=view.snapshot.goal_id,expected_goal_version=view.snapshot.goal_version,
        expected_previous_review_id=view.latest_review_id,snapshot_sha256=view.snapshot_sha256,
        decision=decision,reason="Review remaining work against the original success criterion.",
        expansion_context_sha256=view.expansion_context_sha256 if decision=="ADDITIONAL_BRANCH_NEEDED" else None)


def accept_plan(dsn,user,instance,cmd):
    return call(dsn,review_goal_plan,actor(user),authorize(dsn,user,instance,cmd))


def test_direct_contribution_requires_exact_parent_scope_quotes_and_approval(dsn):
    user,instance,conv,(parent,unrelated)=setup(dsn,2)
    child=create_planning_goal(dsn,user,instance,conv,"inspect the damaged part",parent=parent)
    assert alignment_projection(dsn,user,instance,child)[:2]==("REVIEW","GOAL_LINEAGE_UNVERIFIED")
    first=plan(dsn,user,instance,parent)
    assert first.snapshot.next_review=="CONTRIBUTION_REVIEW" and not first.snapshot.reviewable
    wrong=contribution_command(dsn,user,instance,conv,unrelated,child)
    with pytest.raises(VersionConflict,match="actual direct parent"):
        accept_contribution(dsn,user,instance,wrong)
    bad=contribution_command(dsn,user,instance,conv,parent,child,parent_quote="fabricated criterion")
    with pytest.raises(VersionConflict,match="exact approved objective quotes"):
        accept_contribution(dsn,user,instance,bad)
    cmd=contribution_command(dsn,user,instance,conv,parent,child)
    with pytest.raises(PermissionDenied):
        call(dsn,review_goal_contribution,actor(user),cmd)
    approved=authorize(dsn,user,instance,cmd)
    accepted=call(dsn,review_goal_contribution,actor(user),approved)
    assert call(dsn,review_goal_contribution,actor(user),approved).replayed
    assert alignment_projection(dsn,user,instance,child)[:2]==("ELIGIBLE","VALIDATED")
    assert alignment_projection(dsn,user,instance,unrelated)[:2]==("ELIGIBLE","VALIDATED")
    view=plan(dsn,user,instance,parent)
    branch,=view.snapshot.branches
    assert branch.contribution_review_id==accepted.entity_id
    assert branch.contribution_state=="CURRENT" and branch.planning_state=="REVIEW_LEAF"
    assert view.snapshot.next_review=="REVIEW_REMAINING_OBJECTIVE"
    assert view.snapshot.additional_branch_candidate and not view.dispatch_authorized
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT count(*) FROM operations WHERE user_id=%s",(user,)).fetchone()==(0,)
        assert conn.execute("SELECT count(*) FROM goal_tasks WHERE user_id=%s",(user,)).fetchone()==(0,)
        with pytest.raises(psycopg.Error):
            conn.execute("DELETE FROM goal_contribution_reviews WHERE review_id=%s",(accepted.entity_id,))
    other,other_instance,_,_=setup(dsn,1)
    with pytest.raises(PermissionDenied):
        plan(dsn,other,other_instance,parent)


def test_multiple_current_branches_and_explicit_coverage_review_preserve_parent_criterion(dsn):
    user,instance,conv,(parent,)=setup(dsn,1)
    original=plan(dsn,user,instance,parent).snapshot
    assert original.next_review=="REVIEW_LEAF"
    first=create_planning_goal(dsn,user,instance,conv,"inspect damaged part",parent=parent)
    accept_contribution(dsn,user,instance,contribution_command(dsn,user,instance,conv,parent,first))
    gap=plan(dsn,user,instance,parent)
    reviewed=accept_plan(dsn,user,instance,plan_command(dsn,user,instance,conv,gap,"ADDITIONAL_BRANCH_NEEDED"))
    assert plan(dsn,user,instance,parent).accepted_coverage_decision=="ADDITIONAL_BRANCH_NEEDED"
    # Separate existing user-approved Goal creation, not automatic work.
    second=create_planning_goal(dsn,user,instance,conv,"prepare replacement part",parent=parent)
    assert alignment_projection(dsn,user,instance,first)[:2]==("ELIGIBLE","VALIDATED")
    stale=plan(dsn,user,instance,parent)
    assert stale.latest_review_id==reviewed.entity_id and stale.review_state=="REASSESSMENT_REQUIRED"
    assert stale.accepted_coverage_decision is None
    assert stale.snapshot.next_review=="CONTRIBUTION_REVIEW"
    accept_contribution(dsn,user,instance,contribution_command(dsn,user,instance,conv,parent,second))
    both=plan(dsn,user,instance,parent)
    assert {b.goal_id for b in both.snapshot.branches}=={first,second}
    assert all(b.contribution_state=="CURRENT" for b in both.snapshot.branches)
    cmd=authorize(dsn,user,instance,plan_command(dsn,user,instance,conv,both,"SUFFICIENT_FOR_NOW"))
    result=call(dsn,review_goal_plan,actor(user),cmd)
    assert call(dsn,review_goal_plan,actor(user),cmd).replayed
    after=plan(dsn,user,instance,parent)
    assert after.latest_review_id==result.entity_id and after.review_state=="CURRENT"
    assert after.accepted_coverage_decision=="SUFFICIENT_FOR_NOW"
    assert (after.snapshot.desired_outcome,after.snapshot.success_criterion)==(
        original.desired_outcome,original.success_criterion)
    assert not after.snapshot.parent_outcome_assessed
    # Child achievement never proves or closes the parent.
    achieved(dsn,user,instance,conv,first)
    assert plan(dsn,user,instance,parent).review_state=="REASSESSMENT_REQUIRED"
    read=ReadGoalOutcome(instance_id=instance,goal_id=parent,window=outcome_window(dsn,parent))
    outcome=call(dsn,read_goal_outcome,actor(user),read)
    assert outcome.disposition=="UNKNOWN" and outcome.goal_status=="ACTIVE"


def test_parent_material_evidence_and_withdrawal_invalidate_edges_without_fallback(dsn):
    user,instance,conv,(parent,unrelated)=setup(dsn,2)
    child=create_planning_goal(dsn,user,instance,conv,"inspect damaged part",parent=parent)
    old=accept_contribution(dsn,user,instance,contribution_command(dsn,user,instance,conv,parent,child))
    report,_=outcome_report(dsn,user,instance,conv,parent,version(dsn,user,instance,parent),
                             "The repair has another obstacle.","OBSTACLE")
    assert alignment_projection(dsn,user,instance,child)[0]=="REVIEW"
    stale=plan(dsn,user,instance,parent)
    assert stale.snapshot.branches[0].contribution_state=="REASSESSMENT_REQUIRED"
    missing=contribution_command(dsn,user,instance,conv,parent,child,previous=old.entity_id)
    with pytest.raises(VersionConflict,match="evidence requires reassessment"):
        accept_contribution(dsn,user,instance,missing)
    refreshed=contribution_command(dsn,user,instance,conv,parent,child,previous=old.entity_id,
                                    evidence=(report.evidence_id,))
    current=accept_contribution(dsn,user,instance,refreshed)
    assert alignment_projection(dsn,user,instance,child)[0]=="ELIGIBLE"
    view=plan(dsn,user,instance,parent)
    accept_plan(dsn,user,instance,plan_command(dsn,user,instance,conv,view,"SUFFICIENT_FOR_NOW"))
    invalidate(dsn,user,instance,link_memory(dsn,user,instance,conv,report.evidence_turn_id),"EXPIRE")
    after=plan(dsn,user,instance,parent)
    assert after.review_state=="REASSESSMENT_REQUIRED"
    assert after.snapshot.branches[0].contribution_review_id==current.entity_id
    assert after.snapshot.branches[0].contribution_state=="REASSESSMENT_REQUIRED"
    assert alignment_projection(dsn,user,instance,unrelated)[0]=="ELIGIBLE"
    # Retirement removes contribution proof only, not the independently
    # approved child or its existing user-owned work.
    retired=authorize(dsn,user,instance,contribution_command(dsn,user,instance,conv,parent,child,
        decision="RETIRE",previous=current.entity_id))
    result=call(dsn,review_goal_contribution,actor(user),retired)
    branch=plan(dsn,user,instance,parent).snapshot.branches[0]
    assert branch.contribution_state=="RETIRED" and branch.contribution_review_id==result.entity_id
    invalidate(dsn,user,instance,link_memory(dsn,user,instance,conv,retired.approval_turn_id),"EXPIRE")
    assert plan(dsn,user,instance,parent).snapshot.branches[0].contribution_state=="REASSESSMENT_REQUIRED"
    assert alignment_projection(dsn,user,instance,child)[0]=="REVIEW"
    refreshed_retirement=contribution_command(dsn,user,instance,conv,parent,child,
        decision="RETIRE",previous=result.entity_id)
    accept_contribution(dsn,user,instance,refreshed_retirement)
    assert plan(dsn,user,instance,parent).snapshot.branches[0].contribution_state=="RETIRED"


def test_bounded_planning_stops_at_budget_existing_work_and_unfinished_prerequisite(dsn,monkeypatch):
    import persona_agent.goal_planning as planning
    import persona_agent.goal_state as state
    from test_phase3_tasks import make_task
    user,instance,conv,(parent,prerequisite,independent)=setup(dsn,3)
    # Exercise exact production budget logic at a smaller cap; the existing
    # 12-child owner/CAS regression remains in test_phase3_goals.
    monkeypatch.setattr(planning,"_MAX_CHILDREN",2)
    monkeypatch.setattr(state,"_MAX_CHILDREN",2)
    for title in ("inspect part","prepare tools"):
        child=create_planning_goal(dsn,user,instance,conv,title,parent=parent)
        accept_contribution(dsn,user,instance,contribution_command(dsn,user,instance,conv,parent,child))
    full=plan(dsn,user,instance,parent).snapshot
    assert full.child_slots_remaining==0 and full.next_review=="BUDGET_EXHAUSTED"
    assert not full.additional_branch_candidate
    with pytest.raises(VersionConflict,match="subgoal budget"):
        create_planning_goal(dsn,user,instance,conv,"third branch",parent=parent)
    task,_,_=make_task(dsn,user,instance,conv,independent,version(dsn,user,instance,independent))
    assert plan(dsn,user,instance,independent).snapshot.next_review=="EXISTING_WORK_REVIEW"
    change(dsn,user,instance,parent,prerequisite)
    blocked=plan(dsn,user,instance,parent).snapshot
    assert blocked.next_review=="PREREQUISITE_BLOCKED"
    assert blocked.dependency.state=="WAITING" and not blocked.additional_branch_candidate
    assert not blocked.reviewable
    assert plan(dsn,user,instance,independent).snapshot.next_review=="EXISTING_WORK_REVIEW"
    from persona_agent.task_state import list_tasks
    assert call(dsn,list_tasks,actor(user),instance,independent)[0].task_id==task
    assert call(dsn,list_tasks,actor(user),instance,independent)[0].actionable


def test_late_contribution_and_plan_source_withdrawal_roll_back_and_plan_cas(dsn,monkeypatch):
    import persona_agent.goal_contribution as contribution
    import persona_agent.goal_planning as planning
    user,instance,conv,(parent,)=setup(dsn,1)
    child=create_planning_goal(dsn,user,instance,conv,"inspect damaged part",parent=parent)
    cmd=authorize(dsn,user,instance,contribution_command(dsn,user,instance,conv,parent,child))
    saved=link_memory(dsn,user,instance,conv,cmd.approval_turn_id)
    original=contribution.lock_scope
    def withdraw_before_lock(cur,uid,iid):
        invalidate(dsn,user,instance,saved,"EXPIRE")
        return original(cur,uid,iid)
    with monkeypatch.context() as patch:
        patch.setattr(contribution,"lock_scope",withdraw_before_lock)
        with pytest.raises(VersionConflict):
            call(dsn,review_goal_contribution,actor(user),cmd)
    assert version(dsn,user,instance,child)==1
    assert alignment_projection(dsn,user,instance,child)[0]=="REVIEW"
    renewed=authorize(dsn,user,instance,contribution_command(dsn,user,instance,conv,parent,child))
    call(dsn,review_goal_contribution,actor(user),renewed)
    saved_review=link_memory(dsn,user,instance,conv,renewed.approval_turn_id)
    view=plan(dsn,user,instance,parent)
    plan_cmd=authorize(dsn,user,instance,plan_command(dsn,user,instance,conv,view,"SUFFICIENT_FOR_NOW"))
    original_plan=planning.lock_scope
    def withdraw_before_plan_lock(cur,uid,iid):
        invalidate(dsn,user,instance,saved_review,"EXPIRE")
        return original_plan(cur,uid,iid)
    with monkeypatch.context() as patch:
        patch.setattr(planning,"lock_scope",withdraw_before_plan_lock)
        with pytest.raises(VersionConflict,match="changed before commit"):
            call(dsn,review_goal_plan,actor(user),plan_cmd)
    assert plan(dsn,user,instance,parent).latest_review_id is None
    rid=plan(dsn,user,instance,parent).snapshot.branches[0].contribution_review_id
    accept_contribution(dsn,user,instance,contribution_command(dsn,user,instance,conv,parent,child,previous=rid))
    view=plan(dsn,user,instance,parent)
    commands=[authorize(dsn,user,instance,plan_command(dsn,user,instance,conv,view,d))
              for d in ("SUFFICIENT_FOR_NOW","ADDITIONAL_BRANCH_NEEDED")]
    def submit(command):
        try:
            return call(dsn,review_goal_plan,actor(user),command)
        except VersionConflict:
            return None
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sum(r is not None for r in pool.map(submit,commands))==1
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT count(*) FROM goal_contribution_reviews WHERE child_goal_id=%s",(child,)).fetchone()==(2,)
        assert conn.execute("SELECT count(*) FROM goal_plan_reviews WHERE goal_id=%s",(parent,)).fetchone()==(1,)
        assert conn.execute("SELECT count(*) FROM command_receipts WHERE user_id=%s AND idempotency_key=ANY(%s)",
                            (user,[cmd.idempotency_key,plan_cmd.idempotency_key])).fetchone()==(0,)


def test_leaf_plan_pins_latest_report_and_never_treats_withdrawn_evidence_as_current(dsn):
    user,instance,conv,(parent,)=setup(dsn,1)
    report,_=outcome_report(dsn,user,instance,conv,parent,1,"Another obstacle remains.","OBSTACLE")
    saved=link_memory(dsn,user,instance,conv,report.evidence_turn_id)
    initial=plan(dsn,user,instance,parent)
    assert initial.snapshot.latest_parent_report_id==report.evidence_id
    assert initial.snapshot.parent_report_state=="CURRENT"
    accept_plan(dsn,user,instance,plan_command(dsn,user,instance,conv,initial,"ADDITIONAL_BRANCH_NEEDED"))
    invalidate(dsn,user,instance,saved,"EXPIRE")
    stale=plan(dsn,user,instance,parent)
    assert stale.review_state=="REASSESSMENT_REQUIRED" and stale.accepted_coverage_decision is None
    assert stale.snapshot.parent_report_state=="REASSESSMENT_REQUIRED"
    assert stale.snapshot.next_review=="EVIDENCE_REVIEW" and not stale.snapshot.reviewable


def test_workflow_evidence_fixture_links_distinct_turns_without_cross_withdrawal(dsn):
    # Identical text/value in separate authenticated turns still needs
    # independent Memory evidence identities. Re-linking the same turn
    # may reuse its record, but never a different turn's record.
    user,instance,conv,_=setup(dsn,1)
    first=goals.turn(dsn,user,instance,conv,"I reviewed this evidence.")
    second=goals.turn(dsn,user,instance,conv,"I reviewed this evidence.")
    a=link_memory(dsn,user,instance,conv,first.turn_id)
    b=link_memory(dsn,user,instance,conv,second.turn_id)
    assert a.memory_id!=b.memory_id
    assert link_memory(dsn,user,instance,conv,second.turn_id).memory_id==b.memory_id
    def current(turn_id):
        with psycopg.connect(dsn,autocommit=True) as conn:
            return conn.execute("SELECT workflow_source_current(%s,%s,%s,%s,NULL)",
                                (user,instance,conv,turn_id)).fetchone()[0]
    assert current(first.turn_id) and current(second.turn_id)
    invalidate(dsn,user,instance,a,"EXPIRE")
    assert not current(first.turn_id) and current(second.turn_id)
    invalidate(dsn,user,instance,b,"EXPIRE")
    assert not current(second.turn_id)


def test_recursive_plan_requires_current_nested_coverage_and_pins_deeper_evidence(dsn):
    user,instance,conv,(parent,independent)=setup(dsn,2)
    child=create_planning_goal(dsn,user,instance,conv,"inspect damaged part",parent=parent)
    accept_contribution(dsn,user,instance,contribution_command(dsn,user,instance,conv,parent,child))
    grandchild=create_planning_goal(dsn,user,instance,conv,"inspect mounting screws",parent=child)
    nested_edge=authorize(dsn,user,instance,contribution_command(dsn,user,instance,conv,child,grandchild))
    accepted_edge=call(dsn,review_goal_contribution,actor(user),nested_edge)
    view=plan(dsn,user,instance,parent)
    assert view.snapshot.next_review=="REVIEW_SUBPLAN"
    assert not view.snapshot.reviewable and not view.snapshot.additional_branch_candidate
    assert view.snapshot.branches[0].subplan_review_state=="UNREVIEWED"
    with pytest.raises(VersionConflict,match="requires reassessment"):
        accept_plan(dsn,user,instance,plan_command(dsn,user,instance,conv,view,"SUFFICIENT_FOR_NOW"))
    nested=plan(dsn,user,instance,child)
    gap=accept_plan(dsn,user,instance,plan_command(dsn,user,instance,conv,nested,"ADDITIONAL_BRANCH_NEEDED"))
    view=plan(dsn,user,instance,parent)
    assert view.snapshot.branches[0].subplan_review_id==gap.entity_id
    assert view.snapshot.branches[0].subplan_review_state=="CURRENT_GAP"
    assert not view.snapshot.additional_branch_candidate
    sufficient=accept_plan(dsn,user,instance,plan_command(dsn,user,instance,conv,
                           plan(dsn,user,instance,child),"SUFFICIENT_FOR_NOW"))
    view=plan(dsn,user,instance,parent)
    assert view.snapshot.reviewable
    branch=view.snapshot.branches[0]
    assert branch.subplan_review_state=="CURRENT_SUFFICIENT"
    assert branch.subplan_review_id==sufficient.entity_id
    root_review=accept_plan(dsn,user,instance,plan_command(dsn,user,instance,conv,view,"SUFFICIENT_FOR_NOW"))
    assert plan(dsn,user,instance,parent).review_state=="CURRENT"
    parent_version=version(dsn,user,instance,parent)
    child_version=version(dsn,user,instance,child)
    saved=link_memory(dsn,user,instance,conv,nested_edge.approval_turn_id)
    invalidate(dsn,user,instance,saved,"EXPIRE")
    stale=plan(dsn,user,instance,parent)
    assert version(dsn,user,instance,parent)==parent_version
    assert version(dsn,user,instance,child)==child_version
    assert stale.latest_review_id==root_review.entity_id
    assert stale.review_state=="REASSESSMENT_REQUIRED"
    assert stale.accepted_coverage_decision is None
    assert stale.snapshot.branches[0].subplan_review_state=="REASSESSMENT_REQUIRED"
    assert stale.snapshot.branches[0].subplan_snapshot_sha256!=branch.subplan_snapshot_sha256
    assert stale.snapshot.next_review=="REVIEW_SUBPLAN"
    assert not stale.snapshot.additional_branch_candidate
    assert alignment_projection(dsn,user,instance,child)[:2]==("ELIGIBLE","VALIDATED")
    assert alignment_projection(dsn,user,instance,grandchild)[0]=="REVIEW"
    assert alignment_projection(dsn,user,instance,independent)[:2]==("ELIGIBLE","VALIDATED")
    accept_contribution(dsn,user,instance,contribution_command(dsn,user,instance,conv,child,grandchild,
                        previous=accepted_edge.entity_id))
    accept_plan(dsn,user,instance,plan_command(dsn,user,instance,conv,
                plan(dsn,user,instance,child),"SUFFICIENT_FOR_NOW"))
    fresh=plan(dsn,user,instance,parent)
    assert fresh.review_state=="REASSESSMENT_REQUIRED" and fresh.snapshot.reviewable
    accept_plan(dsn,user,instance,plan_command(dsn,user,instance,conv,fresh,"SUFFICIENT_FOR_NOW"))
    assert plan(dsn,user,instance,parent).review_state=="CURRENT"
    assert not plan(dsn,user,instance,parent).snapshot.parent_outcome_assessed


def test_recursive_plan_budget_stops_without_partial_coverage(dsn,monkeypatch):
    import persona_agent.goal_planning as planning
    user,instance,conv,(parent,)=setup(dsn,1)
    child=create_planning_goal(dsn,user,instance,conv,"inspect damaged part",parent=parent)
    accept_contribution(dsn,user,instance,contribution_command(dsn,user,instance,conv,parent,child))
    grandchild=create_planning_goal(dsn,user,instance,conv,"inspect mounting screws",parent=child)
    accept_contribution(dsn,user,instance,contribution_command(dsn,user,instance,conv,child,grandchild))
    monkeypatch.setattr(planning,"_MAX_PLAN_NODES",2)
    with pytest.raises(VersionConflict,match="subtree exceeds review budget"):
        plan(dsn,user,instance,parent)
    assert plan(dsn,user,instance,child).snapshot.reviewable


def test_child_strategy_selection_requires_fresh_contribution_not_global_suspension(dsn):
    from test_mvp06d_strategy_research import select_command
    from persona_agent.goal_state import select_goal_strategy
    user,instance,conv,(parent,independent)=setup(dsn,2)
    child=create_planning_goal(dsn,user,instance,conv,"inspect damaged part",parent=parent)
    initial=accept_contribution(dsn,user,instance,contribution_command(dsn,user,instance,conv,parent,child))
    sibling=create_planning_goal(dsn,user,instance,conv,"prepare tools",parent=parent)
    accept_contribution(dsn,user,instance,contribution_command(dsn,user,instance,conv,parent,sibling))
    original=plan(dsn,user,instance,parent).snapshot
    source=goals.turn(dsn,user,instance,conv,"Try planning meals on Sundays")
    strategy,_=goals.strategy(dsn,user,instance,conv,source,child,"Alternative approach")
    assert alignment_projection(dsn,user,instance,child)[:2]==("ELIGIBLE","VALIDATED")
    call(dsn,select_goal_strategy,actor(user),select_command(dsn,user,instance,conv,child,strategy,
                                                          version(dsn,user,instance,child)))
    assert alignment_projection(dsn,user,instance,child)[0]=="REVIEW"
    assert alignment_projection(dsn,user,instance,sibling)[:2]==("ELIGIBLE","VALIDATED")
    assert alignment_projection(dsn,user,instance,independent)[:2]==("ELIGIBLE","VALIDATED")
    stale=plan(dsn,user,instance,parent).snapshot
    assert stale.next_review=="CONTRIBUTION_REVIEW"
    assert next(b for b in stale.branches if b.goal_id==child).contribution_state=="REASSESSMENT_REQUIRED"
    assert (stale.desired_outcome,stale.success_criterion)==(original.desired_outcome,original.success_criterion)
    accept_contribution(dsn,user,instance,contribution_command(dsn,user,instance,conv,parent,child,
                        previous=initial.entity_id))
    assert alignment_projection(dsn,user,instance,child)[:2]==("ELIGIBLE","VALIDATED")
    assert plan(dsn,user,instance,parent).snapshot.reviewable


def test_task_plan_distinguishes_ready_confirmation_completion_and_withdrawal(dsn):
    from test_phase3_tasks import make_task,edge,report_done,confirm_done
    user,instance,conv,(parent,)=setup(dsn,1)
    first,_,_=make_task(dsn,user,instance,conv,parent,version(dsn,user,instance,parent))
    second,_,_=make_task(dsn,user,instance,conv,parent,version(dsn,user,instance,parent),
                         title="Check completed work")
    edge(dsn,user,instance,conv,second,first,version(dsn,user,instance,parent))
    view=plan(dsn,user,instance,parent)
    tasks=view.snapshot.task_readiness
    assert (tasks.state,tasks.task_count,tasks.actionable_user_count,tasks.blocked_count)==(
        "ACTIONABLE_USER_WORK",2,1,1)
    assert "PREREQUISITE_NOT_CONFIRMED" in tasks.blocker_reasons
    assert view.snapshot.next_review=="EXISTING_WORK_REVIEW"
    assert view.snapshot.reviewable and not view.snapshot.additional_branch_candidate
    accept_plan(dsn,user,instance,plan_command(dsn,user,instance,conv,view,"SUFFICIENT_FOR_NOW"))
    report=report_done(dsn,user,instance,conv,first,1)
    awaiting=plan(dsn,user,instance,parent)
    assert awaiting.review_state=="REASSESSMENT_REQUIRED"
    assert awaiting.snapshot.task_readiness.state=="AWAITING_CONFIRMATION"
    assert awaiting.snapshot.task_readiness.awaiting_confirmation_count==1
    assert awaiting.snapshot.task_readiness.effective_completion_count==0
    assert awaiting.snapshot.next_review=="TASK_CONFIRMATION_REVIEW"
    assert not awaiting.snapshot.reviewable and not awaiting.snapshot.additional_branch_candidate
    confirm_done(dsn,user,instance,conv,first,report.version,report.report_id)
    ready=plan(dsn,user,instance,parent)
    assert ready.snapshot.task_readiness.actionable_user_count==1
    assert ready.snapshot.task_readiness.effective_completion_count==1
    assert ready.snapshot.task_readiness.independently_verified_count==0
    accept_plan(dsn,user,instance,plan_command(dsn,user,instance,conv,ready,"SUFFICIENT_FOR_NOW"))
    with psycopg.connect(dsn,autocommit=True) as conn:
        source=conn.execute("SELECT source_turn_id FROM task_outcome_reports WHERE report_id=%s",
                            (report.report_id,)).fetchone()[0]
    saved=link_memory(dsn,user,instance,conv,source)
    before=version(dsn,user,instance,parent)
    invalidate(dsn,user,instance,saved,"EXPIRE")
    stale=plan(dsn,user,instance,parent)
    assert version(dsn,user,instance,parent)==before
    assert stale.review_state=="REASSESSMENT_REQUIRED"
    assert stale.snapshot.task_readiness.state=="EVIDENCE_REVIEW"
    assert stale.snapshot.task_readiness.reassessment_count==1
    assert stale.snapshot.task_readiness.actionable_user_count==0
    assert stale.snapshot.next_review=="TASK_EVIDENCE_REVIEW"
    assert not stale.snapshot.reviewable and not stale.snapshot.parent_outcome_assessed


def test_task_plan_all_confirmed_is_not_goal_achievement(dsn):
    from test_phase3_tasks import make_task,report_done,confirm_done
    user,instance,conv,(parent,)=setup(dsn,1)
    task,_,_=make_task(dsn,user,instance,conv,parent,version(dsn,user,instance,parent))
    report=report_done(dsn,user,instance,conv,task,1)
    confirm_done(dsn,user,instance,conv,task,report.version,report.report_id)
    view=plan(dsn,user,instance,parent)
    assert view.snapshot.task_readiness.state=="ALL_EFFECTIVELY_COMPLETE"
    assert view.snapshot.task_readiness.effective_completion_count==1
    assert view.snapshot.task_readiness.independently_verified_count==0
    assert view.snapshot.reviewable and not view.snapshot.additional_branch_candidate
    accept_plan(dsn,user,instance,plan_command(dsn,user,instance,conv,view,"SUFFICIENT_FOR_NOW"))
    assert plan(dsn,user,instance,parent).review_state=="CURRENT"
    assert call(dsn,list_goals,actor(user),instance)[0].status=="ACTIVE"
    assert not view.snapshot.parent_outcome_assessed and not view.snapshot.dispatch_authorized


def test_unchecked_agent_task_stops_parent_expansion_without_blocking_independent_work(dsn):
    from test_phase3_tasks import make_task
    from persona_agent.task_state import list_tasks
    user,instance,conv,(parent,independent)=setup(dsn,2)
    child=create_planning_goal(dsn,user,instance,conv,"inspect damaged part",parent=parent)
    accept_contribution(dsn,user,instance,contribution_command(dsn,user,instance,conv,parent,child))
    make_task(dsn,user,instance,conv,child,version(dsn,user,instance,child),
              executor="AGENT",capability="browser.search")
    other,_,_=make_task(dsn,user,instance,conv,independent,version(dsn,user,instance,independent))
    view=plan(dsn,user,instance,parent)
    readiness=view.snapshot.branches[0].task_readiness
    assert readiness.state=="BLOCKED" and readiness.blocked_count==1
    assert readiness.actionable_user_count==0
    assert "CAPABILITY_AND_PERMISSION_UNCHECKED" in readiness.blocker_reasons
    assert not readiness.dispatch_authorized
    assert view.snapshot.next_review=="TASK_BLOCKED_REVIEW"
    assert not view.snapshot.reviewable and not view.snapshot.additional_branch_candidate
    with pytest.raises(VersionConflict,match="requires reassessment"):
        accept_plan(dsn,user,instance,plan_command(dsn,user,instance,conv,view,"SUFFICIENT_FOR_NOW"))
    assert call(dsn,list_tasks,actor(user),instance,independent)[0].task_id==other
    assert call(dsn,list_tasks,actor(user),instance,independent)[0].actionable


def test_task_plan_budget_rejects_truncation_across_branches(dsn,monkeypatch):
    import persona_agent.goal_planning as planning
    from test_phase3_tasks import make_task
    user,instance,conv,(parent,)=setup(dsn,1)
    for title in ("inspect part","prepare tools"):
        child=create_planning_goal(dsn,user,instance,conv,title,parent=parent)
        accept_contribution(dsn,user,instance,contribution_command(dsn,user,instance,conv,parent,child))
        make_task(dsn,user,instance,conv,child,version(dsn,user,instance,child))
    monkeypatch.setattr(planning,"_MAX_PLAN_TASKS",1)
    with pytest.raises(VersionConflict,match="Task review budget exceeded"):
        plan(dsn,user,instance,parent)
    assert plan(dsn,user,instance,child).snapshot.task_readiness.task_count==1


def test_delegated_semantic_contribution_reassessment_preserves_original_proof(dsn):
    from persona_agent.goal_decomposition import propose_derived_subgoal
    from persona_agent.goal_semantic_review import review_pending_subgoal
    user,instance,conv,parent=goals.approved_book_goal(dsn)
    numeric=goals.generalized_command(dsn,instance,parent,count=1)
    assert call(dsn,propose_derived_subgoal,goals.goal_evaluator(user),numeric).status=="ACCEPTED"
    proposal=goals.generalized_command(dsn,instance,parent,outcome="Read 15 pages per day",
                                       criterion="Read 15 pages per day")
    assert call(dsn,propose_derived_subgoal,goals.goal_evaluator(user),proposal).status=="PENDING_REVIEW"
    assert call(dsn,review_pending_subgoal,goals.semantic_reviewer(user),
                goals.semantic_command(instance,proposal.proposal_id),
                goals.FakeSemanticGateway(goals.semantic_finding())).decision=="ACCEPTED"
    child=proposal.proposed_goal_id
    assert alignment_projection(dsn,user,instance,child)[:2]==("ELIGIBLE","VALIDATED")
    report,_=outcome_report(dsn,user,instance,conv,parent,version(dsn,user,instance,parent),
                             "My daily reading schedule has changed.","OBSTACLE")
    assert alignment_projection(dsn,user,instance,child)[0]=="REVIEW"
    assert alignment_projection(dsn,user,instance,numeric.proposed_goal_id)[:2]==("ELIGIBLE","VALIDATED")
    assert plan(dsn,user,instance,parent).snapshot.next_review=="CONTRIBUTION_REVIEW"
    with pytest.raises(VersionConflict,match="evidence requires reassessment"):
        accept_contribution(dsn,user,instance,contribution_command(dsn,user,instance,conv,parent,child))
    cmd=authorize(dsn,user,instance,contribution_command(dsn,user,instance,conv,parent,child,
                                                        evidence=(report.evidence_id,)))
    accepted=call(dsn,review_goal_contribution,actor(user),cmd)
    assert call(dsn,review_goal_contribution,actor(user),cmd).replayed
    assert alignment_projection(dsn,user,instance,child)[:2]==("ELIGIBLE","VALIDATED")
    row=next(g for g in call(dsn,list_goals,actor(user),instance) if g.goal_id==child)
    assert row.creation_authority=="DELEGATED_REVIEWED"
    branch=next(b for b in plan(dsn,user,instance,parent).snapshot.branches if b.goal_id==child)
    assert branch.contribution_review_id==accepted.entity_id
    invalidate(dsn,user,instance,link_memory(dsn,user,instance,conv,cmd.approval_turn_id),"EXPIRE")
    assert alignment_projection(dsn,user,instance,child)[0]=="REVIEW"
    assert alignment_projection(dsn,user,instance,numeric.proposed_goal_id)[:2]==("ELIGIBLE","VALIDATED")
    fresh=accept_contribution(dsn,user,instance,contribution_command(dsn,user,instance,conv,parent,child,
                               previous=accepted.entity_id,evidence=(report.evidence_id,)))
    assert fresh.entity_id!=accepted.entity_id
    # A new user review cannot substitute for the original semantic proof.
    with psycopg.connect(dsn,autocommit=True) as conn:
        conn.execute("UPDATE goal_subgoal_semantic_reviews SET reviewed_parent_version=reviewed_parent_version+1 "
                     "WHERE proposal_id=%s",(proposal.proposal_id,))
    assert alignment_projection(dsn,user,instance,child)[0]=="REVIEW"
    with pytest.raises(VersionConflict,match="evidence requires reassessment"):
        accept_contribution(dsn,user,instance,contribution_command(dsn,user,instance,conv,parent,child,
                            previous=fresh.entity_id,evidence=(report.evidence_id,)))


def test_delegated_count_child_strategy_change_is_affected_only(dsn):
    from persona_agent.goal_decomposition import propose_derived_subgoal
    from test_mvp06d_strategy_research import select_command
    from persona_agent.goal_state import select_goal_strategy
    user,instance,conv,parent=goals.approved_book_goal(dsn)
    first=goals.generalized_command(dsn,instance,parent,count=1)
    assert call(dsn,propose_derived_subgoal,goals.goal_evaluator(user),first).status=="ACCEPTED"
    # Prepare the second command again after the first parent CAS.
    second=goals.generalized_command(dsn,instance,parent,count=2)
    assert call(dsn,propose_derived_subgoal,goals.goal_evaluator(user),second).status=="ACCEPTED"
    child=first.proposed_goal_id
    source=goals.turn(dsn,user,instance,conv,"Try planning meals on Sundays")
    strategy,_=goals.strategy(dsn,user,instance,conv,source,child,"Alternative reading approach")
    assert alignment_projection(dsn,user,instance,child)[:2]==("ELIGIBLE","VALIDATED")
    call(dsn,select_goal_strategy,actor(user),select_command(dsn,user,instance,conv,child,strategy,
                                                          version(dsn,user,instance,child)))
    assert alignment_projection(dsn,user,instance,child)[0]=="REVIEW"
    assert alignment_projection(dsn,user,instance,second.proposed_goal_id)[:2]==("ELIGIBLE","VALIDATED")
    accept_contribution(dsn,user,instance,contribution_command(dsn,user,instance,conv,parent,child))
    assert alignment_projection(dsn,user,instance,child)[:2]==("ELIGIBLE","VALIDATED")
    assert plan(dsn,user,instance,parent).snapshot.reviewable
