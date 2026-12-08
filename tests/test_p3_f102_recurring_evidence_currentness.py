"""F10.2: calendar-independent recurring provenance and finalizer fences."""
from uuid import uuid4

import pytest
psycopg=pytest.importorskip("psycopg")

from persona_agent import task_state
from persona_agent.runtime import VersionConflict
from persona_agent.goal_decomposition import propose_derived_subgoal
from test_mvp06c_goal_cycles import (
    helpers,approved,local_goal,plan,command_for,create,
)
from test_phase3_tasks import report_done,confirm_done,make_goal,make_task,edge,correction_command
from test_phase3_goals import (
    approved_book_goal,generalized_command,goal_evaluator,change_walking_root_status,
)
from workflow_evidence_helpers import link_memory,invalidate


def setup_cycle(dsn,calendar):
    if calendar=="UTC":
        return approved(dsn)
    _,_,seed,_,_=helpers()
    user,instance,_=seed(dsn)
    conv=uuid4()
    return user,instance,conv,local_goal(dsn,user,instance,conv)


def first_slot(dsn,user,instance,conv,goal,*,confirm=True):
    cmd=command_for(dsn,user,instance,conv,plan(dsn,user,instance,goal).next_task)
    create(dsn,user,cmd)
    report=report_done(dsn,user,instance,conv,cmd.task_id,1)
    confirmation=(confirm_done(dsn,user,instance,conv,cmd.task_id,report.version,report.report_id)
                  if confirm else None)
    return cmd,report,confirmation


def root_source(dsn,goal,which):
    with psycopg.connect(dsn,autocommit=True) as conn:
        return conn.execute(
            """SELECT g.source_conversation_id,
                      CASE WHEN %s='source' THEN g.source_turn_id
                           ELSE (e.payload->>'approval_turn_id')::uuid END
               FROM goal_records g JOIN events e ON e.event_id=g.created_event_id
               WHERE g.goal_id=%s""",(which,goal)).fetchone()


@pytest.mark.parametrize("calendar",["UTC","Europe/Berlin"])
@pytest.mark.parametrize("state,withdraw",[
    ("reported","plan_source"),("reported","plan_approval"),
    ("confirmed","plan_approval"),("confirmed","report_source"),
    ("confirmed","confirmation_approval"),
])
def test_occurrence_credit_requires_current_exact_evidence_for_both_calendars(dsn,monkeypatch,calendar,state,withdraw):
    user,instance,conv,goal=setup_cycle(dsn,calendar)
    cmd,report,confirmation=first_slot(dsn,user,instance,conv,goal,confirm=state=="confirmed")
    before=plan(dsn,user,instance,goal)
    assert before.calendar_timezone==calendar
    assert (before.reported_count,before.confirmed_count)==(1,int(state=="confirmed"))
    other=plan(dsn,user,instance,goal)
    if withdraw=="plan_source":
        turn=cmd.evidence_turn_id
    elif withdraw=="plan_approval":
        turn=cmd.approval_turn_id
    else:
        with psycopg.connect(dsn,autocommit=True) as conn:
            if withdraw=="report_source":
                turn=conn.execute("SELECT source_turn_id FROM task_outcome_reports WHERE report_id=%s",
                                  (report.report_id,)).fetchone()[0]
            else:
                turn=conn.execute("SELECT approval_turn_id FROM task_user_confirmations WHERE confirmation_id=%s",
                                  (confirmation.confirmation_id,)).fetchone()[0]
    saved=link_memory(dsn,user,instance,conv,turn)
    invalidate(dsn,user,instance,saved,"EXPIRE")
    after=plan(dsn,user,instance,goal)
    assert after.goal_version==before.goal_version
    assert after.decision=="WAIT_FOR_EVIDENCE" and after.next_task is None
    assert (after.reported_count,after.confirmed_count,after.independently_verified_count)==(0,0,0)
    assert after.occurrences[0]==other.occurrences[0].model_copy(
        update={"evidence_state":"REQUIRES_REASSESSMENT"})
    # The affected historical window retains the original IDs and stale
    # state; independent next-cycle capacity does not rely on old credit.
    monkeypatch.setattr(task_state,"_task_clock",lambda cur:before.window_end_at)
    next_cycle=plan(dsn,user,instance,goal)
    assert next_cycle.decision=="PROPOSE_ONE_TASK" and next_cycle.next_task.ordinal==1
    old=plan(dsn,user,instance,goal,window_start=before.window_start)
    assert old.decision=="WINDOW_CLOSED" and old.occurrences==after.occurrences


