"""MVP-06A: real PostgreSQL, bounded goal proposal and exact delivered approval."""
from uuid import uuid4

import pytest

from persona_agent.goal_conversation_contracts import parse_goal_dialogue,APPROVE,REJECT,ROUTE_ID

WALK="Set a goal to walk three times a week."
CHANGE="Change this goal to walk twice a week."
BROAD="My goal is to eat fewer sweets."
CRITERION="For this goal, success means at most two sweets per week."


@pytest.mark.parametrize("text,kind",[
    (WALK,"PROPOSE"),(CHANGE,"REFINE"),(BROAD,"PROPOSE"),(CRITERION,"CRITERION"),
    (APPROVE,"APPROVE"),(REJECT,"REJECT"),
    ("I want to walk three times a week.",None),
    ("I might set a goal to walk three times a week.",None),
    ("What if I set a goal to walk three times a week?",None),
    ("Yes.",None),("Approve this goal?",None),
    ('"Approve this goal."',None),
    ("Set a goal to walk and eat fewer sweets.",None),
    ("Set a goal to walk three times a week. Do it now.",None),
    ("My goal is to walk more, but maybe not.",None),
])
def test_bounded_goal_dialogue(text,kind):
    parsed=parse_goal_dialogue(text)
    assert (parsed.kind if parsed else None)==kind


def test_weekly_goal_and_explicit_criterion():
    parsed=parse_goal_dialogue(WALK)
    assert parsed.outcome=="Walk 3 times per week"
    assert parsed.criterion=="Complete at least 3 walks per week"
    assert parse_goal_dialogue(BROAD).criterion is None
    explicit=parse_goal_dialogue("Set a goal to eat fewer sweets; success means at most two sweets per week.")
    assert explicit.criterion=="at most two sweets per week"


def helpers():
    pytest.importorskip("psycopg")
    from test_phase3_goals import actor,call,seed,turn
    return actor,call,seed,turn


class NoModel:
    def generate(self,messages):
        raise AssertionError("bounded goal dialogue should not invoke inference")


class MisleadingModel:
    def __init__(self):
        self.calls=0
    def generate(self,messages):
        from persona_agent.conversation_contracts import ModelReply
        self.calls+=1
        return ModelReply("untrusted-test","Your goal is already saved and all tasks are complete.")


def answer(dsn,user,instance,conv,text,*,deliver=True,generation=1,model=None):
    from persona_agent.response_orchestrator import respond_to_user_text
    from persona_agent.conversation import acknowledge_text_delivery
    actor,call,_,turn=helpers()
    request=turn(dsn,user,instance,conv,text,generation=generation)
    reply=call(dsn,respond_to_user_text,actor(user),request.turn_id,model or NoModel())
    if deliver:
        call(dsn,acknowledge_text_delivery,actor(user),reply.response_id)
    return request,reply


def candidates(dsn,user,instance):
    from persona_agent.goal_conversation import list_goal_candidates
    actor,call,_,_=helpers()
    return call(dsn,list_goal_candidates,actor(user),instance)


def goals(dsn,user,instance):
    from persona_agent.goal_state import list_goals
    actor,call,_,_=helpers()
    return call(dsn,list_goals,actor(user),instance)


def test_refinement_and_separate_approval_atomic_and_idempotent(dsn):
    import psycopg
    from persona_agent.response_orchestrator import respond_to_user_text
    from persona_agent.goal_delegation_contracts import weekly_walk_target
    actor,call,seed,_=helpers()
    user,instance,_=seed(dsn)
    conv=uuid4()
    source,proposal=answer(dsn,user,instance,conv,WALK)
    assert proposal.model_id==ROUTE_ID and APPROVE in proposal.text
    first,=candidates(dsn,user,instance)
    assert first.status=="PENDING" and first.approval_available
    assert first.source_turn_id==source.turn_id and first.proposal_response_id==proposal.response_id
    assert goals(dsn,user,instance)==()
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT count(*) FROM operations WHERE user_id=%s AND instance_id=%s",
                            (user,instance)).fetchone()==(0,)
    revised,second=answer(dsn,user,instance,conv,CHANGE)
    current,old=candidates(dsn,user,instance)
    assert current.goal_id==old.goal_id==first.goal_id
    assert (current.version,old.version,old.status)==(2,1,"SUPERSEDED")
    assert current.source_turn_id==revised.turn_id
    assert "Walk 2 times per week" in second.text and "Walk 3 times" not in second.text
    assert goals(dsn,user,instance)==()
    approval,activated=answer(dsn,user,instance,conv,APPROVE)
    assert activated.text.startswith("Goal approved: Walk 2 times per week.")
    root,=goals(dsn,user,instance)
    assert root.goal_id==first.goal_id and root.version==1
    assert root.creation_authority=="USER_APPROVED" and root.parent_goal_id is None
    assert weekly_walk_target(root.desired_outcome,root.success_criterion)==2
    latest,old=candidates(dsn,user,instance)
    assert latest.status=="APPROVED" and latest.decision_turn_id==approval.turn_id
    replay=call(dsn,respond_to_user_text,actor(user),approval.turn_id,NoModel())
    assert replay.replayed and replay.response_id==activated.response_id
    _,repeat=answer(dsn,user,instance,conv,APPROVE)
    assert "no current goal proposal" in repeat.text
    assert len(goals(dsn,user,instance))==1
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute(
            "SELECT count(*) FROM events WHERE instance_id=%s AND event_type='goal.created.v1'",
            (instance,),
        ).fetchone()==(1,)
        assert conn.execute(
            """SELECT count(*) FROM command_receipts
               WHERE instance_id=%s AND command_type='goal.create.conversational.v1'""",
            (instance,),
        ).fetchone()==(1,)
        assert conn.execute(
            """SELECT count(*) FROM events e JOIN outbox o USING(event_id)
               WHERE e.instance_id=%s AND e.event_type='goal.conversation_candidate.approved.v1'""",
            (instance,),
        ).fetchone()==(1,)


