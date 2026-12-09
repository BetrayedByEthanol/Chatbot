"""F10.3: durable exact closed-cycle review through the existing Goal owner.

Historical fixtures use real approval/report commands and a scoped test
calendar clock, with explicit synthetic timestamp placement in a past
cycle. No invented confirmation rows, simulated independent verification,
or weakening of the production closed-window constraint.
"""
from datetime import timedelta,timezone
from zoneinfo import ZoneInfo
from uuid import uuid4

import pytest
psycopg=pytest.importorskip("psycopg")

from persona_agent import task_state
from persona_agent.goal_contracts import (
    GoalOutcomeWindow,ReadGoalOutcome,ReviewRecurringGoalOutcomeCommand,
)
from persona_agent.goal_cycle_contracts import cycle_instants
from persona_agent.goal_recurring_assessment import read_recurring_outcome_candidate
from persona_agent.goal_outcome import read_goal_outcome,review_goal_outcome
from persona_agent.runtime import PermissionDenied,VersionConflict
from test_mvp06c_goal_cycles import helpers,_date_bounded_root,local_goal,plan,command_for,create
from test_phase3_tasks import report_done,confirm_done,correction_command
from test_phase3_goals import authorize,turn,outcome_report
from workflow_evidence_helpers import link_memory,invalidate


def daily(dsn,calendar,count):
    actor,call,seed,_,_=helpers()
    user,instance,_=seed(dsn)
    conv=uuid4()
    if calendar=="Europe/Berlin":
        goal=local_goal(dsn,user,instance,conv,count=count)
    else:
        goal=_date_bounded_root(dsn,user,instance,conv,outcome=f"Complete {count} walks per day",
            criterion=f"Complete at least {count} walks per day",dates={})
    return user,instance,conv,goal


def candidate(dsn,user,request):
    actor,call,_,_,_=helpers()
    return call(dsn,read_recurring_outcome_candidate,actor(user),request)


def read(dsn,user,request):
    actor,call,_,_,_=helpers()
    return call(dsn,read_goal_outcome,actor(user),request)


def review_command(dsn,user,instance,conv,cand,**changes):
    source=turn(dsn,user,instance,conv,"Review the exact recurring count for this closed cycle.")
    fields=dict(instance_id=instance,expected_generation=1,idempotency_key=uuid4().hex,
        conversation_id=conv,evidence_turn_id=source.turn_id,
        evidence_quote="Review the exact recurring count for this closed cycle.",
        goal_id=cand.goal_id,expected_goal_version=cand.goal_version,window=cand.window,
        disposition=cand.snapshot.disposition,snapshot_sha256=cand.snapshot_sha256,
        report_ids=cand.snapshot.direct_report_ids,
        expected_previous_assessment_id=cand.previous_assessment_id)
    fields.update(changes)
    return ReviewRecurringGoalOutcomeCommand(**fields)


def accept(dsn,user,cmd):
    actor,call,_,_,_=helpers()
    return call(dsn,review_goal_outcome,actor(user),cmd)


def past_cycle(dsn,monkeypatch,calendar,*,target=1,states=("confirmed",)):
    user,instance,conv,goal=daily(dsn,calendar,target)
    with psycopg.connect(dsn,autocommit=True) as conn:
        now=conn.execute("SELECT clock_timestamp()").fetchone()[0]
        day=now.astimezone(ZoneInfo(calendar)).date()-timedelta(days=2)
        left,right=cycle_instants(day,day+timedelta(days=1),calendar)
        # Test-only time placement; all authority and evidence IDs come
        # from real owner commands. First observed cycle is partial.
        conn.execute("UPDATE goal_records SET created_at=%s WHERE goal_id=%s",
                     (left+timedelta(hours=1),goal))
    request=ReadGoalOutcome(instance_id=instance,goal_id=goal,
        window=GoalOutcomeWindow(start_at=left,end_at=right))
    slots=[]
    with monkeypatch.context() as patch:
        patch.setattr(task_state,"_task_clock",lambda cur:left+timedelta(hours=6))
        for i,state in enumerate(states):
            projected=plan(dsn,user,instance,goal,window_start=day)
            cmd=command_for(dsn,user,instance,conv,projected.next_task)
            create(dsn,user,cmd)
            with psycopg.connect(dsn,autocommit=True) as conn:
                conn.execute("UPDATE goal_tasks SET created_at=%s WHERE task_id=%s",
                    (left+timedelta(hours=2+i),cmd.task_id))
            report=confirmation=None
            if state!="planned":
                report=report_done(dsn,user,instance,conv,cmd.task_id,1)
                with psycopg.connect(dsn,autocommit=True) as conn:
                    conn.execute(
                        """UPDATE conversation_turns SET created_at=%s WHERE turn_id=
                           (SELECT source_turn_id FROM task_outcome_reports WHERE report_id=%s)""",
                        (left+timedelta(hours=4+i),report.report_id))
                if state=="confirmed":
                    confirmation=confirm_done(dsn,user,instance,conv,cmd.task_id,
                                               report.version,report.report_id)
            slots.append((cmd,report,confirmation))
    return user,instance,conv,goal,request,slots


