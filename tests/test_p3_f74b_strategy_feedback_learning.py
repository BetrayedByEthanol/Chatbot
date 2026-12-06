"""F7.4b: exact feedback review, pending-evidence gate and leased cognition.

The model fixture exercises the real range worker; it is not evidence of
independent model quality. Pure grammar cases collect without psycopg.
"""
import json
from uuid import uuid4

import pytest

from persona_agent.goal_conversation_contracts import parse_goal_dialogue,APPROVE_FEEDBACK


@pytest.mark.parametrize("text,kind,feedback",[
    ("For my goal Meal preparation, my current approach was helpful.","STRATEGY_FEEDBACK","HELPFUL"),
    ("For my goal Meal preparation, my current approach was helpful but difficult.","STRATEGY_FEEDBACK","MIXED"),
    ("For my goal Meal preparation, the current approach was not helpful.","STRATEGY_FEEDBACK","UNHELPFUL"),
    ("For my goal Meal preparation, my current approach made me uncomfortable.","STRATEGY_FEEDBACK","DISCOMFORT"),
    (APPROVE_FEEDBACK,"APPROVE_STRATEGY_FEEDBACK",None),
    ("I'm struggling with my goal Meal preparation.","LEARNING_SUPPORT",None),
    ("I am struggling with my goal Meal preparation.","LEARNING_SUPPORT",None),
    ("Yes.",None,None),
    ("That approach made me uncomfortable.",None,None),
    ("For this goal, my current approach made me uncomfortable.",None,None),
    ('"For my goal Meal preparation, my current approach was helpful."',None,None),
    ("For my goal Meal preparation, my current approach might be helpful.",None,None),
    ("For my goal Meal preparation, my current approach was helpful. Change it.",None,None),
    ("Approve this strategy feedback?",None,None),
])
def test_feedback_and_support_grammar(text,kind,feedback):
    action=parse_goal_dialogue(text)
    assert (action.kind if action else None)==kind
    assert (action.feedback if action else None)==feedback


def _text(goal,feedback="made me uncomfortable"):
    return f"For my goal {goal}, my current approach {feedback}."


def _support(goal):
    return f"I'm struggling with my goal {goal}."


def _fixture(dsn):
    pytest.importorskip("psycopg")
    from test_goal_learning import setup_review
    return setup_review(dsn)