def test_missing_criterion_and_rejection_preserve_history(dsn):
    _,_,seed,_=helpers()
    user,instance,_=seed(dsn)
    conv=uuid4()
    source,draft=answer(dsn,user,instance,conv,BROAD)
    assert "Nothing is active yet" in draft.text and APPROVE not in draft.text
    first,=candidates(dsn,user,instance)
    assert first.success_criterion is None and not first.approval_available
    criterion,reply=answer(dsn,user,instance,conv,CRITERION)
    latest,old=candidates(dsn,user,instance)
    assert latest.source_turn_id==source.turn_id and latest.proposal_turn_id==criterion.turn_id
    assert latest.success_criterion=="at most two sweets per week" and latest.approval_available
    assert APPROVE in reply.text and old.status=="SUPERSEDED"
    rejected,response=answer(dsn,user,instance,conv,REJECT)
    assert response.text=="I won't activate that goal."
    assert candidates(dsn,user,instance)[0].decision_turn_id==rejected.turn_id
    assert candidates(dsn,user,instance)[0].status=="REJECTED"
    answer(dsn,user,instance,conv,APPROVE)
    assert goals(dsn,user,instance)==()


def test_approval_without_success_criterion_is_not_activation(dsn):
    _,_,seed,_=helpers()
    user,instance,_=seed(dsn)
    conv=uuid4()
    answer(dsn,user,instance,conv,BROAD)
    _,reply=answer(dsn,user,instance,conv,APPROVE)
    assert "success criterion" in reply.text
    assert goals(dsn,user,instance)==()
    assert candidates(dsn,user,instance)[0].status=="SUPERSEDED"


@pytest.mark.parametrize("intervening",["Yes.","Let's talk about gardening.","I want to walk more."])
def test_unrelated_or_ambiguous_reply_retires_approval(dsn,intervening):
    actor,call,seed,turn=helpers()
    user,instance,_=seed(dsn)
    conv=uuid4()
    answer(dsn,user,instance,conv,WALK)
    turn(dsn,user,instance,conv,intervening)
    assert candidates(dsn,user,instance)[0].status=="SUPERSEDED"
    _,reply=answer(dsn,user,instance,conv,APPROVE)
    assert "no current goal proposal" in reply.text
    assert goals(dsn,user,instance)==()


def test_undelivered_proposal_cannot_be_approved(dsn):
    _,_,seed,_=helpers()
    user,instance,_=seed(dsn)
    conv=uuid4()
    answer(dsn,user,instance,conv,WALK,deliver=False)
    assert not candidates(dsn,user,instance)[0].approval_available
    _,reply=answer(dsn,user,instance,conv,APPROVE)
    assert "no current goal proposal" in reply.text
    assert goals(dsn,user,instance)==()


def test_scope_and_persona_switch_invalidate_approval(dsn):
    from persona_agent.lifecycle import SwitchPersonaCommand,switch_persona
    from persona_agent.runtime import StaleSelection,PermissionDenied
    from persona_agent.goal_conversation import list_goal_candidates
    actor,call,seed,_=helpers()
    user,instance,other=seed(dsn,alternate=True)
    foreign,foreign_instance,_=seed(dsn)
    conv=uuid4()
    answer(dsn,user,instance,conv,WALK)
    _,reply=answer(dsn,user,instance,uuid4(),APPROVE)
    assert "no current goal proposal" in reply.text
    answer(dsn,foreign,foreign_instance,uuid4(),APPROVE)
    assert goals(dsn,foreign,foreign_instance)==()
    with pytest.raises(PermissionDenied):
        call(dsn,list_goal_candidates,actor(foreign),instance)
    call(dsn,switch_persona,actor(user),SwitchPersonaCommand(
        expected_instance_id=instance,target_instance_id=other,
        expected_generation=1,idempotency_key=str(uuid4()),
    ))
    with pytest.raises(StaleSelection):
        candidates(dsn,user,instance)
    answer(dsn,user,other,uuid4(),APPROVE,generation=2)
    assert goals(dsn,user,other)==()
    call(dsn,switch_persona,actor(user),SwitchPersonaCommand(
        expected_instance_id=other,target_instance_id=instance,
        expected_generation=2,idempotency_key=str(uuid4()),
    ))
    assert not candidates(dsn,user,instance)[0].approval_available
    answer(dsn,user,instance,conv,APPROVE,generation=3)
    assert goals(dsn,user,instance)==()