@pytest.mark.parametrize("calendar",["UTC","Europe/Berlin"])
@pytest.mark.parametrize("which",["source","approval"])
def test_withdrawn_goal_origin_preserves_history_but_removes_credit_and_admission(dsn,calendar,which):
    user,instance,conv,goal=setup_cycle(dsn,calendar)
    cmd,_,_=first_slot(dsn,user,instance,conv,goal)
    before=plan(dsn,user,instance,goal)
    second=command_for(dsn,user,instance,conv,before.next_task)
    source_conv,source=root_source(dsn,goal,which)
    saved=link_memory(dsn,user,instance,source_conv,source)
    invalidate(dsn,user,instance,saved,"EXPIRE")
    after=plan(dsn,user,instance,goal)
    assert after.decision=="GOAL_ORIGIN_REASSESSMENT"
    assert after.goal_version==before.goal_version and after.goal_status=="ACTIVE"
    assert after.next_task is None and after.reported_count==after.confirmed_count==0
    assert after.occurrences[0].task_id==cmd.task_id
    assert after.occurrences[0].task_status=="USER_CONFIRMED"
    assert after.occurrences[0].evidence_state=="REQUIRES_REASSESSMENT"
    with pytest.raises(VersionConflict,match="GOAL_ORIGIN_REASSESSMENT"):
        create(dsn,user,second)
    assert plan(dsn,user,instance,goal)==after


def test_delegated_original_attribution_is_not_current_admission_status(dsn):
    actor,call,_,_,_=helpers()
    user,instance,conv,root=approved_book_goal(dsn,count=3)
    child=generalized_command(dsn,instance,root,count=2,
        outcome="Read 2 books per month",criterion="Read at least 2 books per month")
    assert call(dsn,propose_derived_subgoal,goal_evaluator(user),child).status=="ACCEPTED"
    goal=child.proposed_goal_id
    first_slot(dsn,user,instance,conv,goal)
    before=plan(dsn,user,instance,goal)
    assert before.confirmed_count==1 and before.decision=="PROPOSE_ONE_TASK"
    root_version=plan(dsn,user,instance,root).goal_version
    change_walking_root_status(dsn,user,instance,root,status="PAUSED",version=root_version)
    paused=plan(dsn,user,instance,goal)
    assert paused.decision=="INACTIVE" and paused.confirmed_count==1
    assert paused.occurrences==before.occurrences
    # Now revoke the actual ancestor origin, not merely its active status.
    source_conv,source=root_source(dsn,root,"approval")
    invalidate(dsn,user,instance,link_memory(dsn,user,instance,source_conv,source),"EXPIRE")
    after=plan(dsn,user,instance,goal)
    assert after.decision=="GOAL_ORIGIN_REASSESSMENT"
    assert after.reported_count==after.confirmed_count==0
    assert after.occurrences[0].evidence_state=="REQUIRES_REASSESSMENT"
    assert after.occurrences[0].task_id==before.occurrences[0].task_id


