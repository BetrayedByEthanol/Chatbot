"""P3-F3.2a: explicit Goal conflict/priority owner contracts on PostgreSQL."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timedelta,timezone
from time import monotonic,sleep
from uuid import uuid4

import pytest
psycopg=pytest.importorskip("psycopg")
from pydantic import ValidationError

from persona_agent.goal_arbitration import set_goal_arbitration,read_goal_arbitrations
from persona_agent.goal_contracts import SetGoalArbitrationCommand,SetGoalStatusCommand
from persona_agent.goal_state import list_goals,set_goal_status
from persona_agent.runtime import IdempotencyConflict,PermissionDenied,VersionConflict
from persona_agent.task_state import list_tasks
from test_goal_dependency_readiness import setup,version,achieved,create_root
import test_phase3_goals as goals
from test_phase3_goals import actor,authorize,call,lifecycle_command
from test_phase3_tasks import make_task,priority
from workflow_evidence_helpers import link_memory,invalidate


def arbitration_command(dsn,user,instance,conv,a,b,*,kind="RESOURCE",
                        decision="REVIEW_REQUIRED",preferred=None,revision=0,expires_at=None):
    text=("Prioritize the goals for this shared resource." if decision=="PREFER"
          else "Record this exact reviewed conflict decision.")
    source=goals.turn(dsn,user,instance,conv,text)
    return SetGoalArbitrationCommand(instance_id=instance,expected_generation=1,
        idempotency_key=uuid4().hex,conversation_id=conv,evidence_turn_id=source.turn_id,
        evidence_quote=text,goal_id=a,other_goal_id=b,
        expected_goal_version=version(dsn,user,instance,a),
        expected_other_goal_version=version(dsn,user,instance,b),
        conflict_kind=kind,decision=decision,preferred_goal_id=preferred,
        expected_revision=revision,expires_at=expires_at)


def record(dsn,user,instance,cmd):
    return call(dsn,set_goal_arbitration,actor(user),authorize(dsn,user,instance,cmd))


def projection(dsn,user,instance,**kwargs):
    return call(dsn,read_goal_arbitrations,actor(user),instance,**kwargs)


def by_kind(dsn,user,instance):
    return {entry.conflict_kind:entry for entry in projection(dsn,user,instance).entries}


def test_preference_shape_never_turns_outcome_or_deadline_into_permission():
    fields=dict(instance_id=uuid4(),expected_generation=1,idempotency_key="test",
        conversation_id=uuid4(),evidence_turn_id=uuid4(),evidence_quote="Review this.",
        goal_id=uuid4(),other_goal_id=uuid4(),expected_goal_version=1,
        expected_other_goal_version=1,expected_revision=0)
    for kind in ("OUTCOME","DEADLINE","AUTHORIZATION"):
        with pytest.raises(ValidationError):
            SetGoalArbitrationCommand(**fields,conflict_kind=kind,
                decision="PREFER",preferred_goal_id=fields["goal_id"])
    with pytest.raises(ValidationError):
        SetGoalArbitrationCommand(**fields,conflict_kind="RESOURCE",
            decision="PREFER",preferred_goal_id=uuid4())
    with pytest.raises(ValidationError):
        SetGoalArbitrationCommand(**fields,conflict_kind="RESOURCE",decision="RESOLVED")
    with pytest.raises(ValidationError):
        SetGoalArbitrationCommand(**fields,conflict_kind="RESOURCE",decision="REVIEW_REQUIRED",
            expires_at=datetime.now(timezone.utc))
    with pytest.raises(ValidationError):
        SetGoalArbitrationCommand(**fields,conflict_kind="RESOURCE",decision="PREFER",
            preferred_goal_id=fields["goal_id"],expires_at=datetime.now())


def test_preference_is_versioned_scoped_and_never_mutates_goals_or_tasks(dsn):
    user,instance,conv,(a,b,c)=setup(dsn,3)
    task_a,_,_=make_task(dsn,user,instance,conv,a,1)
    task_b,_,_=make_task(dsn,user,instance,conv,b,1)
    task_c,_,_=make_task(dsn,user,instance,conv,c,1)
    before=call(dsn,list_goals,actor(user),instance)
    tasks_before={gid:call(dsn,list_tasks,actor(user),instance,gid) for gid in (a,b,c)}
    cmd=arbitration_command(dsn,user,instance,conv,b,a,decision="PREFER",preferred=b)
    with pytest.raises(PermissionDenied):
        call(dsn,set_goal_arbitration,actor(user),cmd)
    approved=authorize(dsn,user,instance,cmd)
    result=call(dsn,set_goal_arbitration,actor(user),approved)
    assert result.action=="GOAL_ARBITRATION_RECORDED"
    assert call(dsn,set_goal_arbitration,actor(user),approved).replayed
    with pytest.raises(IdempotencyConflict):
        call(dsn,set_goal_arbitration,actor(user),approved.model_copy(update={"preferred_goal_id":a}))
    first,=projection(dsn,user,instance).entries
    assert (first.goal_id,first.other_goal_id)==tuple(sorted((a,b)))
    assert (first.state,first.preferred_goal_id,first.revision)==("PREFERENCE_CURRENT",b,1)
    assert not first.exclusive and not first.dispatch_authorized and not first.clarification_required
    with pytest.raises(VersionConflict,match="revision changed"):
        record(dsn,user,instance,arbitration_command(dsn,user,instance,conv,a,b,
            decision="PREFER",preferred=a))
    updated=record(dsn,user,instance,arbitration_command(dsn,user,instance,conv,a,b,
        decision="PREFER",preferred=a,revision=1))
    assert updated.entity_id==result.entity_id
    assert by_kind(dsn,user,instance)["RESOURCE"].preferred_goal_id==a
    assert call(dsn,list_goals,actor(user),instance)==before
    assert {gid:call(dsn,list_tasks,actor(user),instance,gid) for gid in (a,b,c)}==tasks_before
    with psycopg.connect(dsn,autocommit=True) as conn:
        events=conn.execute(
            """SELECT payload FROM events WHERE user_id=%s AND instance_id=%s
               AND event_type='goal.arbitration.recorded.v1' ORDER BY stream_sequence""",
            (user,instance)).fetchall()
        assert [e[0]["revision"] for e in events]==[1,2]
        assert all(not e[0]["dispatch_authorized"] and not e[0]["exclusive"] for e in events)
        assert events[1][0]["previous_event_id"]==str(result.event_id)
        assert conn.execute("SELECT count(*) FROM operations WHERE user_id=%s",(user,)).fetchone()==(0,)
        with pytest.raises(psycopg.Error):
            conn.execute("DELETE FROM goal_arbitrations WHERE arbitration_id=%s",(result.entity_id,))
    with pytest.raises(PermissionDenied):
        projection(dsn,uuid4(),instance)


@pytest.mark.parametrize("kind",["OUTCOME","DEADLINE","AUTHORIZATION"])
def test_incompatible_outcomes_and_other_conflicts_require_explicit_resolution(dsn,kind):
    user,instance,conv,(a,b)=setup(dsn,2)
    record(dsn,user,instance,arbitration_command(dsn,user,instance,conv,a,b,
        decision="PREFER",preferred=a))
    before=call(dsn,list_goals,actor(user),instance)
    conflict=record(dsn,user,instance,arbitration_command(dsn,user,instance,conv,b,a,kind=kind))
    rows=by_kind(dsn,user,instance)
    assert rows[kind].state=="REVIEW_REQUIRED" and rows[kind].clarification_required
    assert rows["RESOURCE"].state=="CONFLICT_REVIEW" and rows["RESOURCE"].preferred_goal_id is None
    resolved=record(dsn,user,instance,arbitration_command(dsn,user,instance,conv,a,b,
        kind=kind,decision="RESOLVED",revision=1))
    assert resolved.entity_id==conflict.entity_id
    rows=by_kind(dsn,user,instance)
    assert rows[kind].state=="RESOLVED" and rows["RESOURCE"].state=="PREFERENCE_CURRENT"
    assert call(dsn,list_goals,actor(user),instance)==before
    limited=projection(dsn,user,instance,resolved_limit=0)
    assert limited.truncated and len(limited.entries)==1


def test_task_deadline_in_descendant_suspends_preference_not_work(dsn):
    user,instance,conv,(a,b)=setup(dsn,2)
    child=create_root(dsn,user,instance,conv,"time-sensitive work",parent=b,parent_version=1)
    task,_,_=make_task(dsn,user,instance,conv,child,1)
    record(dsn,user,instance,arbitration_command(dsn,user,instance,conv,a,b,
        decision="PREFER",preferred=a))
    assert by_kind(dsn,user,instance)["RESOURCE"].state=="PREFERENCE_CURRENT"
    timed=priority(dsn,user,instance,conv,task,1,"SET_DEADLINE",
        deadline=datetime.now(timezone.utc)+timedelta(days=1))
    view=by_kind(dsn,user,instance)["RESOURCE"]
    assert view.state=="DEADLINE_REVIEW" and view.clarification_required
    assert view.preferred_goal_id is None and not view.exclusive
    assert call(dsn,list_tasks,actor(user),instance,child)[0].actionable
    priority(dsn,user,instance,conv,task,timed.version,"CLEAR_DEADLINE")
    assert by_kind(dsn,user,instance)["RESOURCE"].state=="PREFERENCE_CURRENT"


def test_current_source_withdrawal_does_not_restore_previous_preference(dsn):
    user,instance,conv,(a,b)=setup(dsn,2)
    record(dsn,user,instance,arbitration_command(dsn,user,instance,conv,a,b,
        decision="PREFER",preferred=a))
    latest=arbitration_command(dsn,user,instance,conv,a,b,decision="PREFER",preferred=b,revision=1)
    committed=record(dsn,user,instance,latest)
    saved=link_memory(dsn,user,instance,conv,latest.evidence_turn_id)
    invalidate(dsn,user,instance,saved,"EXPIRE")
    row,=projection(dsn,user,instance).entries
    assert row.event_id==committed.event_id and row.revision==2
    assert row.state=="REASSESSMENT_REQUIRED" and row.preferred_goal_id is None
    assert row.clarification_required and not row.dispatch_authorized


def test_cycle_race_cannot_admit_both_contradictory_preferences(dsn):
    user,instance,conv,(a,b,c)=setup(dsn,3)
    record(dsn,user,instance,arbitration_command(dsn,user,instance,conv,a,b,
        decision="PREFER",preferred=a))
    commands=[authorize(dsn,user,instance,arbitration_command(dsn,user,instance,conv,x,y,
        decision="PREFER",preferred=x)) for x,y in [(b,c),(c,a)]]
    def submit(cmd):
        try:
            return call(dsn,set_goal_arbitration,actor(user),cmd)
        except VersionConflict as exc:
            assert "cycle" in str(exc)
            return None
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(submit,commands))
    assert sum(r is not None for r in results)==1
    assert len(projection(dsn,user,instance).entries)==2


def test_root_boundary_and_stale_goal_versions(dsn):
    user,instance,conv,(a,b)=setup(dsn,2)
    stale=arbitration_command(dsn,user,instance,conv,a,b,decision="PREFER",preferred=a)
    child=create_root(dsn,user,instance,conv,"child",parent=a,parent_version=1)
    with pytest.raises(VersionConflict,match="goal version changed"):
        record(dsn,user,instance,stale)
    with pytest.raises(VersionConflict,match="root Goals"):
        record(dsn,user,instance,arbitration_command(dsn,user,instance,conv,child,b,
            decision="PREFER",preferred=child))
    assert projection(dsn,user,instance).entries==()


def test_explicit_expiry_and_retired_preference(dsn):
    user,instance,conv,(a,b)=setup(dsn,2)
    expired=arbitration_command(dsn,user,instance,conv,a,b,decision="PREFER",preferred=a,
        expires_at=datetime.now(timezone.utc)-timedelta(days=1))
    with pytest.raises(VersionConflict,match="expiry must be in the future"):
        record(dsn,user,instance,expired)
    # Use the authoritative database clock, not a process-local clock.
    with psycopg.connect(dsn,autocommit=True) as conn:
        until=conn.execute("SELECT clock_timestamp()+interval '4 seconds'").fetchone()[0]
    record(dsn,user,instance,arbitration_command(dsn,user,instance,conv,a,b,
        decision="PREFER",preferred=a,expires_at=until))
    stop=monotonic()+6
    while True:
        row,=projection(dsn,user,instance).entries
        if row.state=="EXPIRED":
            break
        assert monotonic()<stop
        sleep(0.1)
    assert row.preferred_goal_id is None and not row.dispatch_authorized


def test_completion_reopening_does_not_reactivate_old_preference(dsn):
    from persona_agent.goal_lifecycle import reopen_achieved_goal
    user,instance,conv,(a,b)=setup(dsn,2)
    record(dsn,user,instance,arbitration_command(dsn,user,instance,conv,a,b,
        decision="PREFER",preferred=a))
    _,_,closed=achieved(dsn,user,instance,conv,a)
    assert by_kind(dsn,user,instance)["RESOURCE"].state=="INACTIVE"
    reopen=lifecycle_command(dsn,user,instance,conv,a,closed.goal_version,"reopen",
        closure_id=closed.entity_id,reason="New evidence requires a further attempt.")
    call(dsn,reopen_achieved_goal,actor(user),authorize(dsn,user,instance,reopen))
    assert by_kind(dsn,user,instance)["RESOURCE"].state=="INACTIVE"
    record(dsn,user,instance,arbitration_command(dsn,user,instance,conv,a,b,
        decision="PREFER",preferred=a,revision=1))
    assert by_kind(dsn,user,instance)["RESOURCE"].state=="PREFERENCE_CURRENT"


def test_late_arbitration_source_withdrawal_rolls_back_owner_and_receipt(dsn,monkeypatch):
    import persona_agent.goal_arbitration as owner
    user,instance,conv,(a,b)=setup(dsn,2)
    cmd=arbitration_command(dsn,user,instance,conv,a,b,decision="PREFER",preferred=a)
    approved=authorize(dsn,user,instance,cmd)
    saved=link_memory(dsn,user,instance,conv,cmd.evidence_turn_id)
    original=owner.lock_scope
    def expire_then_lock(cur,uid,iid):
        invalidate(dsn,user,instance,saved,"EXPIRE")
        return original(cur,uid,iid)
    monkeypatch.setattr(owner,"lock_scope",expire_then_lock)
    with pytest.raises(VersionConflict,match="source evidence requires reassessment"):
        call(dsn,set_goal_arbitration,actor(user),approved)
    with psycopg.connect(dsn,autocommit=True) as conn:
        for table,extra in [
            ("goal_arbitrations",""),
            ("command_receipts"," AND command_type='goal.arbitration.set.v1'"),
            ("events"," AND event_type='goal.arbitration.recorded.v1'"),
        ]:
            assert conn.execute("SELECT count(*) FROM "+table+
                " WHERE user_id=%s AND instance_id=%s"+extra,(user,instance)).fetchone()==(0,)


@pytest.mark.parametrize("kind",["OUTCOME","DEADLINE","AUTHORIZATION"])
@pytest.mark.parametrize("withdrawal",["source","approval"])
def test_resolved_conflict_revalidation_is_independent_of_history_page(dsn,kind,withdrawal):
    from psycopg.rows import dict_row
    from persona_agent.goal_arbitration import background_resource_preferences
    user,instance,conv,(a,b,c,d)=setup(dsn,4)
    record(dsn,user,instance,arbitration_command(dsn,user,instance,conv,a,b,
        decision="PREFER",preferred=b))
    record(dsn,user,instance,arbitration_command(dsn,user,instance,conv,c,d,
        decision="PREFER",preferred=d))
    record(dsn,user,instance,arbitration_command(dsn,user,instance,conv,a,b,kind=kind))
    resolution=authorize(dsn,user,instance,arbitration_command(dsn,user,instance,conv,a,b,
        kind=kind,decision="RESOLVED",revision=1))
    result=call(dsn,set_goal_arbitration,actor(user),resolution)
    def advisory():
        with psycopg.connect(dsn,row_factory=dict_row) as conn:
            with conn.transaction(),conn.cursor() as cur:
                return background_resource_preferences(cur,user,instance)
    def resource(page):
        return next(v for v in page.entries
                    if v.conflict_kind=="RESOURCE" and {v.goal_id,v.other_goal_id}=={a,b})
    assert resource(projection(dsn,user,instance,resolved_limit=0)).state=="PREFERENCE_CURRENT"
    preferred,other=advisory()
    assert set(zip(preferred,other))=={(b,a),(d,c)}
    turn_id=resolution.evidence_turn_id if withdrawal=="source" else resolution.approval_turn_id
    saved=link_memory(dsn,user,instance,conv,turn_id)
    invalidate(dsn,user,instance,saved,"EXPIRE" if withdrawal=="source" else "CORRECT")
    before=call(dsn,list_goals,actor(user),instance)
    page=projection(dsn,user,instance,resolved_limit=0)
    assert page.truncated and len(page.entries)==2
    assert resource(page).state=="CONFLICT_REVIEW"
    assert resource(page).clarification_required and resource(page).preferred_goal_id is None
    full=projection(dsn,user,instance)
    stale=next(v for v in full.entries if v.arbitration_id==result.entity_id)
    assert stale.recorded_decision=="RESOLVED" and stale.revision==2
    assert stale.event_id==result.event_id and stale.state=="REASSESSMENT_REQUIRED"
    assert stale.clarification_required and not stale.dispatch_authorized
    preferred,other=advisory()
    assert list(zip(preferred,other))==[(d,c)]
    assert call(dsn,list_goals,actor(user),instance)==before
    record(dsn,user,instance,arbitration_command(dsn,user,instance,conv,a,b,
        kind=kind,decision="RESOLVED",revision=2))
    assert resource(projection(dsn,user,instance,resolved_limit=0)).state=="PREFERENCE_CURRENT"
    preferred,other=advisory()
    assert set(zip(preferred,other))=={(b,a),(d,c)}