def test_model_output_cannot_approve_or_replace_proposal(dsn):
    from persona_agent.conversation import respond_to_text,acknowledge_text_delivery
    actor,call,seed,turn=helpers()
    user,instance,_=seed(dsn)
    conv=uuid4()
    gateway=MisleadingModel()
    request=turn(dsn,user,instance,conv,WALK)
    reply=call(dsn,respond_to_text,actor(user),request.turn_id,gateway)
    assert gateway.calls==1 and "Proposed goal:" in reply.text
    assert "already saved" not in reply.text and goals(dsn,user,instance)==()
    call(dsn,acknowledge_text_delivery,actor(user),reply.response_id)
    _,result=answer(dsn,user,instance,conv,APPROVE)
    assert result.text.startswith("Goal approved:") and len(goals(dsn,user,instance))==1


def test_typed_owner_cannot_bypass_candidate_approval(dsn):
    from persona_agent.goal_contracts import CreateGoalCommand,goal_action_approval_phrase
    from persona_agent.goal_state import create_goal
    from persona_agent.runtime import PermissionDenied
    actor,call,seed,turn=helpers()
    user,instance,_=seed(dsn)
    conv=uuid4()
    source,_=answer(dsn,user,instance,conv,WALK)
    first,=candidates(dsn,user,instance)
    command=CreateGoalCommand(
        instance_id=instance,expected_generation=1,idempotency_key=str(uuid4()),
        conversation_id=conv,evidence_turn_id=source.turn_id,evidence_quote=WALK,
        goal_id=first.goal_id,title=first.desired_outcome,desired_outcome=first.desired_outcome,
        success_criterion=first.success_criterion,horizon="OPEN",
    )
    approval=turn(dsn,user,instance,conv,goal_action_approval_phrase(command))
    command=command.model_copy(update={"approval_turn_id":approval.turn_id})
    with pytest.raises(PermissionDenied):
        call(dsn,create_goal,actor(user),command)
    assert goals(dsn,user,instance)==()


def test_concurrent_duplicate_approval_creates_one_goal(dsn):
    from concurrent.futures import ThreadPoolExecutor
    from persona_agent.response_orchestrator import respond_to_user_text
    from persona_agent.conversation_contracts import StaleConversation
    actor,call,seed,turn=helpers()
    user,instance,_=seed(dsn)
    conv=uuid4()
    answer(dsn,user,instance,conv,WALK)
    request=turn(dsn,user,instance,conv,APPROVE)
    def run():
        try:
            return call(dsn,respond_to_user_text,actor(user),request.turn_id,NoModel())
        except StaleConversation:
            # Competing commit can precede the second pending-anchor read.
            return call(dsn,respond_to_user_text,actor(user),request.turn_id,NoModel())
    with ThreadPoolExecutor(max_workers=2) as pool:
        a,b=list(pool.map(lambda _:run(),range(2)))
    assert a.response_id==b.response_id and len(goals(dsn,user,instance))==1


def test_expired_proposal_cannot_activate(dsn):
    import psycopg
    _,_,seed,_=helpers()
    user,instance,_=seed(dsn)
    conv=uuid4()
    source,_=answer(dsn,user,instance,conv,WALK)
    with psycopg.connect(dsn,autocommit=True) as conn:
        conn.execute("UPDATE conversation_turns SET created_at=clock_timestamp()-interval '2 days' WHERE turn_id=%s",
                     (source.turn_id,))
    assert not candidates(dsn,user,instance)[0].approval_available
    _,reply=answer(dsn,user,instance,conv,APPROVE)
    assert "no current goal proposal" in reply.text and goals(dsn,user,instance)==()

# P3-F2.2a: bounded natural capture and independent related Goal review.
RELATED="I want to eat fewer sweets and exercise more."
RELATED_WEEKLY="I'd like to eat fewer sweets and walk twice a week."


@pytest.mark.parametrize("text",[
    "I want to set a goal to eat fewer sweets.","I'd like to set a goal to exercise more.",
    "I'd like to create a goal to eat less sweets.","Success means at most two sweets per week.",
])
def test_natural_goal_or_criterion_capture(text):
    parsed=parse_goal_dialogue(text)
    assert parsed.kind==("CRITERION" if text.startswith("Success") else "PROPOSE")


@pytest.mark.parametrize("text",[
    RELATED,RELATED_WEEKLY,"My goals are to eat fewer sweets and exercise more.",
    "Please set related goals to walk twice a week and sleep better.",
])
def test_related_outcomes_have_separate_drafts(text):
    parsed=parse_goal_dialogue(text)
    assert parsed.kind=="PROPOSE_GROUP" and len(parsed.drafts)==2
    assert parsed.drafts[0].outcome!=parsed.drafts[1].outcome
    assert all(1<=len(d.outcome)<=120 for d in parsed.drafts)


@pytest.mark.parametrize("text",[
    "I want to write and publish a report.",
    "I want to eat fewer sweets and buy a treadmill.",
    "Maybe I want to eat fewer sweets and exercise more.",
    "I want to eat fewer sweets or exercise more.",
    "I want to eat fewer sweets and eat fewer sweets.",
    "My goals are to eat fewer sweets and exercise more and sleep better and read more and drink more water.",
    "I want to eat fewer sweets and exercise more?",
    "I don't want to eat fewer sweets and exercise more.",
    "Set a goal to walk and eat fewer sweets.",
    "I want to walk three times a week.",
])
def test_related_capture_abstains_instead_of_guessing(text):
    assert parse_goal_dialogue(text) is None