@pytest.mark.parametrize("scoped",[False,True])
def test_feedback_review_and_learning_acceptance_are_distinct(dsn,scoped):
    import psycopg
    from test_goal_learning import read,accept,command
    from test_phase3_goals import actor,call
    from test_strategy_effectiveness import _read,_counts
    from test_mvp06a_goal_conversation import answer,NoModel
    from persona_agent.goal_state import list_goals
    from persona_agent.response_orchestrator import respond_to_user_text
    from workflow_evidence_helpers import link_memory,invalidate
    user,instance,conv,goal,first,second,selection,window,outcome,_,old_review=_fixture(dsn)
    scope={"review_window":window} if scoped else {}
    original=read(dsn,user,instance,goal,**scope)
    accept(dsn,user,instance,command(dsn,user,instance,conv,goal,original))
    before=call(dsn,list_goals,actor(user),instance)
    assert _counts(dsn,goal)==(1,1,0)

    # A struggle cue does not repeat favorable advice, even when accepted.
    _,struggle=answer(dsn,user,instance,uuid4(),_support(goal))
    assert "What has been getting in the way?" in struggle.text
    assert "Continue observing outcomes" not in struggle.text

    feedback_conv=uuid4()
    source,proposal=answer(dsn,user,instance,feedback_conv,_text(goal))
    assert APPROVE_FEEDBACK in proposal.text and "Weekend preparation" in proposal.text
    assert "earlier feedback remains in history" in proposal.text
    assert window.start_at.isoformat() in proposal.text and window.end_at.isoformat() in proposal.text
    assert _counts(dsn,goal)==(1,1,0)
    assert call(dsn,respond_to_user_text,actor(user),source.turn_id,NoModel()).replayed
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute(
            """SELECT goal_id,selection_id,strategy_id,outcome_assessment_id,
                      window_start_at,window_end_at,previous_review_id,feedback,barrier,source_turn_id
               FROM goal_strategy_feedback_drafts WHERE goal_id=%s""",(goal,)).fetchall()==[
            (goal,selection,first,outcome.entity_id,window.start_at,window.end_at,
             old_review.entity_id,"DISCOMFORT","ADVERSE_EXPERIENCE",source.turn_id)]
        assert conn.execute(
            """SELECT e.trust_level,e.payload->>'classification_status',e.payload->>'dispatch_authorized'
               FROM goal_strategy_feedback_drafts d JOIN events e ON e.event_id=d.event_id
               WHERE d.source_turn_id=%s""",(source.turn_id,)).fetchone()==(
                   "AUTHENTICATED_USER","UNREVIEWED","false")
    pending=read(dsn,user,instance,goal,**scope)
    assert pending.snapshot.pending_feedback_review and not pending.snapshot.reviewable
    assert pending.review_state=="REASSESSMENT_REQUIRED" and pending.accepted_recommendation is None
    assert pending.snapshot.recommendation=="REASSESS_EVIDENCE"
    assert not pending.snapshot.adverse_feedback_present
    strategy=_read(dsn,user,instance,goal)
    assert strategy.pending_feedback_review and strategy.next_review=="REASSESS_EVIDENCE"
    assert strategy.recommendation_review_id is None

    approval,result=answer(dsn,user,instance,feedback_conv,APPROVE_FEEDBACK)
    assert "Strategy feedback reviewed" in result.text
    assert call(dsn,respond_to_user_text,actor(user),approval.turn_id,NoModel()).replayed
    assert _counts(dsn,goal)==(2,1,0)
    view=read(dsn,user,instance,goal,**scope)
    assert not view.snapshot.pending_feedback_review and view.snapshot.reviewable
    assert view.snapshot.adverse_feedback_present and view.snapshot.recommendation=="REVIEW_ALTERNATIVES"
    assert view.review_state=="REASSESSMENT_REQUIRED" and view.accepted_recommendation is None
    review,=view.snapshot.strategy_reviews
    assert review.feedback=="DISCOMFORT" and review.outcome=="MET"
    assert review.selection_id==selection and review.outcome_assessment_id==outcome.entity_id
    _,unaccepted=answer(dsn,user,instance,uuid4(),_support(goal))
    assert "requires reassessment" in unaccepted.text
    assert "Review alternatives before continuing" not in unaccepted.text
    accept(dsn,user,instance,command(dsn,user,instance,conv,goal,view))
    _,advice=answer(dsn,user,instance,uuid4(),_support(goal))
    assert "Review alternatives before continuing this approach." in advice.text
    assert "What has been getting in the way?" in advice.text
    assert ("limited evidence window" in advice.text)==scoped
    assert "No strategy or procedure has been changed" in advice.text
    assert call(dsn,list_goals,actor(user),instance)==before

    # Withdrawal of the accepted feedback cannot revive the older helpful review.
    saved=link_memory(dsn,user,instance,feedback_conv,source.turn_id)
    invalidate(dsn,user,instance,saved,"EXPIRE")
    withdrawn=read(dsn,user,instance,goal,**scope)
    assert withdrawn.review_state=="REASSESSMENT_REQUIRED"
    assert withdrawn.snapshot.pending_feedback_review and withdrawn.accepted_recommendation is None
    _,stale=answer(dsn,user,instance,uuid4(),_support(goal))
    assert "requires reassessment" in stale.text
    assert "Review alternatives before continuing" not in stale.text
    assert _counts(dsn,goal)==(2,1,0)


@pytest.mark.parametrize("mode",["undelivered","topic_switch","new_session","reselected",
                                 "withdrawn","newer_review"])
