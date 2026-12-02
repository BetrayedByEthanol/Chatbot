"""Read-only, source-current root dependency projection on real PostgreSQL."""
from uuid import uuid4

import pytest
psycopg=pytest.importorskip("psycopg")

from persona_agent.goal_contracts import CreateGoalCommand,SetGoalStatusCommand
from persona_agent.goal_dependency_readiness import read_goal_dependency_readiness
from persona_agent.goal_state import create_goal,list_goals,set_goal_status
from persona_agent.goal_lifecycle import (
    declare_one_time_goal,close_achieved_goal,reopen_achieved_goal,read_goal_lifecycle,
)
from persona_agent.goal_outcome import review_goal_outcome
from persona_agent.runtime import PermissionDenied,VersionConflict
from test_phase3_goals import (
    actor,call,seed,turn,authorize,lifecycle_command,outcome_report,outcome_review,outcome_window,
)
from test_goal_relationships import change
from workflow_evidence_helpers import link_memory,invalidate


def create_root(dsn,user,instance,conv,title,*,parent=None,parent_version=None):
    quote=f"I want to finish {title}."
    source=turn(dsn,user,instance,conv,quote)
    cmd=CreateGoalCommand(instance_id=instance,expected_generation=1,idempotency_key=uuid4().hex,
        conversation_id=conv,evidence_turn_id=source.turn_id,evidence_quote=quote,
        goal_id=uuid4(),parent_goal_id=parent,expected_parent_version=parent_version,
        title=title,desired_outcome=f"{title} completed",
        success_criterion="User confirms the agreed work is complete",horizon="SHORT")
    call(dsn,create_goal,actor(user),authorize(dsn,user,instance,cmd))
    return cmd.goal_id


def setup(dsn,n):
    user,instance,_=seed(dsn)
    conv=uuid4()
    ids=[create_root(dsn,user,instance,conv,f"repair {i}") for i in range(n)]
    return user,instance,conv,ids


def version(dsn,user,instance,goal):
    return next(g.version for g in call(dsn,list_goals,actor(user),instance) if g.goal_id==goal)


def report_and_assess(dsn,user,instance,conv,goal):
    report,recorded=outcome_report(dsn,user,instance,conv,goal,
        version(dsn,user,instance,goal),"The agreed repair is complete.","SUCCESS_REPORTED")
    review=outcome_review(dsn,user,instance,conv,goal,recorded.goal_version,
        outcome_window(dsn,goal),report_ids=(report.evidence_id,))
    met=call(dsn,review_goal_outcome,actor(user),authorize(dsn,user,instance,review))
    return report,met


def close(dsn,user,instance,conv,goal,assessment):
    declaration=lifecycle_command(dsn,user,instance,conv,goal,
        version(dsn,user,instance,goal),"declare")
    declared=call(dsn,declare_one_time_goal,actor(user),authorize(dsn,user,instance,declaration))
    cmd=lifecycle_command(dsn,user,instance,conv,goal,declared.goal_version,"close",
                          assessment_id=assessment.entity_id)
    return call(dsn,close_achieved_goal,actor(user),authorize(dsn,user,instance,cmd))


def achieved(dsn,user,instance,conv,goal):
    report,assessment=report_and_assess(dsn,user,instance,conv,goal)
    return report,assessment,close(dsn,user,instance,conv,goal,assessment)


def readiness(dsn,user,instance,goal):
    return call(dsn,read_goal_dependency_readiness,actor(user),instance,goal)