@pytest.mark.parametrize("calendar",["UTC","Europe/Berlin"])
def test_closed_cycle_review_pins_exact_evidence_and_preserves_next_cycle(dsn,monkeypatch,calendar):
    user,instance,conv,goal,request,slots=past_cycle(dsn,monkeypatch,calendar)
    cand=candidate(dsn,user,request)
    assert cand.state=="REVIEWABLE" and cand.previous_assessment_id is None
    metric=cand.snapshot
    assert metric.partial_initial_cycle and metric.calendar_timezone==calendar
    assert (metric.reported_count,metric.confirmed_count,metric.independently_verified_count)==(1,1,0)
    assert metric.disposition=="MET" and cand.snapshot_sha256==metric.digest()
    cmd,report,confirmation=slots[0]
    pin=metric.occurrences[0]
    assert (pin.task_id,pin.report_id,pin.confirmation_id)==(
        cmd.task_id,report.report_id,confirmation.confirmation_id)
    assert read(dsn,user,request).state=="NO_ASSESSMENT"
    proposal=review_command(dsn,user,instance,conv,cand)
    with pytest.raises(PermissionDenied):
        accept(dsn,user,proposal)
    approved=authorize(dsn,user,instance,proposal)
    result=accept(dsn,user,approved)
    assert accept(dsn,user,approved).replayed
    saved=read(dsn,user,request)
    assert saved.assessment_id==result.entity_id and saved.state=="CURRENT"
    assert saved.goal_status=="ACTIVE" and saved.disposition=="MET"
    assert saved.epistemic_status=="USER_CONFIRMED" and not saved.dispatch_authorized
    assert saved.recurring_metric==metric and saved.recurring_metric_sha256==metric.digest()
    from test_p35_f2a_developer_cli import credential
    from test_p35_f1_inspection import snapshot
    from persona_agent.subsystem_inspection import inspect_goal_status
    token=credential(dsn,user,instance)
    before=snapshot(dsn,user)
    diagnostic=helpers()[1](dsn,inspect_goal_status,token.token,instance,goal)
    assert not diagnostic["effective_achievement"]
    assert diagnostic["latest_effective_assessment"]["assessment_id"]==saved.assessment_id
    assert diagnostic["latest_effective_assessment"]["state"]==saved.state
    assert diagnostic["latest_effective_assessment"]["disposition"]==saved.disposition
    assert snapshot(dsn,user)==before
    assert saved.recurring_metric_recorded_at>=request.window.end_at
    assert not saved.goal_completion_changed and saved.agent_completion is None
    assert candidate(dsn,user,request).snapshot_sha256==cand.snapshot_sha256
    current=plan(dsn,user,instance,goal)
    assert current.decision=="PROPOSE_ONE_TASK" and current.next_task.ordinal==1
    create(dsn,user,command_for(dsn,user,instance,conv,current.next_task))
    assert read(dsn,user,request).recurring_metric==metric
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute(
            """SELECT basis,disposition,recurring_metric_sha256,previous_assessment_id
               FROM goal_outcome_assessments WHERE assessment_id=%s""",
            (result.entity_id,)).fetchone()==("RECURRING_USER_COUNT","MET",metric.digest(),None)
        assert conn.execute("SELECT count(*) FROM operations WHERE user_id=%s",(user,)).fetchone()==(0,)
        assert conn.execute("SELECT count(*) FROM goal_outcome_assessments WHERE goal_id=%s",(goal,)).fetchone()==(1,)