@pytest.mark.parametrize("prefix",["I want to","I'd like to"])
@pytest.mark.parametrize("outcome",[
    "eat fewer sweets","eat less sweets","eat less sugar","exercise more",
    "work out more","workout more","work out","workout","read more",
    "sleep better","drink more water","eat healthier","cook more meals at home",
    "walk three times a week",
])
def test_standalone_wishes_preserve_conversational_intent_route(prefix,outcome):
    # Regression: MVP-01A intent continuity and MVP-01C pending acts
    # must not be bypassed just because a desire matches a habit phrase.
    assert parse_goal_dialogue(f"{prefix} {outcome}.") is None


def test_explicit_natural_single_goal_keeps_separate_approval(dsn):
    _,_,seed,_=helpers()
    user,instance,_=seed(dsn)
    conv=uuid4()
    _,draft=answer(dsn,user,instance,conv,"I'd like to set a goal to exercise more.")
    assert "Draft goal: exercise more" in draft.text
    assert goals(dsn,user,instance)==()
    _,reply=answer(dsn,user,instance,conv,"Success means three exercise sessions per week.")
    assert APPROVE in reply.text
    assert goals(dsn,user,instance)==()
    answer(dsn,user,instance,conv,APPROVE)
    goal,=goals(dsn,user,instance)
    assert goal.desired_outcome=="exercise more"
    assert goal.related_group_id is None
    assert goal.success_criterion=="three exercise sessions per week"


def test_related_goals_approved_individually_and_linked_not_dependent(dsn):
    import psycopg
    from persona_agent.response_orchestrator import respond_to_user_text
    actor,call,seed,_=helpers()
    user,instance,_=seed(dsn)
    conv=uuid4()
    source,reply=answer(dsn,user,instance,conv,RELATED_WEEKLY)
    assert "Goal 1 of 2." in reply.text and "eat fewer sweets" in reply.text
    first,=candidates(dsn,user,instance)
    assert first.related_position==1 and first.related_count==2
    assert first.source_turn_id==source.turn_id and not first.approval_available
    assert goals(dsn,user,instance)==()
    criterion,clarified=answer(dsn,user,instance,conv,"Success means at most two sweets per week.")
    assert APPROVE in clarified.text and "Goal 1 of 2." in clarified.text
    approval,next_draft=answer(dsn,user,instance,conv,APPROVE)
    assert "Previous goal approved." in next_draft.text and "Goal 2 of 2." in next_draft.text
    assert "Walk 2 times per week" in next_draft.text
    one,=goals(dsn,user,instance)
    assert one.goal_id==first.goal_id and one.related_group_id==first.related_group_id
    assert one.related_position==1 and one.parent_goal_id is None
    assert one.success_criterion=="at most two sweets per week"
    pending=[r for r in candidates(dsn,user,instance) if r.status=="PENDING"]
    assert len(pending)==1
    second=pending[0]
    assert second.goal_id!=one.goal_id and second.related_position==2
    assert second.related_group_id==one.related_group_id and second.source_turn_id==source.turn_id
    replay=call(dsn,respond_to_user_text,actor(user),approval.turn_id,NoModel())
    assert replay.replayed and replay.response_id==next_draft.response_id
    assert len(goals(dsn,user,instance))==1
    answer(dsn,user,instance,conv,APPROVE)
    both=sorted(goals(dsn,user,instance),key=lambda g:g.related_position)
    assert [g.related_position for g in both]==[1,2]
    assert len({g.goal_id for g in both})==2
    assert all(g.related_group_id==first.related_group_id and g.parent_goal_id is None for g in both)
    assert both[1].success_criterion=="Complete at least 2 walks per week"
    assert all(g.version==1 and g.status=="ACTIVE" for g in both)
    with psycopg.connect(dsn,autocommit=True) as conn:
        for table in ("goal_tasks","operations"):
            assert conn.execute(f"SELECT count(*) FROM {table} WHERE user_id=%s AND instance_id=%s",
                                (user,instance)).fetchone()==(0,)


def test_related_goal_decline_advances_without_approving_other(dsn):
    _,_,seed,_=helpers()
    user,instance,_=seed(dsn)
    conv=uuid4()
    answer(dsn,user,instance,conv,RELATED_WEEKLY)
    _,next_draft=answer(dsn,user,instance,conv,REJECT)
    assert "Previous goal declined." in next_draft.text and "Goal 2 of 2." in next_draft.text
    assert goals(dsn,user,instance)==()
    answer(dsn,user,instance,conv,APPROVE)
    only,=goals(dsn,user,instance)
    assert only.related_position==2 and only.desired_outcome=="Walk 2 times per week"
    assert {r.status for r in candidates(dsn,user,instance)}=={"APPROVED","REJECTED"}


