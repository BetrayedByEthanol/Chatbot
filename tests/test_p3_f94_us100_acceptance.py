"""F9.4 C07 integrated text recovery and exact branch-currentness regressions."""
from uuid import uuid4

import pytest
psycopg=pytest.importorskip("psycopg")

from persona_agent.conversation import acknowledge_text_delivery
from persona_agent.procedure_run_state import start_procedure_run
from persona_agent.procedure_state import publish_shared_procedure
from test_phase3_procedures import actor,call,definition,publication
from test_phase3_runs import published,start_command,record
from test_mvp06b_guided_procedures import answer,view,DONE,CONFIRM,CasualModel
from test_p3_f92_durable_navigation import navigation,named_review
from test_p3_f93_navigation_boundaries import CORRECTION,APPROVAL,named
from test_procedure_runtime_branch import (
    setup as branch_setup,confirm_prefix,command,decide,QUESTION,INSTRUCTION,
)
from workflow_evidence_helpers import link_memory,invalidate


def test_c07_parameterized_review_and_execution_recovery_across_fifty_intervening_turns(dsn):
    user,persona,instance,conv,template=published(dsn,"PARAMETERIZED")
    cmd=start_command(dsn,user,instance,conv,template,
                      parameters={"hostname":"review.local","days":47})
    call(dsn,start_procedure_run,actor(user),cmd)
    run=cmd.run_id
    before=view(dsn,user,instance,run)
    pinned="Generate a certificate for review.local valid for 47 days"
    assert before.steps[0].step.instruction==pinned
    _,offered=answer(dsn,user,instance,conv,named(run),deliver=False)
    assert pinned in offered.text and view(dsn,user,instance,run)==before
    assert navigation(dsn,user,instance,run).revision==0
    call(dsn,acknowledge_text_delivery,actor(user),offered.response_id)
    assert view(dsn,user,instance,run).steps[0].status=="INSTRUCTED"
    answer(dsn,user,instance,conv,"I tried this step.")
    assert view(dsn,user,instance,run).steps[0].status=="ATTEMPTED"
    answer(dsn,user,instance,conv,DONE)
    reported=view(dsn,user,instance,run)
    assert reported.steps[0].status=="USER_REPORTED_DONE"
    assert not reported.steps[0].independently_verified
    assert navigation(dsn,user,instance,run).next_interaction=="AWAITING_CONFIRMATION"
    answer(dsn,user,instance,conv,CONFIRM)
    execution=view(dsn,user,instance,run)
    assert execution.steps[0].status=="USER_CONFIRMED" and execution.next_step_id=="check"
    _,back=answer(dsn,user,instance,conv,"Back.")
    assert "Review step 1" in back.text and pinned in back.text
    review=navigation(dsn,user,instance,run)
    assert review.mode=="REVIEW" and review.review_step_id=="generate" and review.execution_step_id=="check"
    _,late=answer(dsn,user,instance,conv,"Repeat.",deliver=False)
    for i in range(50):
        answer(dsn,user,instance,conv,f"Tell me about gardening topic {i}.",model=CasualModel())
    call(dsn,acknowledge_text_delivery,actor(user),late.response_id)
    assert navigation(dsn,user,instance,run)==review
    assert view(dsn,user,instance,run)==execution
    call(dsn,publish_shared_procedure,actor(user),publication(
        dsn,user,persona,instance,conv,template,1,definition("PARAMETERIZED",suffix=" revised")))
    fresh=uuid4()
    _,recovered=answer(dsn,user,instance,fresh,named_review(run))
    assert "Review step 1" in recovered.text and pinned in recovered.text
    assert "revised" not in recovered.text
    assert view(dsn,user,instance,run)==execution
    answer(dsn,user,instance,fresh,DONE)
    assert view(dsn,user,instance,run)==execution
    answer(dsn,user,instance,fresh,named_review(run))
    answer(dsn,user,instance,fresh,CORRECTION)
    _,corrected=answer(dsn,user,instance,fresh,APPROVAL)
    assert "Completion report corrected" in corrected.text
    reopened=view(dsn,user,instance,run)
    assert reopened.next_step_id=="generate" and reopened.steps[0].status=="NEEDS_REVIEW"
    assert reopened.steps[1]==execution.steps[1]
    _,resumed=answer(dsn,user,instance,fresh,named(run))
    assert pinned in resumed.text and "Step 1 (NEEDS_REVIEW)" in resumed.text
    answer(dsn,user,instance,fresh,DONE)
    answer(dsn,user,instance,fresh,CONFIRM)
    current=view(dsn,user,instance,run)
    assert current.next_step_id=="check" and current.template_version==1
    answer(dsn,user,instance,fresh,"Pause this procedure.")
    answer(dsn,user,instance,fresh,"Confirm procedure pause.")
    assert navigation(dsn,user,instance,run).next_interaction=="PAUSED"
    another=uuid4()
    answer(dsn,user,instance,another,f"Resume procedure: {run}.")
    answer(dsn,user,instance,another,"Confirm procedure resume.")
    assert view(dsn,user,instance,run).next_step_id=="check"
    answer(dsn,user,instance,another,"Cancel this procedure.")
    answer(dsn,user,instance,another,"Confirm procedure cancellation.")
    stopped=view(dsn,user,instance,run)
    assert stopped.status=="CANCELLED" and stopped.steps==current.steps
    assert navigation(dsn,user,instance,run).next_interaction=="CANCELLED"
    assert all(not s.independently_verified for s in stopped.steps)
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT count(*) FROM operations WHERE user_id=%s",(user,)).fetchone()==(0,)


@pytest.mark.parametrize("state",["SKIP","INCLUDE_PENDING","INCLUDE_CONFIRMED"])
def test_withdrawn_optional_decision_requires_renewal_not_completion_or_instruction(dsn,state):
    user,instance,conv,run,_,_=branch_setup(dsn)
    confirm_prefix(dsn,user,instance,conv,run)
    decision="SKIP" if state=="SKIP" else "INCLUDE"
    cmd=command(dsn,user,instance,conv,run,decision)
    decide(dsn,user,instance,cmd)
    if state=="INCLUDE_CONFIRMED":
        answer(dsn,user,instance,conv,named(run))
        answer(dsn,user,instance,conv,DONE)
        answer(dsn,user,instance,conv,CONFIRM)
    saved=link_memory(dsn,user,instance,conv,cmd.evidence_turn_id)
    invalidate(dsn,user,instance,saved,"EXPIRE")
    before=view(dsn,user,instance,run)
    assert before.runtime_branch.state=="REASSESSMENT_REQUIRED"
    assert not before.evidence_current
    projected=navigation(dsn,user,instance,run)
    assert projected.next_interaction=="BRANCH_DECISION" and projected.execution_step_id=="extra"
    fresh=uuid4()
    _,reply=answer(dsn,user,instance,fresh,named(run))
    assert QUESTION in reply.text and INSTRUCTION not in reply.text
    assert "not finalized automatically" not in reply.text
    _,back=answer(dsn,user,instance,fresh,"Back.")
    assert "Review step 1" in back.text and INSTRUCTION not in back.text
    assert view(dsn,user,instance,run)==before
    decide(dsn,user,instance,command(dsn,user,instance,conv,run,decision))
    after=view(dsn,user,instance,run)
    assert after.runtime_branch.state==decision and after.evidence_current
    assert navigation(dsn,user,instance,run).next_interaction==(
        "AWAITING_USER_ACTION" if state=="INCLUDE_PENDING" else "NO_REMAINING_STEP")
