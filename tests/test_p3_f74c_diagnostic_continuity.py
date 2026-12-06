"""F7.4c: pre-assessment testimony, diagnostic continuity and repair."""
from uuid import uuid4

import pytest

from persona_agent.procedure_guidance_contracts import parse_guidance,parse_contextual_guidance
from persona_agent.goal_conversation_contracts import parse_goal_dialogue,APPROVE_FEEDBACK,DECLINE_FEEDBACK

OBSERVATION="I noticed the certificate file was missing from the directory."
CORRECTION="Correct this step: I created the key but not the certificate."
CONFIRM_CORRECTION="Confirm correcting this step."


@pytest.mark.parametrize("text,kind,cause",[
    (OBSERVATION,"DIAGNOSIS_REPORT","UNDETERMINED"),
    ("I observed a permissions error when opening the file.","DIAGNOSIS_REPORT","UNDETERMINED"),
    ("I'm not sure why it failed, but the service could not read the file.","DIAGNOSIS_REPORT","UNDETERMINED"),
    ("I noticed a file?",None,None),
    ('"I noticed the certificate file was missing."',None,None),
    ("I noticed a missing file; skip this step.",None,None),
    ("I noticed it.",None,None),
])
def test_contextual_observation_has_no_inferred_cause(text,kind,cause):
    assert parse_guidance(text) is None
    action=parse_contextual_guidance(text)
    assert (action.kind if action else None)==kind
    assert (action.cause if action else None)==cause
    assert action is None or action.contextual


@pytest.mark.parametrize("text,kind",[
    (CORRECTION,"CORRECTION"),(CONFIRM_CORRECTION,"CONFIRM_CORRECTION"),
    ("Correct this step: ok.",None),("Confirm correcting this step?",None),
    ('"Confirm correcting this step."',None),
    ("Correct this step: I did not finish; skip it.",None),
])
def test_explicit_correction_grammar(text,kind):
    action=parse_guidance(text)
    assert (action.kind if action else None)==kind


def test_feedback_repair_grammar():
    assert parse_goal_dialogue(DECLINE_FEEDBACK).kind=="DECLINE_STRATEGY_FEEDBACK"
    report=parse_goal_dialogue("Actually, for my goal Meal preparation, my current approach was not helpful.")
    assert report.kind=="STRATEGY_FEEDBACK" and report.feedback=="UNHELPFUL"
    assert parse_goal_dialogue("Don't attach this feedback to that window?") is None


@pytest.mark.parametrize("scoped",[False,True])
def test_preassessment_feedback_requires_fresh_review_for_covering_window(dsn,scoped):
    import psycopg
    from test_strategy_effectiveness import _setup,_outcome,_counts,_read
    from test_goal_learning import read
    from test_mvp06a_goal_conversation import answer
    from test_p3_f74b_strategy_feedback_learning import _text
    user,instance,conv,goal,first,second,selection,start,_=_setup(dsn)
    feedback_conv=uuid4()
    source,reply=answer(dsn,user,instance,feedback_conv,_text(goal))
    assert "Recorded that you found" in reply.text and "uncomfortable" in reply.text
    assert APPROVE_FEEDBACK not in reply.text and _counts(dsn,goal)==(0,1,0)
    _,refused=answer(dsn,user,instance,feedback_conv,APPROVE_FEEDBACK)
    assert "no current delivered" in refused.text
    assert _read(dsn,user,instance,goal).pending_feedback_review
    window,outcome=_outcome(dsn,user,instance,conv,goal,start)
    scope={"review_window":window} if scoped else {}
    pending=read(dsn,user,instance,goal,**scope)
    assert pending.snapshot.pending_feedback_review and not pending.snapshot.reviewable
    assert pending.snapshot.recommendation=="REASSESS_EVIDENCE"
    fresh=uuid4()
    newer,proposal=answer(dsn,user,instance,fresh,_text(goal))
    assert APPROVE_FEEDBACK in proposal.text
    _,accepted=answer(dsn,user,instance,fresh,APPROVE_FEEDBACK)
    assert "Strategy feedback reviewed" in accepted.text
    current=read(dsn,user,instance,goal,**scope)
    assert not current.snapshot.pending_feedback_review and current.snapshot.reviewable
    assert current.snapshot.recommendation=="REVIEW_ALTERNATIVES"
    assert current.snapshot.adverse_feedback_present and current.accepted_recommendation is None
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute(
            """SELECT source_turn_id,outcome_assessment_id,window_start_at
               FROM goal_strategy_feedback_drafts WHERE goal_id=%s ORDER BY source_at""",(goal,)).fetchall()==[
                   (source.turn_id,None,None),(newer.turn_id,outcome.entity_id,window.start_at)]