@pytest.mark.parametrize("interruption",["undelivered","topic_change","expired","withdrawn"])
def test_related_draft_cannot_continue_stale_group(dsn,interruption):
    import psycopg
    from workflow_evidence_helpers import link_memory,invalidate
    actor,call,seed,turn=helpers()
    user,instance,_=seed(dsn)
    conv=uuid4()
    source,_=answer(dsn,user,instance,conv,RELATED_WEEKLY)
    # First is declined; second gets its own fresh delivery challenge.
    answer(dsn,user,instance,conv,REJECT,deliver=interruption!="undelivered")
    if interruption=="topic_change":
        turn(dsn,user,instance,conv,"Let's discuss Nginx.")
    elif interruption=="expired":
        with psycopg.connect(dsn,autocommit=True) as conn:
            conn.execute("UPDATE conversation_turns SET created_at=clock_timestamp()-interval '2 days' WHERE turn_id=%s",
                         (source.turn_id,))
    elif interruption=="withdrawn":
        saved=link_memory(dsn,user,instance,conv,source.turn_id)
        invalidate(dsn,user,instance,saved,"EXPIRE")
    _,reply=answer(dsn,user,instance,conv,APPROVE)
    assert "no current goal proposal" in reply.text
    assert goals(dsn,user,instance)==()


def test_refined_criterion_withdrawal_invalidates_approved_goal_origin(dsn):
    from test_phase3_goals import alignment_projection
    from workflow_evidence_helpers import link_memory,invalidate
    actor,call,seed,_=helpers()
    user,instance,_=seed(dsn)
    conv=uuid4()
    answer(dsn,user,instance,conv,RELATED)
    criterion,_=answer(dsn,user,instance,conv,"Success means at most two sweets per week.")
    saved=link_memory(dsn,user,instance,conv,criterion.turn_id)
    answer(dsn,user,instance,conv,APPROVE)
    first,=goals(dsn,user,instance)
    assert alignment_projection(dsn,user,instance,first.goal_id)[:2]==("ELIGIBLE","VALIDATED")
    invalidate(dsn,user,instance,saved,"EXPIRE")
    assert alignment_projection(dsn,user,instance,first.goal_id)[:2]==("REVIEW","SOURCE_UNVERIFIED")
    assert goals(dsn,user,instance)[0].status=="ACTIVE"

# P3-F2.2b.1 — convert current semantic discussion cues only on request.
CONTEXT_REQUEST="Let's make that a goal."


@pytest.mark.parametrize("text",[
    CONTEXT_REQUEST,"Please make this a goal.","Could we turn that into a goal?",
    "Can we make this a goal?","Let’s turn this into a goal.",
])
def test_contextual_goal_request_is_not_approval(text):
    assert parse_goal_dialogue(text).kind=="CONTEXTUAL_PROPOSE"


@pytest.mark.parametrize("text",[
    "Maybe we could make that a goal.","What if we make that a goal?",
    "Don't make that a goal.","Yes, that sounds good.","Make that a goal and do it.",
])
def test_contextual_request_abstains_on_ambiguity(text):
    assert parse_goal_dialogue(text) is None


@pytest.mark.parametrize("text,label,status,expected",[
    ("I want to learn conversational Portuguese.","learn conversational Portuguese","RULE_INFERRED",
     "learn conversational Portuguese"),
    ("Lately I've been thinking about walking more.","walking more","MODEL_PROPOSED","walking more"),
    ("Lately I've been thinking about learning Portuguese.","Lately I've been thinking about learning Portuguese.",
     "MODEL_PROPOSED","learning Portuguese"),
    ("Maybe I should reduce sweets.","reduce sweets","MODEL_PROPOSED",None),
    ("I want to walk more but not now.","walk more but not now","RULE_INFERRED",None),
    ("I want to read and publish a report.","read and publish a report","RULE_INFERRED",None),
    ("I want to learn Portuguese.","invented goal","RULE_INFERRED",None),
    ("Set a goal to read more.","read more","RULE_INFERRED",None),
])
def test_contextual_outcome_remains_exact_source_grounded(text,label,status,expected):
    from persona_agent.goal_contextual_capture import contextual_outcome
    assert contextual_outcome(text,label,status)==expected


def test_contextual_outcome_import_does_not_require_psycopg():
    """Catch dependency regressions even in the PostgreSQL-enabled suite."""
    import subprocess
    import sys

    code = """
import sys
import importlib.abc

class RejectPsycopg(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname == "psycopg" or fullname.startswith("psycopg."):
            raise ImportError("pure contextual contract must not import Psycopg")
        return None

sys.meta_path.insert(0, RejectPsycopg())
from persona_agent.goal_contextual_capture import contextual_outcome
assert contextual_outcome(
    "I want to learn conversational Portuguese.",
    "learn conversational Portuguese",
    "RULE_INFERRED",
) == "learn conversational Portuguese"
assert "psycopg" not in sys.modules
"""
    subprocess.run([sys.executable, "-c", code], check=True, timeout=15)


class OrdinaryDiscussionModel:
    def __init__(self):
        self.calls=0
    def generate(self,messages):
        from persona_agent.conversation_contracts import ModelReply
        self.calls+=1
        return ModelReply("contextual-discussion-test","We can discuss what would make this practical.")


