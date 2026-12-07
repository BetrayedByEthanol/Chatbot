"""F9.2 real PostgreSQL: independently versioned delivered navigation."""
from uuid import uuid4

import pytest
psycopg=pytest.importorskip("psycopg")

from persona_agent.conversation import acknowledge_text_delivery
from persona_agent.procedure_navigation import read_procedure_navigation
from persona_agent.procedure_state import publish_shared_procedure
from persona_agent.conversation_contracts import InvalidatedResponse
from test_phase3_procedures import actor,call,publication
from test_phase3_runs import record
from test_mvp06b_guided_procedures import (
    setup,answer,view,nginx_definition,CasualModel,START,CONTINUE,DONE,CONFIRM,
)
from test_mvp03b2_procedure_dialogue_context import link_focus
from workflow_evidence_helpers import link_memory,invalidate


def navigation(dsn,user,instance,run):
    return call(dsn,read_procedure_navigation,actor(user),instance,run)


def history(dsn,run):
    with psycopg.connect(dsn,autocommit=True) as conn:
        return conn.execute(
            """SELECT navigation_revision,navigation_action,kind,step_id,response_id
               FROM procedure_guidance_responses WHERE run_id=%s AND navigation_revision IS NOT NULL
               ORDER BY navigation_revision""",(run,)).fetchall()


def review_ready(dsn):
    user,persona,instance,conv,template,run=setup(dsn)
    assert navigation(dsn,user,instance,run).revision==0
    answer(dsn,user,instance,conv,START)
    for _ in range(2):
        answer(dsn,user,instance,conv,DONE)
        answer(dsn,user,instance,conv,CONFIRM)
    assert view(dsn,user,instance,run).next_step_id=="test_reload"
    return user,persona,instance,conv,template,run


def named_review(run):
    return f"Continue review of procedure: {run}."


def test_review_position_survives_interruption_new_conversation_and_template_publication(dsn):
    user,persona,instance,conv,template,run=review_ready(dsn)
    execution=view(dsn,user,instance,run)
    _,pending=answer(dsn,user,instance,conv,"Back.",deliver=False)
    assert "Review step 2" in pending.text
    assert navigation(dsn,user,instance,run).revision==1
    assert navigation(dsn,user,instance,run).mode=="EXECUTION"
    call(dsn,acknowledge_text_delivery,actor(user),pending.response_id)
    first=navigation(dsn,user,instance,run)
    assert first.revision==2 and first.review_step_id=="configure"
    assert first.execution_step_id=="test_reload"
    assert view(dsn,user,instance,run)==execution
    assert call(dsn,acknowledge_text_delivery,actor(user),pending.response_id).replayed
    assert navigation(dsn,user,instance,run)==first
    _,repeat=answer(dsn,user,instance,conv,"Repeat.")
    assert "Review step 2" in repeat.text
    _,back=answer(dsn,user,instance,conv,"Back.")
    assert "Review step 1" in back.text
    _,boundary=answer(dsn,user,instance,conv,"Back.")
    assert "no earlier selected step" in boundary.text
    assert navigation(dsn,user,instance,run).review_step_id=="generate"
    for _ in range(6):
        answer(dsn,user,instance,conv,"Let's discuss gardening.",model=CasualModel())
    call(dsn,publish_shared_procedure,actor(user),publication(
        dsn,user,persona,instance,conv,template,1,nginx_definition(suffix=" Revised wording.")))
    fresh=uuid4()
    _,recovered=answer(dsn,user,instance,fresh,named_review(run))
    assert "Review step 1" in recovered.text
    assert execution.steps[0].step.instruction in recovered.text
    assert "Revised wording." not in recovered.text
    current=navigation(dsn,user,instance,run)
    assert current.mode=="REVIEW" and current.review_step_id=="generate"
    assert current.execution_step_id=="test_reload" and current.last_action=="CONTINUE_REVIEW"
    answer(dsn,user,instance,fresh,DONE)
    assert view(dsn,user,instance,run)==execution
    _,resumed=answer(dsn,user,instance,fresh,CONTINUE)
    assert "Step 3" in resumed.text and "Review step" not in resumed.text
    after=navigation(dsn,user,instance,run)
    assert after.mode=="EXECUTION" and after.review_step_id is None
    assert after.execution_step_id=="test_reload"
    assert view(dsn,user,instance,run)==execution
    assert [r[1] for r in history(dsn,run)]==[
        "NEXT","BACK","REPEAT","BACK","BACK","CONTINUE_REVIEW","NEXT"]