@pytest.mark.parametrize("states,reported,confirmed",[
    ((),0,0),(("planned",),0,0),(("reported",),1,0),(("confirmed",),1,1),
])
def test_incomplete_cycle_is_unknown_never_inferred_failure_or_met(dsn,monkeypatch,states,reported,confirmed):
    user,instance,conv,goal,request,_=past_cycle(dsn,monkeypatch,"UTC",target=2,states=states)
    cand=candidate(dsn,user,request)
    assert cand.state=="REVIEWABLE" and cand.snapshot.disposition=="UNKNOWN"
    assert (cand.snapshot.reported_count,cand.snapshot.confirmed_count)==(reported,confirmed)
    forged=review_command(dsn,user,instance,conv,cand,disposition="MET")
    with pytest.raises(VersionConflict,match="recurring metric evidence"):
        accept(dsn,user,authorize(dsn,user,instance,forged))
    real=authorize(dsn,user,instance,review_command(dsn,user,instance,conv,cand))
    accept(dsn,user,real)
    saved=read(dsn,user,request)
    assert saved.state=="CURRENT" and saved.disposition=="UNKNOWN"
    assert saved.epistemic_status=="UNKNOWN" and saved.recurring_metric==cand.snapshot
    assert saved.goal_status=="ACTIVE"


@pytest.mark.parametrize("change",["correction","withdrawal","direct_report","review_source"])
def test_affected_assessment_stales_without_fallback_and_exact_supersession(dsn,monkeypatch,change):
    actor,call,_,_,_=helpers()
    user,instance,conv,goal,request,slots=past_cycle(dsn,monkeypatch,"UTC")
    cand=candidate(dsn,user,request)
    approved=authorize(dsn,user,instance,review_command(dsn,user,instance,conv,cand))
    accepted=accept(dsn,user,approved)
    cmd,report,confirmation=slots[0]
    if change=="correction":
        correction=correction_command(dsn,user,instance,conv,cmd.task_id,confirmation.version,
                                      confirmation_id=confirmation.confirmation_id)
        call(dsn,task_state.correct_task_outcome,actor(user),correction)
    elif change=="withdrawal":
        with psycopg.connect(dsn,autocommit=True) as conn:
            source=conn.execute("SELECT source_turn_id FROM task_outcome_reports WHERE report_id=%s",
                                (report.report_id,)).fetchone()[0]
        invalidate(dsn,user,instance,link_memory(dsn,user,instance,conv,source),"EXPIRE")
    elif change=="direct_report":
        newer,_=outcome_report(dsn,user,instance,conv,goal,accepted.goal_version,
            "The previous count did not describe all of my walks correctly.","OBSTACLE")
        with psycopg.connect(dsn,autocommit=True) as conn:
            conn.execute("UPDATE conversation_turns SET created_at=%s WHERE turn_id=%s",
                         (request.window.start_at+timedelta(hours=8),newer.evidence_turn_id))
    else:
        invalidate(dsn,user,instance,link_memory(dsn,user,instance,conv,approved.approval_turn_id),"EXPIRE")
    stale=read(dsn,user,request)
    assert stale.assessment_id==accepted.entity_id and stale.recorded_disposition=="MET"
    assert stale.state=="REQUIRES_REASSESSMENT" and stale.disposition=="UNKNOWN"
    assert stale.recurring_metric is None and not stale.report_ids
    from test_p35_f2a_developer_cli import credential
    from persona_agent.subsystem_inspection import inspect_goal_status
    token=credential(dsn,user,instance)
    diagnostic=call(dsn,inspect_goal_status,token.token,instance,goal)
    assert diagnostic["latest_effective_assessment"]["state"]==stale.state
    assert diagnostic["latest_effective_assessment"]["disposition"]==stale.disposition
    assert diagnostic["latest_effective_assessment"]["recorded_disposition"]=="MET"
    refreshed=candidate(dsn,user,request)
    assert refreshed.previous_assessment_id==accepted.entity_id
    assert refreshed.snapshot.disposition==("MET" if change=="review_source" else "UNKNOWN")
    if change=="direct_report":
        assert refreshed.snapshot.direct_report_ids==(newer.evidence_id,)
        assert refreshed.snapshot.confirmed_count==1
    wrong=review_command(dsn,user,instance,conv,refreshed,expected_previous_assessment_id=None)
    with pytest.raises(VersionConflict,match="supersede"):
        accept(dsn,user,authorize(dsn,user,instance,wrong))
    replacement=accept(dsn,user,authorize(dsn,user,instance,
        review_command(dsn,user,instance,conv,refreshed)))
    current=read(dsn,user,request)
    assert current.state=="CURRENT" and current.assessment_id==replacement.entity_id
    assert current.recurring_metric==refreshed.snapshot
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute(
            "SELECT previous_assessment_id FROM goal_outcome_assessments WHERE assessment_id=%s",
            (replacement.entity_id,)).fetchone()==(accepted.entity_id,)
        assert conn.execute(
            "SELECT disposition FROM goal_outcome_assessments WHERE assessment_id=%s",
            (accepted.entity_id,)).fetchone()==("MET",)