def test_feedback_approval_requires_current_adjacent_delivered_proposal(dsn,mode):
    import psycopg
    from test_mvp06a_goal_conversation import answer
    from test_mvp06b_guided_procedures import CasualModel
    from test_strategy_effectiveness import _selection,_review,_accept,_read
    from workflow_evidence_helpers import link_memory,invalidate
    user,instance,conv,goal,first,second,selection,window,outcome,_,old_review=_fixture(dsn)
    feedback_conv=uuid4()
    source,_=answer(dsn,user,instance,feedback_conv,_text(goal),deliver=mode!="undelivered")
    approval_conv=feedback_conv
    if mode=="topic_switch":
        answer(dsn,user,instance,feedback_conv,"Let's discuss gardening.",model=CasualModel())
    elif mode=="new_session":
        approval_conv=uuid4()
    elif mode=="reselected":
        _selection(dsn,user,instance,conv,goal,second)
    elif mode=="withdrawn":
        invalidate(dsn,user,instance,link_memory(dsn,user,instance,feedback_conv,source.turn_id),"EXPIRE")
    elif mode=="newer_review":
        later=_review(dsn,user,instance,conv,goal,first,selection,window,outcome.entity_id,
            feedback="MIXED",barrier="CONTEXT_CONSTRAINT",previous=old_review.entity_id)
        _accept(dsn,user,instance,later)
    _,reply=answer(dsn,user,instance,approval_conv,APPROVE_FEEDBACK)
    assert "Strategy feedback reviewed" not in reply.text
    assert ("no current delivered" in reply.text or "requires reassessment" in reply.text)
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute(
            "SELECT count(*) FROM goal_strategy_effectiveness_reviews WHERE source_turn_id=%s",
            (source.turn_id,)).fetchone()==(0,)
        assert conn.execute(
            "SELECT count(*) FROM goal_strategy_feedback_drafts WHERE source_turn_id=%s",
            (source.turn_id,)).fetchone()==(1,)
    if mode=="reselected":
        assert not _read(dsn,user,instance,goal).pending_feedback_review
    elif mode=="newer_review":
        assert not _read(dsn,user,instance,goal).pending_feedback_review
    else:
        assert _read(dsn,user,instance,goal).pending_feedback_review


def test_typed_review_cannot_reclassify_a_captured_report(dsn):
    import psycopg
    from test_mvp06a_goal_conversation import answer
    from test_phase3_goals import actor,call,authorize
    from test_goal_dependency_readiness import version
    from persona_agent.goal_contracts import ReviewStrategyEffectivenessCommand
    from persona_agent.strategy_effectiveness import review_strategy_effectiveness
    from persona_agent.runtime import PermissionDenied
    user,instance,conv,goal,first,second,selection,window,outcome,_,old_review=_fixture(dsn)
    feedback_conv=uuid4()
    source,_=answer(dsn,user,instance,feedback_conv,_text(goal))
    forged=ReviewStrategyEffectivenessCommand(instance_id=instance,expected_generation=1,
        idempotency_key=uuid4().hex,conversation_id=feedback_conv,evidence_turn_id=source.turn_id,
        evidence_quote=_text(goal),goal_id=goal,expected_goal_version=version(dsn,user,instance,goal),
        selection_id=selection,strategy_id=first,window=window,outcome_assessment_id=outcome.entity_id,
        expected_previous_review_id=old_review.entity_id,feedback="HELPFUL",barrier="NONE")
    with pytest.raises(PermissionDenied,match="exact classification and window"):
        call(dsn,review_strategy_effectiveness,actor(user),authorize(dsn,user,instance,forged))
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT count(*) FROM goal_strategy_effectiveness_reviews WHERE goal_id=%s",
                            (goal,)).fetchone()==(1,)