def test_concurrent_conversations_cas_only_one_delivered_navigation(dsn):
    user,_,instance,conv,_,run=review_ready(dsn)
    answer(dsn,user,instance,conv,"Back.")
    before=navigation(dsn,user,instance,run)
    execution=view(dsn,user,instance,run)
    _,a=answer(dsn,user,instance,uuid4(),named_review(run),deliver=False)
    _,b=answer(dsn,user,instance,uuid4(),named_review(run),deliver=False)
    assert navigation(dsn,user,instance,run)==before
    call(dsn,acknowledge_text_delivery,actor(user),a.response_id)
    winner=navigation(dsn,user,instance,run)
    assert winner.revision==before.revision+1 and winner.last_response_id==a.response_id
    call(dsn,acknowledge_text_delivery,actor(user),b.response_id)
    assert navigation(dsn,user,instance,run)==winner
    assert call(dsn,acknowledge_text_delivery,actor(user),b.response_id).replayed
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute(
            "SELECT bound_at,navigation_revision FROM procedure_guidance_responses WHERE response_id=%s",
            (b.response_id,)).fetchone()==(None,None)
    assert view(dsn,user,instance,run)==execution


def test_late_same_conversation_delivery_does_not_move_review_head(dsn):
    user,_,instance,conv,_,run=review_ready(dsn)
    answer(dsn,user,instance,conv,"Back.")
    before=navigation(dsn,user,instance,run)
    _,pending=answer(dsn,user,instance,conv,"Back.",deliver=False)
    assert "Review step 1" in pending.text
    answer(dsn,user,instance,conv,"Let's discuss gardening.",model=CasualModel())
    call(dsn,acknowledge_text_delivery,actor(user),pending.response_id)
    assert navigation(dsn,user,instance,run)==before


@pytest.mark.parametrize("change",["step","source"])
def test_stale_review_head_never_restores_step_report_authority(dsn,change):
    user,_,instance,conv,_,run=review_ready(dsn)
    source,_=answer(dsn,user,instance,conv,"Back.")
    before=navigation(dsn,user,instance,run)
    if change=="step":
        execution=view(dsn,user,instance,run)
        record(dsn,user,instance,uuid4(),run,execution.version,"test_reload",
               execution.steps[2].version,"ATTEMPTED")
    else:
        saved=link_memory(dsn,user,instance,conv,source.turn_id)
        invalidate(dsn,user,instance,saved,"EXPIRE")
    after=navigation(dsn,user,instance,run)
    assert after.revision==before.revision and after.mode=="EXECUTION"
    assert after.review_step_id is None
    fresh=uuid4()
    _,reply=answer(dsn,user,instance,fresh,named_review(run))
    assert "no current delivered review position" in reply.text
    assert navigation(dsn,user,instance,run).revision==before.revision
    _,resumed=answer(dsn,user,instance,fresh,CONTINUE)
    assert "Step 3" in resumed.text
    assert navigation(dsn,user,instance,run).revision==before.revision+1


def test_withdrawn_focused_link_does_not_resolve_bare_navigation(dsn):
    user,_,instance,conv,_,run=setup(dsn)
    _,source=link_focus(dsn,user,instance,conv,run)
    saved=link_memory(dsn,user,instance,conv,source.turn_id)
    invalidate(dsn,user,instance,saved,"EXPIRE")
    _,reply=answer(dsn,user,instance,conv,"Next.",model=CasualModel())
    assert reply.model_id=="casual-test"
    assert navigation(dsn,user,instance,run).revision==0
    assert view(dsn,user,instance,run).steps[0].status=="NOT_STARTED"
    _,named=answer(dsn,user,instance,conv,CONTINUE)
    assert "Step 1" in named.text
    assert navigation(dsn,user,instance,run).revision==1