def test_open_and_noncanonical_cycles_cannot_be_reviewed(dsn):
    user,instance,conv,goal=daily(dsn,"UTC",1)
    current=plan(dsn,user,instance,goal)
    request=ReadGoalOutcome(instance_id=instance,goal_id=goal,window=GoalOutcomeWindow(
        start_at=current.window_start_at,end_at=current.window_end_at))
    cand=candidate(dsn,user,request)
    assert cand.state=="OPEN" and cand.snapshot.disposition=="UNKNOWN"
    with pytest.raises(VersionConflict,match="closed cycle"):
        accept(dsn,user,authorize(dsn,user,instance,review_command(dsn,user,instance,conv,cand)))
    wrong=request.model_copy(update={"window":GoalOutcomeWindow(
        start_at=current.window_start_at+timedelta(minutes=1),end_at=current.window_end_at)})
    unavailable=candidate(dsn,user,wrong)
    assert unavailable.state=="UNAVAILABLE" and unavailable.reason=="NONCANONICAL_WINDOW"
    assert unavailable.snapshot is None and unavailable.snapshot_sha256 is None


def test_late_withdrawal_rolls_back_assessment_and_goal_version(dsn,monkeypatch):
    import persona_agent.goal_outcome as owner
    user,instance,conv,goal,request,slots=past_cycle(dsn,monkeypatch,"UTC")
    cand=candidate(dsn,user,request)
    cmd,_,_=slots[0]
    saved=link_memory(dsn,user,instance,conv,cmd.approval_turn_id)
    approved=authorize(dsn,user,instance,review_command(dsn,user,instance,conv,cand))
    real_lock=owner.lock_scope
    def race(cur,uid,iid):
        invalidate(dsn,user,instance,saved,"EXPIRE")
        return real_lock(cur,uid,iid)
    with monkeypatch.context() as patch:
        patch.setattr(owner,"lock_scope",race)
        with pytest.raises(VersionConflict,match="recurring metric evidence"):
            accept(dsn,user,approved)
    assert read(dsn,user,request).state=="NO_ASSESSMENT"
    after=candidate(dsn,user,request)
    assert after.goal_version==cand.goal_version and after.snapshot.confirmed_count==0
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT count(*) FROM goal_outcome_assessments WHERE goal_id=%s",(goal,)).fetchone()==(0,)
        assert conn.execute(
            "SELECT count(*) FROM command_receipts WHERE user_id=%s AND instance_id=%s AND idempotency_key=%s",
            (user,instance,approved.idempotency_key)).fetchone()==(0,)
        assert conn.execute(
            "SELECT count(*) FROM events WHERE user_id=%s AND instance_id=%s AND event_type='goal.outcome.reviewed.v1'",
            (user,instance)).fetchone()==(0,)


def test_same_window_competing_reviews_require_current_head_and_version(dsn,monkeypatch):
    user,instance,conv,goal,request,_=past_cycle(dsn,monkeypatch,"UTC")
    cand=candidate(dsn,user,request)
    commands=[authorize(dsn,user,instance,review_command(dsn,user,instance,conv,cand))
              for _ in range(2)]
    from concurrent.futures import ThreadPoolExecutor
    def submit(cmd):
        try:
            return accept(dsn,user,cmd)
        except VersionConflict:
            return None
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(submit,commands))
    winner,=[x for x in results if x is not None]
    assert read(dsn,user,request).assessment_id==winner.entity_id
    assert candidate(dsn,user,request).previous_assessment_id==winner.entity_id