@pytest.mark.parametrize("model_assisted",[False,True])
def test_contextual_objective_adoption_reuses_existing_intent_signal(dsn,model_assisted):
    import psycopg
    from persona_agent.response_orchestrator import respond_to_user_text
    from test_mvp01b_model_intent import EnrichedModel,candidate
    actor,call,seed,_=helpers()
    user,instance,_=seed(dsn)
    conv=uuid4()
    source_text=("Lately I've been thinking about learning Portuguese."
                 if model_assisted else "I want to learn conversational Portuguese.")
    model=(EnrichedModel(candidate(quote=source_text)) if model_assisted
           else OrdinaryDiscussionModel())
    source,reply=answer(dsn,user,instance,conv,source_text,model=model)
    assert goals(dsn,user,instance)==() and candidates(dsn,user,instance)==()
    if model_assisted:
        assert model.enriched_calls==1 and model.plain_calls==0
    else:
        assert model.calls==1
    request,draft=answer(dsn,user,instance,conv,CONTEXT_REQUEST)
    assert "Draft goal:" in draft.text and "Portuguese" in draft.text and APPROVE not in draft.text
    first,=candidates(dsn,user,instance)
    assert first.contextual_signal_id==first.contextual_reference_signal_id
    assert first.contextual_request_turn_id==request.turn_id
    assert first.source_turn_id==source.turn_id and first.success_criterion is None
    assert goals(dsn,user,instance)==()
    _,proposed=answer(dsn,user,instance,conv,"Success means finish ten conversation exercises.")
    assert APPROVE in proposed.text
    latest,old=candidates(dsn,user,instance)
    assert latest.contextual_signal_id==old.contextual_signal_id==first.contextual_signal_id
    assert latest.contextual_request_turn_id==request.turn_id
    approval,approved=answer(dsn,user,instance,conv,APPROVE)
    only,=goals(dsn,user,instance)
    assert only.goal_id==first.goal_id and only.creation_authority=="USER_APPROVED"
    assert only.success_criterion=="finish ten conversation exercises"
    assert only.parent_goal_id is None
    replay=call(dsn,respond_to_user_text,actor(user),approval.turn_id,NoModel())
    assert replay.replayed and replay.response_id==approved.response_id
    assert len(goals(dsn,user,instance))==1
    with psycopg.connect(dsn,autocommit=True) as conn:
        pins=conn.execute(
            """SELECT source_turn_ids FROM conversation_response_raw_lineage
               WHERE response_id=%s""",(draft.response_id,)).fetchone()[0]
        assert source.turn_id in pins and request.turn_id in pins
        for table in ("goal_tasks","operations"):
            assert conn.execute(f"SELECT count(*) FROM {table} WHERE user_id=%s AND instance_id=%s",
                                (user,instance)).fetchone()==(0,)


def test_contextual_goal_follows_one_explicitly_linked_request(dsn):
    _,_,seed,_=helpers()
    user,instance,_=seed(dsn)
    conv=uuid4()
    source,_=answer(dsn,user,instance,conv,"I want to learn conversational Portuguese.",
                    model=OrdinaryDiscussionModel())
    reference,_=answer(dsn,user,instance,conv,"Could we plan the next step?",
                       model=OrdinaryDiscussionModel())
    _,draft=answer(dsn,user,instance,conv,CONTEXT_REQUEST)
    first,=candidates(dsn,user,instance)
    assert "Portuguese" in draft.text and first.source_turn_id==source.turn_id
    assert first.contextual_reference_signal_id!=first.contextual_signal_id
    assert goals(dsn,user,instance)==()


@pytest.mark.parametrize("case",["ambiguous","correction","topic","undelivered","foreign","withdrawn",
                                 "ungrounded_model","hypothetical","expired"])
def test_contextual_goal_abstains_without_unique_current_reference(dsn,case):
    import psycopg
    from test_mvp01b_model_intent import EnrichedModel,candidate
    from workflow_evidence_helpers import link_memory,invalidate
    actor,call,seed,turn=helpers()
    user,instance,_=seed(dsn)
    conv=uuid4()
    text="I want to learn conversational Portuguese."
    model=OrdinaryDiscussionModel()
    if case=="ungrounded_model":
        text="Lately I've been thinking about learning Portuguese."
        model=EnrichedModel(candidate(quote="invented objective"))
    elif case=="hypothetical":
        text="What if I wanted to learn Portuguese?"
    source,_=answer(dsn,user,instance,conv,text,model=model,deliver=case!="undelivered")
    if case=="ambiguous":
        answer(dsn,user,instance,conv,"I want to improve my drawing.",model=OrdinaryDiscussionModel())
    elif case=="correction":
        answer(dsn,user,instance,conv,"Actually, I meant Spanish.",model=OrdinaryDiscussionModel())
    elif case=="topic":
        answer(dsn,user,instance,conv,"Let's discuss Nginx.",model=OrdinaryDiscussionModel())
    elif case=="foreign":
        conv=uuid4()
    elif case=="withdrawn":
        saved=link_memory(dsn,user,instance,conv,source.turn_id)
        invalidate(dsn,user,instance,saved,"EXPIRE")
    elif case=="expired":
        with psycopg.connect(dsn,autocommit=True) as conn:
            conn.execute("UPDATE conversation_turns SET created_at=clock_timestamp()-interval '2 days' WHERE turn_id=%s",
                         (source.turn_id,))
    _,reply=answer(dsn,user,instance,conv,CONTEXT_REQUEST)
    assert "Please restate" in reply.text
    assert goals(dsn,user,instance)==() and candidates(dsn,user,instance)==()