def test_focused_link_is_pinned_before_delivery(dsn):
    user,_,instance,conv,_,run=setup(dsn)
    _,source=link_focus(dsn,user,instance,conv,run)
    saved=link_memory(dsn,user,instance,conv,source.turn_id)
    _,pending=answer(dsn,user,instance,conv,"Next.",deliver=False)
    assert "Step 1" in pending.text
    with psycopg.connect(dsn,autocommit=True) as conn:
        pin=conn.execute(
            """SELECT navigation_link_event_id,navigation_expected_revision,navigation_revision
               FROM procedure_guidance_responses WHERE response_id=%s""",
            (pending.response_id,)).fetchone()
        assert pin[0] is not None and pin[1:]==(0,None)
    invalidate(dsn,user,instance,saved,"EXPIRE")
    # The Conversation owner's broad historical evidence fence rejects
    # this stale response before the navigation delivery callback. This is
    # not a ProcedureRun version conflict and must not be silently ignored.
    with pytest.raises(InvalidatedResponse,match="response evidence no longer current"):
        call(dsn,acknowledge_text_delivery,actor(user),pending.response_id)
    assert navigation(dsn,user,instance,run).revision==0
    assert view(dsn,user,instance,run).steps[0].status=="NOT_STARTED"
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute(
            "SELECT bound_at,navigation_revision FROM procedure_guidance_responses WHERE response_id=%s",
            (pending.response_id,)).fetchone()==(None,None)
        assert conn.execute(
            "SELECT delivery_status,delivered_at FROM conversation_responses WHERE response_id=%s",
            (pending.response_id,)).fetchone()==("GENERATED",None)
    # A fresh explicit named instruction is still eligible. Rejecting
    # the stale implicit offer must not block unrelated valid recovery.
    _,fresh=answer(dsn,user,instance,conv,CONTINUE)
    assert "Step 1" in fresh.text
    assert navigation(dsn,user,instance,run).revision==1
    assert view(dsn,user,instance,run).steps[0].status=="INSTRUCTED"


def test_pure_task_bound_review_does_not_stale_goal_coverage(dsn):
    from test_p3_f89_task_bound_procedure_context import fixture,start
    from test_goal_planning import plan,plan_command,accept_plan
    user,instance,conv,goal,template,variant,task=fixture(dsn)
    run=start(dsn,user,instance,conv,template,variant,task).run_id
    answer(dsn,user,instance,conv,f"Continue procedure: {run}.")
    answer(dsn,user,instance,conv,DONE)
    answer(dsn,user,instance,conv,CONFIRM)
    snapshot=plan(dsn,user,instance,goal)
    accept_plan(dsn,user,instance,plan_command(dsn,user,instance,conv,snapshot,"SUFFICIENT_FOR_NOW"))
    current=plan(dsn,user,instance,goal)
    execution=view(dsn,user,instance,run)
    fresh=uuid4()
    answer(dsn,user,instance,fresh,f"Continue procedure: {run}.")
    _,back=answer(dsn,user,instance,fresh,"Back.")
    assert "Review step 1" in back.text
    assert navigation(dsn,user,instance,run).mode=="REVIEW"
    assert view(dsn,user,instance,run)==execution
    after=plan(dsn,user,instance,goal)
    assert after.snapshot_sha256==current.snapshot_sha256 and after.review_state=="CURRENT"
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT count(*) FROM operations WHERE user_id=%s",(user,)).fetchone()==(0,)


def test_recovery_next_interaction_distinguishes_report_diagnostic_and_pause(dsn):
    user,_,instance,conv,_,run=setup(dsn)
    assert navigation(dsn,user,instance,run).next_interaction=="AWAITING_USER_ACTION"
    answer(dsn,user,instance,conv,START)
    answer(dsn,user,instance,conv,"This step failed: The certificate file was not created.")
    assert navigation(dsn,user,instance,run).next_interaction=="DIAGNOSTIC_REVIEW"
    answer(dsn,user,instance,conv,DONE)
    assert navigation(dsn,user,instance,run).next_interaction=="AWAITING_CONFIRMATION"
    answer(dsn,user,instance,conv,"Pause this procedure.")
    answer(dsn,user,instance,conv,"Confirm procedure pause.")
    paused=navigation(dsn,user,instance,run)
    assert paused.next_interaction=="PAUSED" and paused.execution_step_id is None
    answer(dsn,user,instance,conv,"Resume this procedure.")
    answer(dsn,user,instance,conv,"Confirm procedure resume.")
    assert navigation(dsn,user,instance,run).next_interaction=="AWAITING_CONFIRMATION"


def test_recovery_projection_reports_pending_branch_without_instruction(dsn):
    from test_procedure_runtime_branch import setup as branch_setup,confirm_prefix
    user,instance,conv,run,_,_=branch_setup(dsn)
    confirm_prefix(dsn,user,instance,conv,run)
    recovered=navigation(dsn,user,instance,run)
    assert recovered.revision==0 and recovered.next_interaction=="BRANCH_DECISION"
    assert recovered.execution_step_id is not None and not recovered.dispatch_authorized
