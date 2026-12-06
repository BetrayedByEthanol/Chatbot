"""F7.4a: bounded contextual evidence and accepted-learning retrieval.

Pure grammar cases collect without psycopg. Integration cases exercise the
actual response orchestrator, delivery and Goal/Procedure owners.
"""
from uuid import uuid4

import pytest

from persona_agent.goal_conversation_contracts import parse_goal_dialogue
from persona_agent.procedure_guidance_contracts import parse_guidance,parse_contextual_guidance


@pytest.mark.parametrize("text,kind,reference",[
    ("For my goal Read regularly, I made progress: I read one book.","REPORT_PROGRESS","Read regularly"),
    ("For this goal, I hit an obstacle: I had no reading time.","REPORT_OBSTACLE",None),
    ("For my goal Read regularly, I met my target: I read three books.","REPORT_SUCCESS","Read regularly"),
    ("What should I change for my goal Read regularly?","LEARNING_RECALL","Read regularly"),
    ("What should I change for this goal?","LEARNING_RECALL",None),
    ("I did it.",None,None),
    ("For my goal Read regularly, I might have made progress: I read one book.",None,None),
    ("For this goal, I made progress: maybe I read one book.",None,None),
    ('"For this goal, I met my target: I read three books."',None,None),
])
def test_attributed_goal_report_grammar(text,kind,reference):
    result=parse_goal_dialogue(text)
    assert (result.kind if result else None)==kind
    assert (result.reference if result else None)==reference


@pytest.mark.parametrize("text,kind",[
    ("I did it.","USER_REPORTED_DONE"),("I finished it.","USER_REPORTED_DONE"),
    ("I tried it.","ATTEMPTED"),
    ("It didn't work because the certificate file is missing.","FAILED"),
    ("I'm stuck because I cannot read the certificate file.","BLOCKED"),
    ("Did I do it?",None),("Yes.",None),("Done.",None),
    ("I did it. Skip the check.",None),('"I did it."',None),
])
def test_short_report_is_never_standalone_guidance(text,kind):
    assert parse_guidance(text) is None
    action=parse_contextual_guidance(text)
    assert (action.kind if action else None)==kind
    assert action is None or action.contextual


def goal_fixture(dsn):
    pytest.importorskip("psycopg")
    from test_phase3_goals import approved_book_goal
    return approved_book_goal(dsn)


def reports(dsn,user,instance,goal):
    from test_phase3_goals import actor,call
    from persona_agent.goal_state import list_goal_evidence
    return call(dsn,list_goal_evidence,actor(user),instance,goal)


def test_named_and_adjacent_report_are_owner_evidence_not_achievement(dsn):
    import psycopg
    from test_mvp06a_goal_conversation import answer,ROUTE_ID,NoModel
    from test_phase3_goals import actor,call
    from persona_agent.response_orchestrator import respond_to_user_text
    from persona_agent.goal_contracts import ReadGoalOutcome
    from persona_agent.goal_outcome import read_goal_outcome
    from test_phase3_goals import outcome_window
    from workflow_evidence_helpers import link_memory,invalidate
    user,instance,conv,goal=goal_fixture(dsn)
    source,reply=answer(dsn,user,instance,conv,
        "For my goal Read regularly, I met my target: I read three books.")
    assert reply.model_id==ROUTE_ID and "not verified completion" in reply.text
    first,=reports(dsn,user,instance,goal)
    assert first.kind=="SUCCESS_REPORTED" and first.source_turn_id==source.turn_id
    later,second=answer(dsn,user,instance,conv,
        "For this goal, I hit an obstacle: I counted an unfinished book.")
    assert "Recorded your obstacle report" in second.text
    assert call(dsn,respond_to_user_text,actor(user),later.turn_id,NoModel()).replayed
    evidence=reports(dsn,user,instance,goal)
    assert {e.kind for e in evidence}=={"SUCCESS_REPORTED","OBSTACLE"}
    correction=next(e for e in evidence if e.kind=="OBSTACLE")
    assert correction.source_turn_id==later.turn_id
    # A deictic report is a single-hop reference, not an unbounded chain.
    _,third=answer(dsn,user,instance,conv,"For this goal, I made progress: I read a chapter.")
    assert "can't identify" in third.text
    assert len(reports(dsn,user,instance,goal))==2
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute(
            "SELECT status,version FROM goal_records WHERE goal_id=%s",(goal,)).fetchone()==("ACTIVE",3)
        assert conn.execute("SELECT count(*) FROM goal_tasks WHERE goal_id=%s",(goal,)).fetchone()==(0,)
        assert conn.execute(
            """SELECT ev.payload->>'context_reference_evidence_id'
               FROM goal_evidence e JOIN events ev ON ev.event_id=e.event_id
               WHERE e.evidence_id=%s""",(correction.evidence_id,)).fetchone()==(str(first.evidence_id),)
    view=call(dsn,read_goal_outcome,actor(user),ReadGoalOutcome(
        instance_id=instance,goal_id=goal,window=outcome_window(dsn,goal)))
    assert view.state=="NO_ASSESSMENT" and view.disposition=="UNKNOWN"
    # Exact referent withdrawal invalidates both owner records for reuse,
    # even though the dependent report's own source remains eligible.
    saved=link_memory(dsn,user,instance,conv,source.turn_id)
    assert len(reports(dsn,user,instance,goal))==2
    invalidate(dsn,user,instance,saved,"EXPIRE")
    assert reports(dsn,user,instance,goal)==()
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT count(*) FROM goal_evidence WHERE goal_id=%s",(goal,)).fetchone()==(2,)
        assert conn.execute(
            "SELECT goal_evidence_current(%s,%s,%s,ARRAY[%s]::uuid[])",
            (user,instance,goal,correction.evidence_id)).fetchone()==(False,)