def test_legacy_direct_report_review_is_not_relabelled_as_metric(dsn,monkeypatch):
    from test_phase3_goals import outcome_review
    user,instance,conv,goal,request,_=past_cycle(dsn,monkeypatch,"UTC")
    # Use the ordinary outcome window, not a recurring canonical interval.
    with psycopg.connect(dsn,autocommit=True) as conn:
        start=conn.execute("SELECT created_at FROM goal_records WHERE goal_id=%s",(goal,)).fetchone()[0]
    current=plan(dsn,user,instance,goal)
    report,res=outcome_report(dsn,user,instance,conv,goal,current.goal_version,
        "I made some progress.","PROGRESS")
    with psycopg.connect(dsn,autocommit=True) as conn:
        end=conn.execute("SELECT clock_timestamp()").fetchone()[0]
    ordinary=GoalOutcomeWindow(start_at=start,end_at=end)
    legacy=outcome_review(dsn,user,instance,conv,goal,res.goal_version,ordinary,
                          report_ids=(report.evidence_id,))
    accept(dsn,user,authorize(dsn,user,instance,legacy))
    direct=read(dsn,user,request.model_copy(update={"window":ordinary}))
    assert direct.state=="CURRENT" and direct.recurring_metric is None
    assert "recurring_metric" not in direct.model_dump()
    assert candidate(dsn,user,request).previous_assessment_id is None


def test_metric_basis_flows_into_strategy_and_learning_without_automatic_effectiveness(dsn,monkeypatch):
    from persona_agent.goal_learning import read_goal_learning
    from persona_agent.strategy_effectiveness import read_strategy_effectiveness
    from test_strategy_effectiveness import _candidate,_selection,_review,_accept
    actor,call,_,_,_=helpers()
    user,instance,conv,goal,request,slots=past_cycle(dsn,monkeypatch,"UTC")
    sid,_=_candidate(dsn,user,instance,conv,goal,"Plan regular walks")
    selection,_=_selection(dsn,user,instance,conv,goal,sid)
    with psycopg.connect(dsn,autocommit=True) as conn:
        # Same explicit synthetic clock fixture as past_cycle: a selected
        # strategy already existed before the measured full cycle. Real
        # selection and source identities are unchanged.
        before=request.window.start_at-timedelta(hours=2)
        conn.execute("UPDATE goal_records SET created_at=%s WHERE goal_id=%s",
                     (before-timedelta(hours=1),goal))
        conn.execute("UPDATE goal_strategy_selections SET recorded_at=%s WHERE selection_id=%s",
                     (before,selection))
    cand=candidate(dsn,user,request)
    assert not cand.snapshot.partial_initial_cycle
    result=accept(dsn,user,authorize(dsn,user,instance,review_command(dsn,user,instance,conv,cand)))
    initial=call(dsn,read_goal_learning,actor(user),instance,goal).snapshot
    observation,=initial.outcome_observations
    assert observation.assessment_id==result.entity_id and observation.state=="CURRENT"
    assert observation.basis=="RECURRING_USER_COUNT" and observation.disposition=="MET"
    assert observation.strategy_review_id is None and not initial.strategy_reviews
    assert initial.recommendation=="COLLECT_EVIDENCE"
    feedback=_review(dsn,user,instance,conv,goal,sid,selection,request.window,result.entity_id)
    reviewed=_accept(dsn,user,instance,feedback)
    view=call(dsn,read_strategy_effectiveness,actor(user),instance,goal)
    item,=view.reviews
    assert item.review_id==reviewed.entity_id and item.state=="CURRENT"
    assert item.outcome_basis=="RECURRING_USER_COUNT" and item.outcome=="MET"
    assert not item.independently_verified_effectiveness
    saved=call(dsn,read_goal_learning,actor(user),instance,goal).snapshot
    assert saved.outcome_observations[0].strategy_review_id==reviewed.entity_id
    cmd,_,_=slots[0]
    invalidate(dsn,user,instance,link_memory(dsn,user,instance,conv,cmd.approval_turn_id),"EXPIRE")
    stale=call(dsn,read_strategy_effectiveness,actor(user),instance,goal)
    assert stale.reviews[0].state=="REQUIRES_REASSESSMENT"
    assert stale.reviews[0].outcome=="UNKNOWN" and stale.selected_strategy_id==sid
    learned=call(dsn,read_goal_learning,actor(user),instance,goal).snapshot
    assert learned.outcome_observations[0].state=="REQUIRES_REASSESSMENT"
    assert learned.outcome_observations[0].disposition=="UNKNOWN"
    assert learned.recommendation=="REASSESS_EVIDENCE"