def test_transitive_readiness_distinguishes_local_achievement_and_met_assessment(dsn):
    user,instance,conv,(a,b,c,unrelated)=setup(dsn,4)
    assert readiness(dsn,user,instance,a).state=="NO_PREREQUISITES"
    change(dsn,user,instance,a,unrelated,kind="RELATED")
    assert readiness(dsn,user,instance,a).state=="NO_PREREQUISITES"
    change(dsn,user,instance,a,b)
    change(dsn,user,instance,b,c)
    first=readiness(dsn,user,instance,a)
    assert first.state=="WAITING" and first.reason=="PREREQUISITE_UNFINISHED"
    assert {(r.goal_id,r.other_goal_id) for r in first.relationships}=={(a,b),(b,c)}
    assert {p.goal_id:p.state for p in first.prerequisites}=={b:"WAITING",c:"WAITING"}
    # MET remains an independent outcome assessment. The closure gate
    # now rejects B while its own prerequisite C remains unfinished.
    _,met_b=report_and_assess(dsn,user,instance,conv,b)
    assert readiness(dsn,user,instance,a).state=="WAITING"
    declaration=lifecycle_command(dsn,user,instance,conv,b,version(dsn,user,instance,b),"declare")
    declared=call(dsn,declare_one_time_goal,actor(user),authorize(dsn,user,instance,declaration))
    close_b=authorize(dsn,user,instance,lifecycle_command(
        dsn,user,instance,conv,b,declared.goal_version,"close",assessment_id=met_b.entity_id))
    with pytest.raises(VersionConflict,match="PREREQUISITE_UNFINISHED"):
        call(dsn,close_achieved_goal,actor(user),close_b)
    assert version(dsn,user,instance,b)==declared.goal_version
    assert call(dsn,read_goal_lifecycle,actor(user),instance,b).status=="ACTIVE"
    _,met_c,closed_c=achieved(dsn,user,instance,conv,c)
    second=readiness(dsn,user,instance,a)
    assert second.state=="WAITING"
    assert {p.goal_id:p.state for p in second.prerequisites}=={b:"WAITING",c:"SATISFIED"}
    closed_b=call(dsn,close_achieved_goal,actor(user),close_b)
    assert call(dsn,read_goal_lifecycle,actor(user),instance,b).effective_achievement
    before=call(dsn,list_goals,actor(user),instance)
    ready=readiness(dsn,user,instance,a)
    assert ready.state=="SATISFIED" and ready.reason=="ALL_PREREQUISITES_SATISFIED"
    assert ready.goal_status=="ACTIVE" and ready.dispatch_authorized is False
    assert all(r.evidence_status=="CURRENT" and r.execution_gate is False for r in ready.relationships)
    assert {p.assessment_id for p in ready.prerequisites}=={met_b.entity_id,met_c.entity_id}
    assert {p.closure_id for p in ready.prerequisites}=={closed_b.entity_id,closed_c.entity_id}
    by_goal={p.goal_id:p for p in ready.prerequisites}
    assert by_goal[b].state=="SATISFIED" and by_goal[b].epistemic_status=="USER_CONFIRMED"
    assert readiness(dsn,user,instance,a)==ready
    assert call(dsn,list_goals,actor(user),instance)==before
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT count(*) FROM operations WHERE user_id=%s AND instance_id=%s",
                            (user,instance)).fetchone()==(0,)


def test_reopening_and_source_withdrawal_propagate_without_status_mutation(dsn):
    user,instance,conv,(a,b,c)=setup(dsn,3)
    change(dsn,user,instance,a,b)
    change(dsn,user,instance,b,c)
    report,_,closed=achieved(dsn,user,instance,conv,c)
    achieved(dsn,user,instance,conv,b)
    assert readiness(dsn,user,instance,a).state=="SATISFIED"
    saved=link_memory(dsn,user,instance,conv,report.evidence_turn_id)
    invalidate(dsn,user,instance,saved,"EXPIRE")
    stale=readiness(dsn,user,instance,a)
    assert stale.state=="REASSESSMENT_REQUIRED" and stale.reason=="PREREQUISITE_REASSESSMENT"
    p=next(p for p in stale.prerequisites if p.goal_id==c)
    assert p.status=="ACHIEVED" and p.reason=="ACHIEVEMENT_UNVERIFIED"
    assert p.closure_id==closed.entity_id and p.epistemic_status=="UNKNOWN"
    assert call(dsn,read_goal_lifecycle,actor(user),instance,c).needs_reassessment
    reopen=lifecycle_command(dsn,user,instance,conv,c,version(dsn,user,instance,c),"reopen",
                            closure_id=closed.entity_id,reason="The previous repair evidence needs correction.")
    call(dsn,reopen_achieved_goal,actor(user),authorize(dsn,user,instance,reopen))
    waiting=readiness(dsn,user,instance,a)
    assert waiting.state=="WAITING"
    assert next(p for p in waiting.prerequisites if p.goal_id==c).status=="ACTIVE"
    assert next(p for p in waiting.prerequisites if p.goal_id==b).state=="SATISFIED"
    assert readiness(dsn,user,instance,b).goal_status=="ACHIEVED"
    assert readiness(dsn,user,instance,a).goal_status=="ACTIVE"