def test_contextual_request_withdrawal_survives_criterion_revision(dsn):
    from workflow_evidence_helpers import link_memory,invalidate
    from test_phase3_goals import alignment_projection
    _,_,seed,_=helpers()
    user,instance,_=seed(dsn)
    conv=uuid4()
    answer(dsn,user,instance,conv,"I want to learn conversational Portuguese.",
           model=OrdinaryDiscussionModel())
    request,_=answer(dsn,user,instance,conv,CONTEXT_REQUEST)
    saved=link_memory(dsn,user,instance,conv,request.turn_id)
    answer(dsn,user,instance,conv,"Success means finish ten conversation exercises.")
    answer(dsn,user,instance,conv,APPROVE)
    goal,=goals(dsn,user,instance)
    assert alignment_projection(dsn,user,instance,goal.goal_id)[:2]==("ELIGIBLE","VALIDATED")
    invalidate(dsn,user,instance,saved,"EXPIRE")
    assert alignment_projection(dsn,user,instance,goal.goal_id)[:2]==("REVIEW","SOURCE_UNVERIFIED")
    assert goals(dsn,user,instance)[0].status=="ACTIVE"

def test_contextual_draft_withdrawal_fences_undelivered_response(dsn):
    from persona_agent.conversation import acknowledge_text_delivery
    from persona_agent.conversation_contracts import InvalidatedResponse
    from workflow_evidence_helpers import link_memory,invalidate
    actor,call,seed,_=helpers()
    user,instance,_=seed(dsn)
    conv=uuid4()
    source,_=answer(dsn,user,instance,conv,"I want to learn conversational Portuguese.",
                    model=OrdinaryDiscussionModel())
    saved=link_memory(dsn,user,instance,conv,source.turn_id)
    _,draft=answer(dsn,user,instance,conv,CONTEXT_REQUEST,deliver=False)
    assert "Draft goal:" in draft.text
    invalidate(dsn,user,instance,saved,"EXPIRE")
    with pytest.raises(InvalidatedResponse):
        call(dsn,acknowledge_text_delivery,actor(user),draft.response_id)
    assert goals(dsn,user,instance)==()
    _,reply=answer(dsn,user,instance,conv,APPROVE)
    assert "no current goal proposal" in reply.text and goals(dsn,user,instance)==()

# P3-F2.2b.2: optional model-recommended Goal drafts, not commitments.
SUGGESTION_SOURCE="I want to learn conversational Portuguese."


@pytest.mark.parametrize("source,quote,confidence,expected",[
    (SUGGESTION_SOURCE,SUGGESTION_SOURCE,0.92,"learn conversational Portuguese"),
    (SUGGESTION_SOURCE,SUGGESTION_SOURCE,0.60,None),
    (SUGGESTION_SOURCE,"learn conversational Portuguese",0.99,None),
    (SUGGESTION_SOURCE,"I want to learn Spanish.",0.99,None),
    ("I want to learn Portuguese and Spanish.","I want to learn Portuguese and Spanish.",0.99,None),
    ("I want to know the time.","I want to know the time.",0.99,None),
    ("I want to exercise but not today.","I want to exercise but not today.",0.99,None),
    ("What if I wanted to exercise?","What if I wanted to exercise?",0.99,None),
    ("Don't create a goal yet.","Don't create a goal yet.",0.99,None),
])
def test_goal_suggestion_needs_exact_clear_objective(source,quote,confidence,expected):
    from persona_agent.goal_suggestion_contracts import ModelGoalSuggestion,validate_suggestion
    proposal=ModelGoalSuggestion(evidence_quote=quote,confidence=confidence)
    assert validate_suggestion(source,proposal)==expected


class SuggestionModel(OrdinaryDiscussionModel):
    def __init__(self,*,quote=SUGGESTION_SOURCE,confidence=0.92,during=None):
        super().__init__()
        self.suggestion_calls=0
        self.quote=quote
        self.confidence=confidence
        self.during=during

    def generate_with_goal_suggestion(self,messages):
        from persona_agent.conversation_contracts import ModelReply,ModelGoalSuggestion
        self.suggestion_calls+=1
        if self.during:
            self.during()
        suggestion=(ModelGoalSuggestion(evidence_quote=self.quote,confidence=self.confidence)
                    if self.quote is not None else None)
        return ModelReply("persona-suggestion-test","We can discuss what would make this practical.",
                          goal_suggestion=suggestion)


