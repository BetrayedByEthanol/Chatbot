"""P3-F3.1: actual owner approvals, outcome evidence and review history."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from uuid import uuid4

import pytest
psycopg=pytest.importorskip("psycopg")
from pydantic import ValidationError

from persona_agent.goal_contracts import (
    GoalAgentCompletionPin,GoalOutcomeWindow,ReviewStrategyEffectivenessCommand,
    ProposeGoalStrategyCommand,SelectGoalStrategyCommand,SetGoalStatusCommand,
)
from persona_agent.goal_state import list_goals,propose_goal_strategy,set_goal_status
from persona_agent.goal_outcome import review_goal_outcome
from persona_agent.strategy_effectiveness import (
    next_strategy_review,read_strategy_effectiveness,review_strategy_effectiveness,
)
from persona_agent.runtime import PermissionDenied,VersionConflict,IdempotencyConflict
from test_phase3_goals import (
    actor,authorize,call,choose,outcome_report,outcome_review,seed,strategy,turn,
)
from test_goal_dependency_readiness import create_root,version
from workflow_evidence_helpers import link_memory,invalidate


def _selection(dsn,user,instance,conv,goal,sid):
    source=turn(dsn,user,instance,conv,"Select this approach for the agreed goal.")
    command=SelectGoalStrategyCommand(instance_id=instance,expected_generation=1,
        idempotency_key=uuid4().hex,conversation_id=conv,evidence_turn_id=source.turn_id,
        evidence_quote="Select this approach for the agreed goal.",
        goal_id=goal,strategy_id=sid,expected_goal_version=version(dsn,user,instance,goal))
    chosen=choose(dsn,user,instance,command)
    with psycopg.connect(dsn,autocommit=True) as conn:
        return conn.execute(
            """SELECT selection_id,recorded_at FROM goal_strategy_selections
               WHERE goal_id=%s AND event_id=%s""",(goal,chosen.event_id)).fetchone()


def _candidate(dsn,user,instance,conv,goal,title):
    source=turn(dsn,user,instance,conv,"Try planning meals on Sundays.")
    sid,_=strategy(dsn,user,instance,conv,source,goal,title)
    return sid,source


def _setup(dsn):
    user,instance,_=seed(dsn)
    conv=uuid4()
    goal=create_root(dsn,user,instance,conv,"prepare balanced meals")
    first,_=_candidate(dsn,user,instance,conv,goal,"Weekend preparation")
    second,second_source=_candidate(dsn,user,instance,conv,goal,"Daily planning")
    selection,start=_selection(dsn,user,instance,conv,goal,first)
    return user,instance,conv,goal,first,second,selection,start,second_source


def _window(dsn,start):
    with psycopg.connect(dsn,autocommit=True) as conn:
        end=conn.execute("SELECT clock_timestamp()").fetchone()[0]
    return GoalOutcomeWindow(start_at=start,end_at=end)


def _outcome(dsn,user,instance,conv,goal,start,*,disposition="MET",window=None,previous=None):
    if window is None:
        report_ids=()
        if disposition!="UNKNOWN":
            report,_=outcome_report(dsn,user,instance,conv,goal,version(dsn,user,instance,goal),
                "I met the agreed meal target." if disposition=="MET" else "I missed the agreed meal target.",
                "SUCCESS_REPORTED" if disposition=="MET" else "OBSTACLE")
            report_ids=(report.evidence_id,)
        window=_window(dsn,start)
    else:
        with psycopg.connect(dsn,autocommit=True) as conn:
            report_ids=tuple(row[0] for row in conn.execute(
                """SELECT e.evidence_id FROM goal_evidence e
                   JOIN conversation_turns t ON t.turn_id=e.source_turn_id
                   WHERE e.goal_id=%s AND t.created_at>=%s AND t.created_at<%s
                   ORDER BY e.evidence_id""",(goal,window.start_at,window.end_at)).fetchall())
    cmd=outcome_review(dsn,user,instance,conv,goal,version(dsn,user,instance,goal),window,
        disposition=disposition,basis="INSUFFICIENT_EVIDENCE" if disposition=="UNKNOWN" else "USER_REPORTS",
        report_ids=report_ids,expected_previous_assessment_id=previous)
    return window,call(dsn,review_goal_outcome,actor(user),authorize(dsn,user,instance,cmd))


def _review(dsn,user,instance,conv,goal,sid,selection,window,assessment,
            *,feedback="HELPFUL",barrier="NONE",previous=None,quote=None):
    text=quote or {
        "HELPFUL":"This approach was helpful.",
        "MIXED":"The approach helped somewhat but was difficult.",
        "UNHELPFUL":"The approach was not helpful.",
        "DISCOMFORT":"This approach made me uncomfortable.",
        "NOT_REPORTED":"Review the outcome without attributing it to the strategy.",
    }[feedback]
    source=turn(dsn,user,instance,conv,text)
    return ReviewStrategyEffectivenessCommand(instance_id=instance,expected_generation=1,
        idempotency_key=uuid4().hex,conversation_id=conv,evidence_turn_id=source.turn_id,
        evidence_quote=text,goal_id=goal,expected_goal_version=version(dsn,user,instance,goal),
        strategy_id=sid,selection_id=selection,window=window,outcome_assessment_id=assessment,
        feedback=feedback,barrier=barrier,expected_previous_review_id=previous)


def _accept(dsn,user,instance,cmd):
    return call(dsn,review_strategy_effectiveness,actor(user),authorize(dsn,user,instance,cmd))


def _read(dsn,user,instance,goal,**kwargs):
    return call(dsn,read_strategy_effectiveness,actor(user),instance,goal,**kwargs)


def _counts(dsn,goal):
    with psycopg.connect(dsn,autocommit=True) as conn:
        return conn.execute(
            """SELECT (SELECT count(*) FROM goal_strategy_effectiveness_reviews WHERE goal_id=%s),
                      (SELECT count(*) FROM goal_strategy_selections WHERE goal_id=%s),
                      (SELECT count(*) FROM goal_tasks WHERE goal_id=%s)""",(goal,goal,goal)).fetchone()


@pytest.mark.parametrize("outcome,feedback,barrier,action",[
    ("MET","HELPFUL","NONE","CONTINUE_OBSERVATION"),
    ("MET","DISCOMFORT","ADVERSE_EXPERIENCE","REVIEW_ALTERNATIVES"),
    ("MET","NOT_REPORTED","UNKNOWN","COLLECT_EVIDENCE"),
    ("NOT_MET","UNHELPFUL","CONTEXT_CONSTRAINT","DIAGNOSE_BARRIERS"),
    ("NOT_MET","UNHELPFUL","METHOD_LIMITATION","REVIEW_ALTERNATIVES"),
    ("NOT_MET","NOT_REPORTED","UNKNOWN","DIAGNOSE_BARRIERS"),
    ("UNKNOWN","HELPFUL","NONE","COLLECT_EVIDENCE"),
    ("UNKNOWN","DISCOMFORT","UNKNOWN","REVIEW_ALTERNATIVES"),
])
def test_review_guidance_does_not_equate_outcome_and_effectiveness(outcome,feedback,barrier,action):
    assert next_strategy_review(outcome,feedback,barrier)==action


def test_strategy_review_contract_disallows_unreported_barrier():
    from datetime import datetime,timezone
    now=datetime.now(timezone.utc)
    fields=dict(instance_id=uuid4(),expected_generation=1,idempotency_key="review",
        conversation_id=uuid4(),evidence_turn_id=uuid4(),evidence_quote="Review this.",
        goal_id=uuid4(),expected_goal_version=2,strategy_id=uuid4(),selection_id=uuid4(),
        outcome_assessment_id=uuid4(),window=GoalOutcomeWindow(start_at=now-timedelta(seconds=1),end_at=now))
    with pytest.raises(ValidationError):
        ReviewStrategyEffectivenessCommand(**fields,feedback="NOT_REPORTED",barrier="METHOD_LIMITATION")
    with pytest.raises(ValidationError):
        ReviewStrategyEffectivenessCommand(**fields,feedback="DISCOMFORT",barrier="NONE")
    with pytest.raises(ValidationError):
        ReviewStrategyEffectivenessCommand(**fields,feedback="HELPFUL",barrier="CONTEXT_CONSTRAINT")


@pytest.mark.parametrize("disposition,feedback,barrier,action",[
    ("MET","HELPFUL","NONE","CONTINUE_OBSERVATION"),
    ("NOT_MET","UNHELPFUL","IMPLEMENTATION_BARRIER","DIAGNOSE_BARRIERS"),
    ("UNKNOWN","NOT_REPORTED","UNKNOWN","COLLECT_EVIDENCE"),
    ("MET","DISCOMFORT","ADVERSE_EXPERIENCE","REVIEW_ALTERNATIVES"),
])
def test_strategy_review_is_durable_scoped_and_never_mutates_goal_or_selection(
    dsn,disposition,feedback,barrier,action,
):
    user,instance,conv,goal,first,second,selection,start,_=_setup(dsn)
    assert _read(dsn,user,instance,goal).next_review=="COLLECT_EVIDENCE"
    window,assessment=_outcome(dsn,user,instance,conv,goal,start,disposition=disposition)
    cmd=_review(dsn,user,instance,conv,goal,first,selection,window,assessment.entity_id,
                feedback=feedback,barrier=barrier)
    before=call(dsn,list_goals,actor(user),instance)
    with pytest.raises(PermissionDenied):
        call(dsn,review_strategy_effectiveness,actor(user),cmd)
    approved=authorize(dsn,user,instance,cmd)
    result=call(dsn,review_strategy_effectiveness,actor(user),approved)
    assert result.action=="STRATEGY_EFFECTIVENESS_REVIEWED"
    assert result.goal_version==assessment.goal_version
    replay=call(dsn,review_strategy_effectiveness,actor(user),approved)
    assert replay.replayed and replay.entity_id==result.entity_id
    with pytest.raises(IdempotencyConflict):
        call(dsn,review_strategy_effectiveness,actor(user),approved.model_copy(
            update={"expected_previous_review_id":uuid4()}))
    view=_read(dsn,user,instance,goal)
    item,=view.reviews
    assert (item.state,item.outcome,item.feedback,item.barrier,item.next_review)==(
        "CURRENT",disposition,feedback,barrier,action)
    assert item.outcome_basis==("INSUFFICIENT_EVIDENCE" if disposition=="UNKNOWN" else "USER_REPORTS")
    assert item.review_id==result.entity_id and not item.independently_verified_effectiveness
    assert view.selected_strategy_id==first and view.selected_selection_id==selection
    assert view.next_review==action and view.recommendation_review_id==result.entity_id
    assert view.alternative_candidate_ids==((second,) if action=="REVIEW_ALTERNATIVES" else ())
    assert not view.strategy_changed and not view.dispatch_authorized
    assert call(dsn,list_goals,actor(user),instance)==before
    assert _counts(dsn,goal)==(1,1,0)
    with psycopg.connect(dsn,autocommit=True) as conn:
        event=conn.execute("SELECT payload FROM events WHERE event_id=%s",(result.event_id,)).fetchone()[0]
        assert event["outcome_assessment_id"]==str(assessment.entity_id)
        assert not event["dispatch_authorized"] and not event["strategy_changed"]
        assert "evidence_quote" not in event
        with pytest.raises(psycopg.Error):
            conn.execute("DELETE FROM goal_strategy_effectiveness_reviews WHERE review_id=%s",
                         (result.entity_id,))
    with pytest.raises(PermissionDenied):
        _read(dsn,uuid4(),instance,goal)


def test_strategy_feedback_revision_and_selection_episodes_do_not_double_count(dsn):
    user,instance,conv,goal,first,second,selection,start,_=_setup(dsn)
    window,assessment=_outcome(dsn,user,instance,conv,goal,start)
    cmd=_review(dsn,user,instance,conv,goal,first,selection,window,assessment.entity_id)
    first_review=_accept(dsn,user,instance,cmd)
    revised=_review(dsn,user,instance,conv,goal,first,selection,window,assessment.entity_id,
        feedback="UNHELPFUL",barrier="PREFERENCE_MISMATCH",previous=first_review.entity_id)
    second_review=_accept(dsn,user,instance,revised)
    stale=_review(dsn,user,instance,conv,goal,first,selection,window,assessment.entity_id,
        previous=first_review.entity_id)
    with pytest.raises(VersionConflict,match="supersede the latest"):
        _accept(dsn,user,instance,stale)
    view=_read(dsn,user,instance,goal)
    assert [r.review_id for r in view.reviews]==[second_review.entity_id]
    assert view.next_review=="REVIEW_ALTERNATIVES"
    # Choosing the recommendation still uses separate existing approval.
    next_selection,_=_selection(dsn,user,instance,conv,goal,second)
    view=_read(dsn,user,instance,goal)
    assert view.selected_strategy_id==second and view.next_review=="COLLECT_EVIDENCE"
    assert view.selected_selection_id==next_selection
    assert view.recommendation_review_id is None and view.reviews[0].state=="CURRENT"
    assert view.selections[1].state=="SUPERSEDED" and view.selections[1].superseded_at is not None
    again,_=_selection(dsn,user,instance,conv,goal,first)
    view=_read(dsn,user,instance,goal)
    assert view.selected_selection_id==again and again!=selection
    assert view.next_review=="COLLECT_EVIDENCE" and view.recommendation_review_id is None
    assert _counts(dsn,goal)==(2,3,0)
    limited=_read(dsn,user,instance,goal,limit=1)
    assert limited.history_truncated and len(limited.selections)==1


@pytest.mark.parametrize("target",["feedback","outcome","selection"])
def test_withdrawal_requires_reassessment_without_falling_back(dsn,target):
    user,instance,conv,goal,first,_,selection,start,_=_setup(dsn)
    window,assessment=_outcome(dsn,user,instance,conv,goal,start)
    cmd=_review(dsn,user,instance,conv,goal,first,selection,window,assessment.entity_id)
    first_review=_accept(dsn,user,instance,cmd)
    revised=_review(dsn,user,instance,conv,goal,first,selection,window,assessment.entity_id,
        feedback="UNHELPFUL",barrier="METHOD_LIMITATION",previous=first_review.entity_id)
    final=_accept(dsn,user,instance,revised)
    if target=="feedback":
        tid=revised.evidence_turn_id
    else:
        with psycopg.connect(dsn,autocommit=True) as conn:
            tid=conn.execute(
                "SELECT source_turn_id FROM "+(
                    "goal_outcome_assessments WHERE assessment_id=%s" if target=="outcome"
                    else "goal_strategy_selections WHERE selection_id=%s"),
                (assessment.entity_id if target=="outcome" else selection,),
            ).fetchone()[0]
    saved=link_memory(dsn,user,instance,conv,tid)
    invalidate(dsn,user,instance,saved,"EXPIRE")
    view=_read(dsn,user,instance,goal)
    review,=view.reviews
    assert review.review_id==final.entity_id and review.state=="REQUIRES_REASSESSMENT"
    assert (review.outcome,review.feedback,review.outcome_basis)==("UNKNOWN","NOT_REPORTED",None)
    assert view.next_review=="REASSESS_EVIDENCE" and view.alternative_candidate_ids==()
    assert view.selected_strategy_id==first and _counts(dsn,goal)==(2,1,0)


def test_outcome_supersession_requires_new_strategy_review(dsn):
    user,instance,conv,goal,first,_,selection,start,_=_setup(dsn)
    window,assessment=_outcome(dsn,user,instance,conv,goal,start)
    prior=_accept(dsn,user,instance,_review(dsn,user,instance,conv,goal,first,selection,
                                          window,assessment.entity_id))
    _,revised=_outcome(dsn,user,instance,conv,goal,start,window=window,
                      disposition="NOT_MET",previous=assessment.entity_id)
    assert _read(dsn,user,instance,goal).next_review=="REASSESS_EVIDENCE"
    outdated=_review(dsn,user,instance,conv,goal,first,selection,window,assessment.entity_id,
                     previous=prior.entity_id)
    with pytest.raises(VersionConflict,match="Goal outcome requires reassessment"):
        _accept(dsn,user,instance,outdated)
    fresh=_accept(dsn,user,instance,_review(dsn,user,instance,conv,goal,first,selection,
        window,revised.entity_id,feedback="MIXED",barrier="UNKNOWN",previous=prior.entity_id))
    item,=_read(dsn,user,instance,goal).reviews
    assert item.review_id==fresh.entity_id and item.outcome=="NOT_MET"
    assert item.next_review=="DIAGNOSE_BARRIERS"


def test_cross_selection_and_overlapping_windows_cannot_attribute_same_evidence(dsn):
    user,instance,conv,goal,first,second,selection,start,_=_setup(dsn)
    window,assessment=_outcome(dsn,user,instance,conv,goal,start)
    _accept(dsn,user,instance,_review(dsn,user,instance,conv,goal,first,selection,
        window,assessment.entity_id))
    overlapping=_window(dsn,start)
    _,new_assessment=_outcome(dsn,user,instance,conv,goal,start,window=overlapping)
    cmd=_review(dsn,user,instance,conv,goal,first,selection,overlapping,new_assessment.entity_id)
    with pytest.raises(VersionConflict,match="overlapping strategy observation window"):
        _accept(dsn,user,instance,cmd)
    next_id,_=_selection(dsn,user,instance,conv,goal,second)
    crossing=_window(dsn,start)
    _,crossing_assessment=_outcome(dsn,user,instance,conv,goal,start,window=crossing)
    for sid,episode in [(first,selection),(second,next_id)]:
        cmd=_review(dsn,user,instance,conv,goal,sid,episode,crossing,crossing_assessment.entity_id)
        with pytest.raises(VersionConflict,match="window crosses strategy selection"):
            _accept(dsn,user,instance,cmd)
    cmd=_review(dsn,user,instance,conv,goal,second,selection,window,assessment.entity_id)
    with pytest.raises(PermissionDenied):
        _accept(dsn,user,instance,cmd)
    assert _counts(dsn,goal)==(1,2,0)


def test_approved_review_race_serializes_same_window_without_goal_version_bump(dsn):
    user,instance,conv,goal,first,_,selection,start,_=_setup(dsn)
    window,assessment=_outcome(dsn,user,instance,conv,goal,start)
    commands=[authorize(dsn,user,instance,_review(dsn,user,instance,conv,goal,first,selection,
        window,assessment.entity_id)) for _ in range(2)]
    def submit(cmd):
        try:
            return call(dsn,review_strategy_effectiveness,actor(user),cmd)
        except VersionConflict:
            return None
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(submit,commands))
    assert sum(result is not None for result in results)==1
    assert _counts(dsn,goal)==(1,1,0)
    assert version(dsn,user,instance,goal)==assessment.goal_version


def test_review_withdrawal_during_commit_rolls_back_receipt_event_and_history(dsn,monkeypatch):
    import persona_agent.strategy_effectiveness as owner
    user,instance,conv,goal,first,_,selection,start,_=_setup(dsn)
    window,assessment=_outcome(dsn,user,instance,conv,goal,start)
    cmd=_review(dsn,user,instance,conv,goal,first,selection,window,assessment.entity_id)
    approved=authorize(dsn,user,instance,cmd)
    saved=link_memory(dsn,user,instance,conv,cmd.evidence_turn_id)
    original=owner.lock_scope
    def expire_then_lock(cur,uid,iid):
        invalidate(dsn,user,instance,saved,"EXPIRE")
        return original(cur,uid,iid)
    monkeypatch.setattr(owner,"lock_scope",expire_then_lock)
    with pytest.raises(VersionConflict):
        call(dsn,review_strategy_effectiveness,actor(user),approved)
    assert _counts(dsn,goal)==(0,1,0)
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute(
            """SELECT count(*) FROM command_receipts
               WHERE user_id=%s AND instance_id=%s
                 AND command_type='goal.strategy.effectiveness.review.v1'""",(user,instance)).fetchone()==(0,)
        assert conn.execute(
            """SELECT count(*) FROM events WHERE user_id=%s AND instance_id=%s
                 AND event_type='goal.strategy.effectiveness.reviewed.v1'""",(user,instance)).fetchone()==(0,)


def test_alternative_candidates_are_source_current_and_not_auto_selected(dsn):
    user,instance,conv,goal,first,second,selection,start,second_source=_setup(dsn)
    third,_=_candidate(dsn,user,instance,conv,goal,"Another personal approach")
    saved=link_memory(dsn,user,instance,conv,second_source.turn_id)
    invalidate(dsn,user,instance,saved,"EXPIRE")
    window,assessment=_outcome(dsn,user,instance,conv,goal,start)
    _accept(dsn,user,instance,_review(dsn,user,instance,conv,goal,first,selection,window,
        assessment.entity_id,feedback="DISCOMFORT",barrier="ADVERSE_EXPERIENCE"))
    view=_read(dsn,user,instance,goal)
    assert view.alternative_candidate_ids==(third,)
    assert view.selected_strategy_id==first and view.next_review=="REVIEW_ALTERNATIVES"


def test_review_does_not_span_goal_pause_or_recommend_work_for_inactive_goal(dsn):
    user,instance,conv,goal,first,_,selection,start,_=_setup(dsn)
    window,assessment=_outcome(dsn,user,instance,conv,goal,start)
    result=_accept(dsn,user,instance,_review(dsn,user,instance,conv,goal,first,selection,
        window,assessment.entity_id))

    def status(new_status):
        quote="Pause the goal." if new_status=="PAUSED" else "Resume the goal."
        source=turn(dsn,user,instance,conv,quote)
        cmd=SetGoalStatusCommand(instance_id=instance,expected_generation=1,
            idempotency_key=uuid4().hex,conversation_id=conv,evidence_turn_id=source.turn_id,
            evidence_quote=quote,goal_id=goal,expected_goal_version=version(dsn,user,instance,goal),
            new_status=new_status)
        return call(dsn,set_goal_status,actor(user),authorize(dsn,user,instance,cmd))

    status("PAUSED")
    view=_read(dsn,user,instance,goal)
    assert view.next_review=="NO_ACTIVE_GOAL"
    assert view.reviews[0].review_id==result.entity_id and view.reviews[0].state=="CURRENT"
    status("ACTIVE")
    crossing=_window(dsn,window.end_at)
    _,new_assessment=_outcome(dsn,user,instance,conv,goal,window.end_at,
                             window=crossing,disposition="UNKNOWN")
    cmd=_review(dsn,user,instance,conv,goal,first,selection,crossing,new_assessment.entity_id,
                feedback="NOT_REPORTED",barrier="UNKNOWN")
    with pytest.raises(VersionConflict,match="inactive Goal interval"):
        _accept(dsn,user,instance,cmd)
    assert _counts(dsn,goal)==(1,1,0)


@pytest.fixture
def isolated_agent_queue(dsn):
    # This file runs after other modules in the session-scoped database.
    # Do not let their older queued P1/P2 jobs steal this specific claim.
    from persona_agent.operation_control import cancel_operation,CancelOperationCommand
    from persona_agent.tool_contracts import PROCEDURE_AGENT_OPERATION
    with psycopg.connect(dsn,autocommit=True) as conn:
        rows=conn.execute(
            """SELECT operation_id,user_id,version FROM operations
               WHERE operation_type=%s AND status IN ('QUEUED','RETRY_WAIT')""",
            (PROCEDURE_AGENT_OPERATION,)).fetchall()
    for operation_id,user_id,revision in rows:
        call(dsn,cancel_operation,actor(user_id),CancelOperationCommand(
            operation_id=operation_id,expected_version=revision,idempotency_key=uuid4().hex))


def test_verified_agent_goal_result_is_not_verified_strategy_effectiveness(dsn,isolated_agent_queue):
    from test_phase3_agent_operations import (
        qualified_staged,authorization,accept_command,accept_task,platform,
    )
    from persona_agent.procedure_agent_state import schedule_agent_step,run_one_agent_step,reconcile_agent_step
    from persona_agent.procedure_run_state import read_procedure_run,correct_procedure_step
    from test_phase3_runs import correction
    user,instance,conv,goal,task,run,criterion=qualified_staged(dsn,exact_goal=True)
    source=turn(dsn,user,instance,conv,"Use the registered read-only analysis for this goal.")
    strategy_id=uuid4()
    call(dsn,propose_goal_strategy,actor(user),ProposeGoalStrategyCommand(
        instance_id=instance,expected_generation=1,idempotency_key=uuid4().hex,
        conversation_id=conv,evidence_turn_id=source.turn_id,
        evidence_quote="Use the registered read-only analysis for this goal.",
        goal_id=goal,strategy_id=strategy_id,title="Use registered analysis",
        approach="Return the exact local statistics using the approved read-only method",
        suitability_note="Local input only; no external effects"))
    selection,start=_selection(dsn,user,instance,conv,goal,strategy_id)
    cmd=authorization(dsn,user,instance,conv,run)
    call(dsn,schedule_agent_step,actor(user),cmd)
    lease=call(dsn,run_one_agent_step,worker_id="strategy-reviewed-outcome")
    assert lease.operation_id==cmd.operation_id
    assert call(dsn,reconcile_agent_step,platform(user),cmd.operation_id).resolution=="VERIFIED"
    completion=accept_task(dsn,user,accept_command(instance,task,cmd.operation_id,criterion))
    window=_window(dsn,start)
    review=outcome_review(dsn,user,instance,conv,goal,version(dsn,user,instance,goal),window,
        basis="VERIFIED_AGENT_TASK",agent_completion=GoalAgentCompletionPin(
            task_id=task,completion_id=completion.completion_id),report_ids=())
    assessment=call(dsn,review_goal_outcome,actor(user),authorize(dsn,user,instance,review))
    _accept(dsn,user,instance,_review(dsn,user,instance,conv,goal,strategy_id,selection,window,
        assessment.entity_id,feedback="NOT_REPORTED",barrier="UNKNOWN"))
    item,=_read(dsn,user,instance,goal).reviews
    assert item.outcome=="MET" and item.outcome_basis=="VERIFIED_AGENT_TASK"
    assert not item.independently_verified_effectiveness and item.next_review=="COLLECT_EVIDENCE"
    state=call(dsn,read_procedure_run,actor(user),instance,run)
    step=state.steps[0]
    fix=correction(dsn,user,instance,conv,run,state.version,step.step_id,step.version,step.last_step_event_id)
    call(dsn,correct_procedure_step,actor(user),fix)
    item,=_read(dsn,user,instance,goal).reviews
    assert item.state=="REQUIRES_REASSESSMENT" and item.outcome=="UNKNOWN"
