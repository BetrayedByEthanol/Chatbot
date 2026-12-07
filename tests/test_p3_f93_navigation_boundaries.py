"""F9.3 delivered boundary review and exact correction of confirmed USER steps."""
from uuid import uuid4

import pytest
psycopg=pytest.importorskip("psycopg")

from persona_agent.conversation import acknowledge_text_delivery
from persona_agent.runtime import VersionConflict
from test_phase3_procedures import actor,call
from test_phase3_runs import record,run_status
from test_mvp06b_guided_procedures import setup,answer,view,START,CONTINUE,DONE,CONFIRM,CasualModel
from test_p3_f92_durable_navigation import navigation,review_ready,named_review
from test_procedure_runtime_branch import (
    setup as branch_setup,confirm_prefix,command,decide,QUESTION,INSTRUCTION,
)
from workflow_evidence_helpers import link_memory,invalidate

CORRECTION="Correct this step: The earlier reported check was mistaken."
APPROVAL="Confirm correcting this step."


def named(run):
    return f"Continue procedure: {run}."


@pytest.mark.parametrize("decision",[None,"SKIP","INCLUDE"])
def test_review_boundary_preserves_optional_choice_and_never_issues_excluded_instruction(dsn,decision):
    user,instance,conv,run,_,_=branch_setup(dsn)
    confirm_prefix(dsn,user,instance,conv,run)
    if decision:
        decide(dsn,user,instance,command(dsn,user,instance,conv,run,decision))
    before=view(dsn,user,instance,run)
    _,initial=answer(dsn,user,instance,conv,named(run))
    # INCLUDE permits actual delivery of the optional instruction.
    if decision=="INCLUDE":
        assert INSTRUCTION in initial.text
        before=view(dsn,user,instance,run)
    elif decision=="SKIP":
        assert "optional step was skipped, not completed" in initial.text
    else:
        assert QUESTION in initial.text and INSTRUCTION not in initial.text
    _,back=answer(dsn,user,instance,conv,"Back.")
    assert "Review step 1" in back.text and INSTRUCTION not in back.text
    assert view(dsn,user,instance,run)==before
    assert navigation(dsn,user,instance,run).review_step_id=="inspect"
    _,again=answer(dsn,user,instance,uuid4(),named_review(run))
    assert "Review step 1" in again.text and INSTRUCTION not in again.text
    assert view(dsn,user,instance,run)==before
    _,next_reply=answer(dsn,user,instance,conv,named(run))
    if decision is None:
        assert QUESTION in next_reply.text and INSTRUCTION not in next_reply.text
    elif decision=="SKIP":
        assert "optional step was skipped, not completed" in next_reply.text
    else:
        assert INSTRUCTION in next_reply.text
    assert navigation(dsn,user,instance,run).mode=="EXECUTION"
    assert view(dsn,user,instance,run)==before


@pytest.mark.parametrize("mode",["current","undelivered","topic_switch","new_session",
                                  "withdrawn","new_review_head","step_changed"])
def test_confirmed_earlier_step_correction_requires_exact_delivered_review_and_challenge(dsn,mode):
    user,_,instance,conv,_,run=review_ready(dsn)
    before=view(dsn,user,instance,run)
    _,review=answer(dsn,user,instance,conv,"Back.")
    assert "Review step 2" in review.text
    assert before.steps[1].status=="USER_CONFIRMED"
    proposal,challenge=answer(dsn,user,instance,conv,CORRECTION,deliver=mode!="undelivered")
    assert APPROVAL in challenge.text
    assert view(dsn,user,instance,run)==before
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute(
            "SELECT navigation_anchor_response_id FROM procedure_guidance_responses WHERE response_id=%s",
            (challenge.response_id,)).fetchone()==(review.response_id,)
    if mode=="topic_switch":
        answer(dsn,user,instance,conv,"Let's discuss gardening.",model=CasualModel())
    elif mode=="withdrawn":
        invalidate(dsn,user,instance,link_memory(dsn,user,instance,conv,proposal.turn_id),"EXPIRE")
    elif mode=="new_review_head":
        answer(dsn,user,instance,uuid4(),named_review(run))
    elif mode=="step_changed":
        record(dsn,user,instance,uuid4(),run,before.version,"test_reload",
               before.steps[2].version,"ATTEMPTED")
    unchanged=view(dsn,user,instance,run)
    approval,reply=answer(dsn,user,instance,uuid4() if mode=="new_session" else conv,APPROVAL)
    after=view(dsn,user,instance,run)
    if mode!="current":
        assert after==unchanged and "Completion report corrected" not in reply.text
        return
    assert "Completion report corrected" in reply.text
    assert after.status=="NEEDS_REVIEW" and after.steps[1].status=="NEEDS_REVIEW"
    assert after.steps[0]==before.steps[0] and after.steps[2:]==before.steps[2:]
    assert after.next_step_id=="configure"
    assert after.version==before.version+1
    assert not after.steps[1].independently_verified
    assert navigation(dsn,user,instance,run).mode=="EXECUTION"
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute(
            """SELECT kind,corrected_step_event_id,source_turn_id,approval_turn_id
               FROM procedure_run_step_events WHERE step_event_id=%s""",
            (after.steps[1].last_step_event_id,)).fetchone()==(
                "CORRECTED",before.steps[1].last_step_event_id,proposal.turn_id,approval.turn_id)
        assert conn.execute("SELECT count(*) FROM operations WHERE user_id=%s",(user,)).fetchone()==(0,)
    fresh=uuid4()
    _,guide=answer(dsn,user,instance,fresh,CONTINUE)
    assert "Step 2 (NEEDS_REVIEW)" in guide.text
    answer(dsn,user,instance,fresh,DONE)
    answer(dsn,user,instance,fresh,CONFIRM)
    assert view(dsn,user,instance,run).next_step_id=="test_reload"