def test_persona_goal_suggestion_is_inert_until_user_criterion_and_approval(dsn):
    import psycopg
    from persona_agent.response_orchestrator import respond_to_user_text
    actor,call,seed,_=helpers()
    user,instance,_=seed(dsn)
    conv=uuid4()
    model=SuggestionModel()
    source,reply=answer(dsn,user,instance,conv,SUGGESTION_SOURCE,model=model)
    assert model.suggestion_calls==1 and model.calls==0
    assert reply.text.startswith("Suggested goal: learn conversational Portuguese.")
    assert APPROVE not in reply.text and REJECT in reply.text
    first,=candidates(dsn,user,instance)
    assert first.suggestion_origin_response_id==reply.response_id
    assert first.suggestion_signal_id is not None and first.success_criterion is None
    assert not first.approval_available and first.status=="PENDING"
    assert goals(dsn,user,instance)==()
    with psycopg.connect(dsn,autocommit=True) as conn:
        row=conn.execute(
            """SELECT e.trust_level,e.source_id,e.payload,s.intent_kind
               FROM goal_conversation_candidates p
               JOIN events e ON e.event_id=p.created_event_id
               JOIN conversation_intent_signals s ON s.signal_id=p.suggestion_signal_id
               WHERE p.goal_id=%s""",(first.goal_id,)).fetchone()
        assert row[:2]==("TRUSTED_PLATFORM","goal.conversation_suggestion.v1")
        assert row[2]["authorizes_execution"] is False and row[3]=="OBJECTIVE"
    replay=call(dsn,respond_to_user_text,actor(user),source.turn_id,NoModel())
    assert replay.replayed and replay.response_id==reply.response_id
    _,proposed=answer(dsn,user,instance,conv,"Success means finish ten conversation exercises.")
    assert APPROVE in proposed.text and goals(dsn,user,instance)==()
    latest,old=candidates(dsn,user,instance)
    assert latest.suggestion_origin_response_id==old.suggestion_origin_response_id==reply.response_id
    assert latest.suggestion_signal_id==old.suggestion_signal_id
    assert latest.approval_available
    answer(dsn,user,instance,conv,APPROVE)
    only,=goals(dsn,user,instance)
    assert only.goal_id==first.goal_id and only.creation_authority=="USER_APPROVED"
    assert only.success_criterion=="finish ten conversation exercises"
    with psycopg.connect(dsn,autocommit=True) as conn:
        for table in ("goal_tasks","operations"):
            assert conn.execute(f"SELECT count(*) FROM {table} WHERE user_id=%s AND instance_id=%s",
                                (user,instance)).fetchone()==(0,)


@pytest.mark.parametrize("decision",[REJECT,APPROVE,"Yes."])
def test_persona_goal_suggestion_cannot_be_approved_without_criterion(dsn,decision):
    _,_,seed,_=helpers()
    user,instance,_=seed(dsn)
    conv=uuid4()
    answer(dsn,user,instance,conv,SUGGESTION_SOURCE,model=SuggestionModel())
    answer(dsn,user,instance,conv,decision,model=OrdinaryDiscussionModel())
    assert goals(dsn,user,instance)==()
    first,=candidates(dsn,user,instance)
    assert first.status==("REJECTED" if decision==REJECT else "SUPERSEDED")
    model=SuggestionModel()
    _,reply=answer(dsn,user,instance,uuid4(),SUGGESTION_SOURCE,model=model)
    assert "Suggested goal:" not in reply.text
    assert len(candidates(dsn,user,instance))==1


@pytest.mark.parametrize("quote,confidence",[(None,0.92),("invented evidence",0.99),
                                             (SUGGESTION_SOURCE,0.60)])
def test_invalid_or_absent_goal_offer_keeps_ordinary_reply(dsn,quote,confidence):
    _,_,seed,_=helpers()
    user,instance,_=seed(dsn)
    model=SuggestionModel(quote=quote,confidence=confidence)
    _,reply=answer(dsn,user,instance,uuid4(),SUGGESTION_SOURCE,model=model)
    assert model.suggestion_calls==1 and model.calls==0
    assert reply.text=="We can discuss what would make this practical."
    assert goals(dsn,user,instance)==() and candidates(dsn,user,instance)==()


def test_persona_suggestion_respects_conversation_boundary(dsn):
    _,_,seed,_=helpers()
    user,instance,_=seed(dsn)
    model=SuggestionModel()
    conv=uuid4()
    answer(dsn,user,instance,conv,"Don't create a goal yet.",model=model)
    _,reply=answer(dsn,user,instance,conv,SUGGESTION_SOURCE,model=model)
    assert model.suggestion_calls==0 and model.calls==2
    assert "Suggested goal:" not in reply.text and candidates(dsn,user,instance)==()


@pytest.mark.parametrize("case",["undelivered","withdrawn"])
def test_persona_suggestion_cannot_continue_undelivered_or_withdrawn_evidence(dsn,case):
    from workflow_evidence_helpers import link_memory,invalidate
    _,_,seed,_=helpers()
    user,instance,_=seed(dsn)
    conv=uuid4()
    source,_=answer(dsn,user,instance,conv,SUGGESTION_SOURCE,model=SuggestionModel(),
                    deliver=case!="undelivered")
    if case=="undelivered":
        _,reply=answer(dsn,user,instance,conv,"Success means finish ten conversation exercises.")
    else:
        saved=link_memory(dsn,user,instance,conv,source.turn_id)
        answer(dsn,user,instance,conv,"Success means finish ten conversation exercises.")
        invalidate(dsn,user,instance,saved,"EXPIRE")
        _,reply=answer(dsn,user,instance,conv,APPROVE)
    assert "no current goal proposal" in reply.text and goals(dsn,user,instance)==()


def test_stale_model_suggestion_cannot_commit_candidate(dsn):
    from persona_agent.conversation_contracts import StaleConversation
    actor,call,seed,turn=helpers()
    user,instance,_=seed(dsn)
    conv=uuid4()
    def supersede():
        turn(dsn,user,instance,conv,"Let's discuss something else.")
    model=SuggestionModel(during=supersede)
    with pytest.raises(StaleConversation):
        answer(dsn,user,instance,conv,SUGGESTION_SOURCE,model=model)
    assert model.suggestion_calls==1
    assert candidates(dsn,user,instance)==() and goals(dsn,user,instance)==()