def test_invalid_edge_is_not_silently_removed_from_dependency_projection(dsn):
    user,instance,conv,(a,b)=setup(dsn,2)
    result,cmd=change(dsn,user,instance,a,b)
    achieved(dsn,user,instance,conv,b)
    assert readiness(dsn,user,instance,a).state=="SATISFIED"
    saved=link_memory(dsn,user,instance,cmd.conversation_id,cmd.approval_turn_id)
    invalidate(dsn,user,instance,saved,"EXPIRE")
    stale=readiness(dsn,user,instance,a)
    assert stale.state=="REASSESSMENT_REQUIRED" and stale.reason=="RELATIONSHIP_REASSESSMENT"
    assert stale.relationships[0].relationship_id==result.entity_id
    assert stale.relationships[0].evidence_status=="REASSESSMENT_REQUIRED"
    assert stale.prerequisites[0].state=="SATISFIED"
    change(dsn,user,instance,a,b,action="REMOVE",revision=1)
    assert readiness(dsn,user,instance,a).state=="NO_PREREQUISITES"


def test_paused_and_abandoned_prerequisites_are_not_satisfied(dsn):
    user,instance,conv,(a,b)=setup(dsn,2)
    change(dsn,user,instance,a,b)
    def status(value):
        quote=f"Please set this goal to {value}."
        source=turn(dsn,user,instance,conv,quote)
        cmd=SetGoalStatusCommand(instance_id=instance,expected_generation=1,
            idempotency_key=uuid4().hex,conversation_id=conv,evidence_turn_id=source.turn_id,
            evidence_quote=quote,goal_id=b,expected_goal_version=version(dsn,user,instance,b),
            new_status=value)
        return call(dsn,set_goal_status,actor(user),authorize(dsn,user,instance,cmd))
    status("PAUSED")
    waiting=readiness(dsn,user,instance,a)
    assert waiting.state=="WAITING" and waiting.prerequisites[0].status=="PAUSED"
    status("ABANDONED")
    stale=readiness(dsn,user,instance,a)
    assert stale.state=="REASSESSMENT_REQUIRED" and stale.prerequisites[0].reason=="ABANDONED"


def test_dependency_projection_scope_and_root_boundary(dsn):
    user,instance,conv,(a,)=setup(dsn,1)
    foreign_user,foreign_instance,_,(foreign,)=setup(dsn,1)
    with pytest.raises(PermissionDenied):
        readiness(dsn,user,instance,foreign)
    with pytest.raises(PermissionDenied):
        readiness(dsn,foreign_user,foreign_instance,a)
    child=create_root(dsn,user,instance,conv,"subgoal repair",parent=a,parent_version=1)
    with pytest.raises(VersionConflict,match="root"):
        readiness(dsn,user,instance,child)