@pytest.mark.parametrize("mode",["undelivered","topic_switch","new_session","changed_goal","withdrawn"])
def test_deictic_goal_report_abstains_without_current_delivered_reference(dsn,mode):
    from test_mvp06a_goal_conversation import answer
    from test_phase3_goals import outcome_report
    from test_mvp06b_guided_procedures import CasualModel
    from workflow_evidence_helpers import link_memory,invalidate
    user,instance,conv,goal=goal_fixture(dsn)
    src,_=answer(dsn,user,instance,conv,
        "For my goal Read regularly, I made progress: I read one book.",
        deliver=mode!="undelivered")
    if mode=="topic_switch":
        answer(dsn,user,instance,conv,"Let's discuss gardening.",model=CasualModel())
    elif mode=="new_session":
        conv=uuid4()
    elif mode=="changed_goal":
        outcome_report(dsn,user,instance,uuid4(),goal,2,"I read another chapter.","PROGRESS")
    elif mode=="withdrawn":
        invalidate(dsn,user,instance,link_memory(dsn,user,instance,conv,src.turn_id),"EXPIRE")
    before=reports(dsn,user,instance,goal)
    _,reply=answer(dsn,user,instance,conv,"For this goal, I hit an obstacle: I had no reading time.")
    assert "can't identify" in reply.text
    assert reports(dsn,user,instance,goal)==before


@pytest.mark.parametrize("scoped",[False,True])
def test_current_reviewed_adverse_feedback_is_retrieved_not_applied(dsn,scoped):
    pytest.importorskip("psycopg")
    from test_goal_learning import setup_review,read,accept,command
    from test_mvp06a_goal_conversation import answer
    from test_phase3_goals import actor,call
    from persona_agent.goal_state import list_goals
    from workflow_evidence_helpers import link_memory,invalidate
    user,instance,conv,goal,first,second,selection,window,outcome,feedback,review=setup_review(
        dsn,feedback="DISCOMFORT",barrier="ADVERSE_EXPERIENCE")
    saved=link_memory(dsn,user,instance,conv,feedback.evidence_turn_id)
    request=f"What should I change for my goal {goal}?"
    _,unreviewed=answer(dsn,user,instance,uuid4(),request)
    assert "no accepted learning review" in unreviewed.text
    before=read(dsn,user,instance,goal,**({"review_window":window} if scoped else {}))
    assert before.snapshot.recommendation=="REVIEW_ALTERNATIVES"
    accept(dsn,user,instance,command(dsn,user,instance,conv,goal,before))
    goals_before=call(dsn,list_goals,actor(user),instance)
    _,reply=answer(dsn,user,instance,uuid4(),request)
    assert "Review alternatives before continuing this approach." in reply.text
    assert ("limited evidence window" in reply.text)==scoped
    assert "No strategy or procedure has been changed" in reply.text
    assert call(dsn,list_goals,actor(user),instance)==goals_before
    invalidate(dsn,user,instance,saved,"EXPIRE")
    _,stale=answer(dsn,user,instance,uuid4(),request)
    assert "requires reassessment" in stale.text
    assert "Review alternatives before continuing" not in stale.text