def test_decline_then_named_correction_requires_new_approval(dsn):
    from test_p3_f74b_strategy_feedback_learning import _fixture,_text
    from test_strategy_effectiveness import _counts,_read
    from test_mvp06a_goal_conversation import answer
    user,instance,conv,goal,*_=_fixture(dsn)
    fresh=uuid4()
    answer(dsn,user,instance,fresh,_text(goal))
    _,declined=answer(dsn,user,instance,fresh,DECLINE_FEEDBACK)
    assert "remains unreviewed" in declined.text
    _,late=answer(dsn,user,instance,fresh,APPROVE_FEEDBACK)
    assert "no current delivered" in late.text
    assert _counts(dsn,goal)==(1,1,0)
    assert _read(dsn,user,instance,goal).pending_feedback_review
    _,proposal=answer(dsn,user,instance,fresh,"Actually, "+_text(goal,"was not helpful"))
    assert APPROVE_FEEDBACK in proposal.text and "not helpful" in proposal.text
    assert _counts(dsn,goal)==(1,1,0)
    answer(dsn,user,instance,fresh,APPROVE_FEEDBACK)
    after=_read(dsn,user,instance,goal)
    assert not after.pending_feedback_review
    assert after.reviews[0].feedback=="UNHELPFUL"
    assert _counts(dsn,goal)==(2,1,0)


@pytest.mark.parametrize("mode",["current","undelivered","topic_switch","new_session","withdrawn"])
def test_observation_needs_current_diagnostic_question(dsn,mode):
    from test_mvp06b_guided_procedures import setup,answer,START,CONTINUE,view,CasualModel
    from test_phase3_procedures import call,actor
    from persona_agent.procedure_learning_state import read_procedure_evaluations
    from workflow_evidence_helpers import link_memory,invalidate
    user,_,instance,conv,_,run=setup(dsn)
    answer(dsn,user,instance,conv,START)
    answer(dsn,user,instance,conv,"This step failed: The service cannot read the certificate.")
    prompt_conv=uuid4()
    prompt,_=answer(dsn,user,instance,prompt_conv,CONTINUE,deliver=mode!="undelivered")
    before=view(dsn,user,instance,run)
    if mode=="topic_switch":
        answer(dsn,user,instance,prompt_conv,"Let's discuss gardening.",model=CasualModel())
    elif mode=="withdrawn":
        invalidate(dsn,user,instance,link_memory(dsn,user,instance,prompt_conv,prompt.turn_id),"EXPIRE")
    target=uuid4() if mode=="new_session" else prompt_conv
    _,reply=answer(dsn,user,instance,target,OBSERVATION,model=CasualModel())
    assert view(dsn,user,instance,run)==before
    evaluations=call(dsn,read_procedure_evaluations,actor(user),instance,run)
    if mode!="current":
        assert not evaluations
        return
    assert "cause remains unclassified" in reply.text
    assessment,=evaluations
    assert assessment.failure_cause=="UNDETERMINED" and assessment.evidence_current
    assert assessment.supporting_step_event_ids==(before.steps[0].last_step_event_id,)
    assert not assessment.independently_verified
    # The prompt is distinct from the original obstacle and from the new
    # observation. Its withdrawal must invalidate the dependent evaluation.
    saved=link_memory(dsn,user,instance,prompt_conv,prompt.turn_id)
    invalidate(dsn,user,instance,saved,"EXPIRE")
    after,=call(dsn,read_procedure_evaluations,actor(user),instance,run)
    assert not after.evidence_current
    assert view(dsn,user,instance,run)==before


@pytest.mark.parametrize("mode",["current","undelivered","topic_switch","new_session","withdrawn"])
def test_completion_correction_requires_exact_delivered_confirmation(dsn,mode):
    import psycopg
    from test_mvp06b_guided_procedures import setup,answer,START,CONTINUE,DONE,CONFIRM,view,CasualModel
    from workflow_evidence_helpers import link_memory,invalidate
    user,_,instance,conv,_,run=setup(dsn)
    answer(dsn,user,instance,conv,START)
    answer(dsn,user,instance,conv,DONE)
    before=view(dsn,user,instance,run)
    proposal,challenge=answer(dsn,user,instance,conv,CORRECTION,deliver=mode!="undelivered")
    assert CONFIRM_CORRECTION in challenge.text
    assert view(dsn,user,instance,run)==before
    if mode=="topic_switch":
        answer(dsn,user,instance,conv,"Let's discuss gardening.",model=CasualModel())
    elif mode=="withdrawn":
        invalidate(dsn,user,instance,link_memory(dsn,user,instance,conv,proposal.turn_id),"EXPIRE")
    approval,reply=answer(dsn,user,instance,uuid4() if mode=="new_session" else conv,CONFIRM_CORRECTION)
    after=view(dsn,user,instance,run)
    if mode!="current":
        assert after==before and "Completion report corrected" not in reply.text
        return
    assert "Completion report corrected" in reply.text
    assert after.status=="NEEDS_REVIEW" and after.steps[0].status=="NEEDS_REVIEW"
    assert after.steps[1:]==before.steps[1:]
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute(
            """SELECT kind,corrected_step_event_id,source_turn_id,approval_turn_id
               FROM procedure_run_step_events WHERE step_event_id=%s""",
            (after.steps[0].last_step_event_id,)).fetchone()==(
                "CORRECTED",before.steps[0].last_step_event_id,proposal.turn_id,approval.turn_id)
    fresh=uuid4()
    _,guide=answer(dsn,user,instance,fresh,CONTINUE)
    assert "Step 1 (NEEDS_REVIEW)" in guide.text
    assert before.steps[0].step.instruction in guide.text
    answer(dsn,user,instance,fresh,DONE)
    assert view(dsn,user,instance,run).steps[0].status=="USER_REPORTED_DONE"
    answer(dsn,user,instance,fresh,CONFIRM)
    assert view(dsn,user,instance,run).steps[0].status=="USER_CONFIRMED"