# P3-F2.3b.2a: new owner admissions inherit the root prerequisite graph.
def test_task_admission_inherits_root_dependencies_and_preserves_existing_reports(dsn):
    from test_phase3_tasks import make_task,report_done
    from persona_agent.task_state import list_tasks
    user,instance,conv,(a,b,unrelated)=setup(dsn,3)
    child=create_root(dsn,user,instance,conv,"child repair",parent=a,parent_version=1)
    change(dsn,user,instance,a,b)
    before=call(dsn,list_goals,actor(user),instance)
    for target in (a,child):
        with pytest.raises(VersionConflict,match="PREREQUISITE_UNFINISHED"):
            make_task(dsn,user,instance,conv,target,version(dsn,user,instance,target))
        assert call(dsn,list_tasks,actor(user),instance,target)==()
    assert call(dsn,list_goals,actor(user),instance)==before
    # No unrelated scope-wide block.
    make_task(dsn,user,instance,conv,unrelated,version(dsn,user,instance,unrelated))
    report,_,closed=achieved(dsn,user,instance,conv,b)
    task,created,_=make_task(dsn,user,instance,conv,child,version(dsn,user,instance,child))
    assert created.action=="TASK_CREATED"
    reopen=lifecycle_command(dsn,user,instance,conv,b,version(dsn,user,instance,b),"reopen",
                            closure_id=closed.entity_id,reason="The prerequisite needs more work.")
    call(dsn,reopen_achieved_goal,actor(user),authorize(dsn,user,instance,reopen))
    assert readiness(dsn,user,instance,a).state=="WAITING"
    with pytest.raises(VersionConflict,match="PREREQUISITE_UNFINISHED"):
        make_task(dsn,user,instance,conv,child,version(dsn,user,instance,child))
    # Do not destroy work or refuse a factual report merely because a
    # prerequisite became unfinished after the Task was admitted.
    recorded=report_done(dsn,user,instance,conv,task,created.version)
    assert recorded.report_id is not None
    existing,=call(dsn,list_tasks,actor(user),instance,child)
    assert existing.status=="USER_REPORTED_DONE"


def test_goal_closure_and_task_creation_reject_withdrawn_dependency_approval(dsn):
    from test_phase3_tasks import make_task
    user,instance,conv,(a,b)=setup(dsn,2)
    _,link=change(dsn,user,instance,a,b)
    achieved(dsn,user,instance,conv,b)
    _,met=report_and_assess(dsn,user,instance,conv,a)
    saved=link_memory(dsn,user,instance,link.conversation_id,link.approval_turn_id)
    invalidate(dsn,user,instance,saved,"EXPIRE")
    with pytest.raises(VersionConflict,match="RELATIONSHIP_REASSESSMENT"):
        make_task(dsn,user,instance,conv,a,version(dsn,user,instance,a))
    with pytest.raises(VersionConflict,match="RELATIONSHIP_REASSESSMENT"):
        close(dsn,user,instance,conv,a,met)
    assert call(dsn,read_goal_lifecycle,actor(user),instance,a).status=="ACTIVE"
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT count(*) FROM goal_tasks WHERE goal_id=%s",(a,)).fetchone()==(0,)
        assert conn.execute("SELECT count(*) FROM goal_achievement_closures WHERE goal_id=%s",
                            (a,)).fetchone()==(0,)
    # A fresh explicit retirement, not withdrawal alone, removes the edge.
    change(dsn,user,instance,a,b,action="REMOVE",revision=1)
    cmd=lifecycle_command(dsn,user,instance,conv,a,version(dsn,user,instance,a),"close",
                          assessment_id=met.entity_id)
    assert call(dsn,close_achieved_goal,actor(user),authorize(dsn,user,instance,cmd)).action=="GOAL_ACHIEVED"


def test_recurring_slot_admission_waits_without_consuming_slot_or_receipt(dsn):
    from test_mvp06c_goal_cycles import approved,plan,command_for,create
    user,instance,conv,goal=approved(dsn)
    prerequisite=create_root(dsn,user,instance,conv,"prepare walking shoes")
    change(dsn,user,instance,goal,prerequisite)
    draft=plan(dsn,user,instance,goal).next_task
    assert draft is not None
    cmd=command_for(dsn,user,instance,conv,draft)
    before=version(dsn,user,instance,goal)
    with pytest.raises(VersionConflict,match="PREREQUISITE_UNFINISHED"):
        create(dsn,user,cmd)
    assert version(dsn,user,instance,goal)==before
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT count(*) FROM goal_recurring_task_slots WHERE goal_id=%s",
                            (goal,)).fetchone()==(0,)
        assert conn.execute("SELECT count(*) FROM command_receipts WHERE user_id=%s AND instance_id=%s AND idempotency_key=%s",
                            (user,instance,cmd.idempotency_key)).fetchone()==(0,)
    achieved(dsn,user,instance,conv,prerequisite)
    assert create(dsn,user,cmd).action=="TASK_CREATED"
    assert create(dsn,user,cmd).replayed