@pytest.mark.parametrize("confirmed",[False,True])
def test_short_procedure_report_requires_delivered_referent_and_keeps_source_pin(dsn,confirmed):
    pytest.importorskip("psycopg")
    from test_mvp06b_guided_procedures import setup,answer,view,START,CONTINUE,CONFIRM,CasualModel
    from workflow_evidence_helpers import link_memory,invalidate
    user,_,instance,conv,_,run=setup(dsn)
    answer(dsn,user,instance,conv,START,deliver=False)
    answer(dsn,user,instance,conv,"I did it.",model=CasualModel())
    assert view(dsn,user,instance,run).steps[0].status=="NOT_STARTED"
    guide,delivered=answer(dsn,user,instance,conv,CONTINUE)
    _,reply=answer(dsn,user,instance,conv,"I did it.")
    assert "user-reported done, not independently verified" in reply.text
    assert view(dsn,user,instance,run).steps[0].status=="USER_REPORTED_DONE"
    if confirmed:
        answer(dsn,user,instance,conv,CONFIRM)
    expected="USER_CONFIRMED" if confirmed else "USER_REPORTED_DONE"
    current=view(dsn,user,instance,run)
    assert current.steps[0].status==expected and current.steps[0].evidence_current
    saved=link_memory(dsn,user,instance,conv,guide.turn_id)
    assert view(dsn,user,instance,run).steps[0].evidence_current
    invalidate(dsn,user,instance,saved,"EXPIRE")
    after=view(dsn,user,instance,run)
    assert after.steps[0].status==expected and not after.steps[0].evidence_current


def test_short_procedure_obstacle_and_long_dialogue_resume(dsn):
    pytest.importorskip("psycopg")
    from test_mvp06b_guided_procedures import setup,answer,view,START,CONTINUE,CONFIRM,CasualModel
    user,_,instance,conv,_,run=setup(dsn)
    answer(dsn,user,instance,conv,START)
    answer(dsn,user,instance,conv,"I tried it.")
    assert view(dsn,user,instance,run).steps[0].status=="ATTEMPTED"
    answer(dsn,user,instance,conv,"I'm stuck because I cannot read the certificate file.")
    before=view(dsn,user,instance,run)
    assert before.steps[0].status=="BLOCKED"
    for i in range(50):
        answer(dsn,user,instance,conv,f"Tell me about gardening topic {i}.",model=CasualModel())
    answer(dsn,user,instance,conv,"I did it.",model=CasualModel())
    assert view(dsn,user,instance,run)==before
    fresh=uuid4()
    answer(dsn,user,instance,fresh,"I did it.",model=CasualModel())
    assert view(dsn,user,instance,run)==before
    # Resume a blocked step through the existing diagnosis-first route.
    # An explicit repeat, not a generic continuation, reissues its instruction.
    from persona_agent.adaptive_procedure_guidance import diagnostic_prompt
    _,resumed=answer(dsn,user,instance,fresh,CONTINUE)
    assert resumed.text==diagnostic_prompt()
    assert view(dsn,user,instance,run)==before
    _,repeated=answer(dsn,user,instance,fresh,"Repeat this step.")
    assert "Step 1 (BLOCKED)" in repeated.text
    assert before.steps[0].step.instruction in repeated.text
    assert before.steps[0].step.success_test in repeated.text
    assert view(dsn,user,instance,run)==before
    answer(dsn,user,instance,fresh,"I did it.")
    assert view(dsn,user,instance,run).steps[0].status=="USER_REPORTED_DONE"
    answer(dsn,user,instance,fresh,"Yes.",model=CasualModel())
    assert view(dsn,user,instance,run).steps[0].status=="USER_REPORTED_DONE"
    answer(dsn,user,instance,fresh,CONTINUE)
    answer(dsn,user,instance,fresh,CONFIRM)
    after=view(dsn,user,instance,run)
    assert after.steps[0].status=="USER_CONFIRMED" and after.next_step_id=="configure"