def test_feedback_without_reviewed_window_does_not_invent_outcome(dsn):
    pytest.importorskip("psycopg")
    import psycopg
    from test_strategy_effectiveness import _setup,_counts
    from test_mvp06a_goal_conversation import answer
    user,instance,conv,goal,*_=_setup(dsn)
    source,reply=answer(dsn,user,instance,uuid4(),_text(goal))
    assert "need a current reviewed outcome window" in reply.text
    assert APPROVE_FEEDBACK not in reply.text
    assert _counts(dsn,goal)==(0,1,0)
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute(
            """SELECT window_start_at,window_end_at,outcome_assessment_id,feedback
               FROM goal_strategy_feedback_drafts WHERE source_turn_id=%s""",
            (source.turn_id,)).fetchone()==(None,None,None,"DISCOMFORT")


def test_leased_cognition_reflects_feedback_without_accepting_it(dsn):
    import psycopg
    from test_mvp06a_goal_conversation import answer
    from test_mvp06b_guided_procedures import CasualModel
    from test_phase3_goals import actor,call
    from test_phase2_cognition import platform,claim
    from test_p2f12_contextual_expectations import available_cognitive_slots
    from test_strategy_effectiveness import _counts
    from persona_agent.cognitive_contracts import COGNITIVE_RESOURCE
    from persona_agent.cognitive_engine import schedule_cognition,run_cognition,list_cognitive_proposals
    from persona_agent.operation_scheduler import configure_resource_pool
    from persona_agent.conversation_contracts import ModelReply
    from workflow_evidence_helpers import link_memory,invalidate
    user,instance,conv,goal,*_=_fixture(dsn)
    feedback_conv=uuid4()
    source,_=answer(dsn,user,instance,feedback_conv,_text(goal))
    answer(dsn,user,instance,feedback_conv,"Let's discuss gardening.",model=CasualModel())
    class FeedbackModel:
        calls=0
        def generate(self,messages):
            self.calls+=1
            assert "Distinguish reported strategy experience from Goal outcome or causal effectiveness" in messages[0].content
            item,=json.loads(messages[-1].content)
            assert item["turn_id"]==str(source.turn_id) and item["user"]==_text(goal)
            return ModelReply(model_id="feedback-reflection-fixture",text=json.dumps({"proposals":[{
                "kind":"QUESTION","subject":"CONVERSATION","temporal_scope":"CURRENT",
                "content":"What aspect of the reported approach felt uncomfortable?",
                "source_turn_id":item["turn_id"],"evidence_quote":"made me uncomfortable",
                "confidence":0.7,"trigger_text":None,"expiry_days":None,
            }]}))
    with psycopg.connect(dsn,autocommit=True) as conn:
        exists=conn.execute(
            "SELECT 1 FROM execution_resource_pools WHERE resource_key=%s",(COGNITIVE_RESOURCE,)).fetchone()
    if exists is None:
        call(dsn,configure_resource_pool,COGNITIVE_RESOURCE,capacity_units=3,p0_reserved_units=1)
    with available_cognitive_slots(dsn,user,instance,1):
        staged=call(dsn,schedule_cognition,platform(user),feedback_conv,instance,1,
                    min_closed_turns=1,max_turns=8)
        assert staged is not None and (staged.start_sequence,staged.end_sequence)==(1,1)
        lease=claim(dsn)
        assert lease.operation_id==staged.operation_id
        model=FeedbackModel()
        result=call(dsn,run_cognition,lease,model)
        assert model.calls==1 and result.reflection_count==1 and result.intention_count==0
    proposal,=call(dsn,list_cognitive_proposals,actor(user),instance)
    assert proposal["evidence_turn_id"]==source.turn_id
    assert proposal["epistemic_status"]=="MODEL_INTERPRETED" and proposal["review_status"]=="PROPOSED"
    assert _counts(dsn,goal)==(1,1,0)
    saved=link_memory(dsn,user,instance,feedback_conv,source.turn_id)
    invalidate(dsn,user,instance,saved,"EXPIRE")
    assert call(dsn,list_cognitive_proposals,actor(user),instance)==()