@pytest.mark.parametrize("calendar",["UTC","Europe/Berlin"])
@pytest.mark.parametrize("change",["report","origin","rollover"])
def test_late_fence_rechecks_both_calendars_and_rolls_back_slot_admission(dsn,monkeypatch,calendar,change):
    user,instance,conv,goal=setup_cycle(dsn,calendar)
    first,report,_=first_slot(dsn,user,instance,conv,goal)
    before=plan(dsn,user,instance,goal)
    second=command_for(dsn,user,instance,conv,before.next_task)
    saved=None
    if change=="report":
        with psycopg.connect(dsn,autocommit=True) as conn:
            source=conn.execute("SELECT source_turn_id FROM task_outcome_reports WHERE report_id=%s",
                                (report.report_id,)).fetchone()[0]
        saved=link_memory(dsn,user,instance,conv,source)
    elif change=="origin":
        source_conv,source=root_source(dsn,goal,"approval")
        saved=link_memory(dsn,user,instance,source_conv,source)
    real_lock=task_state.lock_scope
    def race(cur,uid,iid):
        if saved is not None:
            invalidate(dsn,user,instance,saved,"EXPIRE")
        else:
            monkeypatch.setattr(task_state,"_task_clock",lambda cur:before.window_end_at)
        return real_lock(cur,uid,iid)
    expected={"report":"WAIT_FOR_EVIDENCE","origin":"GOAL_ORIGIN_REASSESSMENT",
              "rollover":"WINDOW_CLOSED"}[change]
    with monkeypatch.context() as patch:
        patch.setattr(task_state,"lock_scope",race)
        with pytest.raises(VersionConflict,match=expected):
            create(dsn,user,second)
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT count(*) FROM goal_tasks WHERE task_id=%s",(second.task_id,)).fetchone()==(0,)
        assert conn.execute("SELECT count(*) FROM goal_recurring_task_slots WHERE goal_id=%s",(goal,)).fetchone()==(1,)
        assert conn.execute("SELECT version FROM goal_records WHERE goal_id=%s",(goal,)).fetchone()==(before.goal_version,)
        assert conn.execute(
            "SELECT count(*) FROM command_receipts WHERE user_id=%s AND instance_id=%s AND idempotency_key=%s",
            (user,instance,second.idempotency_key)).fetchone()==(0,)
        assert conn.execute(
            "SELECT count(*) FROM events WHERE user_id=%s AND instance_id=%s AND payload->>'task_id'=%s",
            (user,instance,str(second.task_id))).fetchone()==(0,)
    old=plan(dsn,user,instance,goal,window_start=before.window_start)
    assert old.occurrences[0].task_id==first.task_id and old.goal_version==before.goal_version
    if change=="rollover":
        assert old.confirmed_count==1 and old.decision=="WINDOW_CLOSED"
        next_cycle=plan(dsn,user,instance,goal)
        assert next_cycle.next_task.ordinal==1
        fresh=command_for(dsn,user,instance,conv,next_cycle.next_task)
        assert create(dsn,user,fresh).version==1
        assert create(dsn,user,fresh).replayed
    else:
        assert old.confirmed_count==0 and old.occurrences[0].evidence_state=="REQUIRES_REASSESSMENT"


@pytest.mark.parametrize("calendar",["UTC","Europe/Berlin"])
def test_unconfirmed_report_with_stale_prerequisite_is_not_eligible_credit(dsn,calendar):
    actor,call,_,_,_=helpers()
    user,instance,conv,goal=setup_cycle(dsn,calendar)
    other=make_goal(dsn,user,instance,conv)
    prerequisite,_,_=make_task(dsn,user,instance,conv,other,1)
    cmd=command_for(dsn,user,instance,conv,plan(dsn,user,instance,goal).next_task)
    create(dsn,user,cmd)
    linked=edge(dsn,user,instance,conv,cmd.task_id,prerequisite,
                plan(dsn,user,instance,goal).goal_version)
    report=report_done(dsn,user,instance,conv,prerequisite,1)
    confirmed=confirm_done(dsn,user,instance,conv,prerequisite,report.version,report.report_id)
    report_done(dsn,user,instance,conv,cmd.task_id,linked.version)
    before=plan(dsn,user,instance,goal)
    assert before.reported_count==1 and before.confirmed_count==0
    correction=correction_command(dsn,user,instance,conv,prerequisite,confirmed.version,
                                  confirmation_id=confirmed.confirmation_id)
    call(dsn,task_state.correct_task_outcome,actor(user),correction)
    after=plan(dsn,user,instance,goal)
    assert after.occurrences[0].task_status=="USER_REPORTED_DONE"
    assert after.occurrences[0].evidence_state=="REQUIRES_REASSESSMENT"
    assert after.reported_count==after.confirmed_count==0