def test_competing_navigation_before_challenge_delivery_cannot_bind_correction(dsn):
    user,_,instance,conv,_,run=review_ready(dsn)
    answer(dsn,user,instance,conv,"Back.")
    before=view(dsn,user,instance,run)
    _,challenge=answer(dsn,user,instance,conv,CORRECTION,deliver=False)
    assert APPROVAL in challenge.text
    answer(dsn,user,instance,uuid4(),named_review(run))
    call(dsn,acknowledge_text_delivery,actor(user),challenge.response_id)
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute(
            "SELECT bound_at FROM procedure_guidance_responses WHERE response_id=%s",
            (challenge.response_id,)).fetchone()==(None,)
    _,reply=answer(dsn,user,instance,conv,APPROVAL)
    assert "Completion report corrected" not in reply.text
    assert view(dsn,user,instance,run)==before


@pytest.mark.parametrize("decision",["SKIP","INCLUDE"])
def test_reviewed_prefix_correction_invalidates_existing_optional_choice(dsn,decision):
    user,instance,conv,run,_,_=branch_setup(dsn)
    confirm_prefix(dsn,user,instance,conv,run)
    decide(dsn,user,instance,command(dsn,user,instance,conv,run,decision))
    answer(dsn,user,instance,conv,named(run))
    before=view(dsn,user,instance,run)
    answer(dsn,user,instance,conv,"Back.")
    answer(dsn,user,instance,conv,CORRECTION)
    _,reply=answer(dsn,user,instance,conv,APPROVAL)
    assert "Completion report corrected" in reply.text
    stale=view(dsn,user,instance,run)
    assert stale.runtime_branch.state=="REASSESSMENT_REQUIRED"
    assert stale.next_step_id=="inspect" and stale.steps[0].status=="NEEDS_REVIEW"
    assert stale.steps[-1].status==before.steps[-1].status
    assert not stale.steps[-1].evidence_current
    assert not stale.evidence_current
    assert not stale.runtime_branch.prefix_ready
    with pytest.raises(VersionConflict,match="confirmed current prefix"):
        decide(dsn,user,instance,command(dsn,user,instance,conv,run,decision))


def test_review_completed_active_run_without_finishing_or_mutating_history(dsn):
    user,_,instance,conv,_,run=setup(dsn)
    answer(dsn,user,instance,conv,START)
    for _ in range(4):
        answer(dsn,user,instance,conv,DONE)
        answer(dsn,user,instance,conv,CONFIRM)
    before=view(dsn,user,instance,run)
    assert before.status=="ACTIVE" and before.next_step_id is None
    assert all(s.status=="USER_CONFIRMED" and not s.independently_verified for s in before.steps)
    _,review=answer(dsn,user,instance,conv,"Back.")
    assert "Review step 4" in review.text
    _,repeat=answer(dsn,user,instance,conv,"Repeat.")
    assert "Review step 4" in repeat.text
    assert view(dsn,user,instance,run)==before
    _,back=answer(dsn,user,instance,conv,"Back.")
    assert "Review step 3" in back.text
    _,next_reply=answer(dsn,user,instance,conv,"Next.")
    assert "not finalized automatically" in next_reply.text
    assert navigation(dsn,user,instance,run).mode=="EXECUTION"
    assert view(dsn,user,instance,run)==before
    # Finished runs remain historical; ordinary review never reopens them.
    run_status(dsn,user,instance,conv,run,before.version,"FINISH")
    final=view(dsn,user,instance,run)
    assert final.status=="USER_CONFIRMED"
    _,refused=answer(dsn,user,instance,uuid4(),named_review(run))
    assert "Review step" not in refused.text
    assert view(dsn,user,instance,run)==final


def test_skip_reported_required_step_does_not_replace_confirmation(dsn):
    user,_,instance,conv,_,run=setup(dsn)
    answer(dsn,user,instance,conv,START)
    answer(dsn,user,instance,conv,DONE)
    before=view(dsn,user,instance,run)
    _,reply=answer(dsn,user,instance,conv,"Skip.")
    assert "Skipping cannot complete" in reply.text
    assert view(dsn,user,instance,run)==before
