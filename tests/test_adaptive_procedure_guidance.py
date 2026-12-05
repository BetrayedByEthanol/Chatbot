"""P3-F4.2: bounded adaptive dialogue, existing Procedure owners."""
from uuid import uuid4

import pytest

from persona_agent.procedure_guidance_contracts import parse_guidance


@pytest.mark.parametrize("message,kind,cause",[
    ("Include the optional step because the initial result was ambiguous.","BRANCH_INCLUDE",None),
    ("Skip the optional step because the result is already clear.","BRANCH_SKIP",None),
    ("Review the optional step.","BRANCH_REVIEW",None),
    ("Confirm including the optional step.","CONFIRM_BRANCH_INCLUDE",None),
    ("Confirm skipping the optional step.","CONFIRM_BRANCH_SKIP",None),
    ("I couldn't complete this step because the file was missing.","FAILED",None),
    ("I'm blocked on this step because I lack the required access.","BLOCKED",None),
    ("Help diagnose this step.","DIAGNOSE",None),
    ("The failure was caused by the environment: the local service is unavailable.","DIAGNOSIS_REPORT","ENVIRONMENT"),
    ("The failure was caused by a method mismatch: the method does not fit the setup.","DIAGNOSIS_REPORT","METHOD_MISMATCH"),
    ("The failure was caused by an unknown cause: I have no reliable explanation.","DIAGNOSIS_REPORT","UNDETERMINED"),
    ("Include the optional step because the result is unclear?",None,None),
    ("Should I skip the optional step because the result is clear?",None,None),
    ("If I couldn't complete this step because the file was missing.",None,None),
    ('"Confirm skipping the optional step."',None,None),
    ("Confirm skipping the optional step. Next step.",None,None),
    ("Skip the optional step because ok.",None,None),
    ("Yes.",None,None),
])
def test_adaptive_dialogue_grammar(message,kind,cause):
    parsed=parse_guidance(message)
    assert (parsed.kind if parsed else None)==kind
    assert (parsed.cause if parsed else None)==cause


@pytest.fixture
def postgres():
    return pytest.importorskip("psycopg")


INCLUDE="Include the optional step because the initial result was ambiguous."
SKIP="Skip the optional step because the initial result was clear."
CONFIRM_INCLUDE="Confirm including the optional step."
CONFIRM_SKIP="Confirm skipping the optional step."
START_BRANCH="Guide me through procedure: Reviewed verification."
CONTINUE_BRANCH="Continue procedure: Reviewed verification."
CAUSE_ENV="The failure was caused by the environment: the service cannot access the file."


def branch_ready(dsn,*,with_task=False):
    from test_procedure_runtime_branch import setup,read,QUESTION,INSTRUCTION
    from test_mvp06b_guided_procedures import answer,DONE,CONFIRM
    user,instance,conv,run,goal,task=setup(dsn,with_task=with_task)
    answer(dsn,user,instance,conv,START_BRANCH)
    answer(dsn,user,instance,conv,DONE)
    _,reply=answer(dsn,user,instance,conv,CONFIRM)
    assert QUESTION in reply.text and INSTRUCTION not in reply.text
    return user,instance,conv,run,goal,task


@pytest.mark.parametrize("choice",["INCLUDE","SKIP"])
def test_dialogue_branch_choice_is_exactly_approved_and_persistent(dsn,postgres,choice):
    from test_procedure_runtime_branch import read,INSTRUCTION
    from test_mvp06b_guided_procedures import answer
    from test_phase3_procedures import call,actor
    from persona_agent.task_state import list_tasks
    user,instance,conv,run,goal,task=branch_ready(dsn,with_task=True)
    before=read(dsn,user,instance,run)
    proposal,challenge=answer(dsn,user,instance,conv,INCLUDE if choice=="INCLUDE" else SKIP)
    confirmation=CONFIRM_INCLUDE if choice=="INCLUDE" else CONFIRM_SKIP
    assert confirmation in challenge.text and INSTRUCTION not in challenge.text
    assert read(dsn,user,instance,run)==before
    approval,reply=answer(dsn,user,instance,conv,confirmation)
    after=read(dsn,user,instance,run)
    assert after.runtime_branch.state==choice and after.runtime_branch.revision==1
    assert after.version==before.version+1 and after.steps[0]==before.steps[0]
    assert after.steps[-1].status==("NOT_STARTED" if choice=="INCLUDE" else "SKIPPED")
    assert after.steps[-1].last_step_event_id is None and INSTRUCTION not in reply.text
    assert call(dsn,list_tasks,actor(user),instance,goal)[0].status=="PLANNED"
    with postgres.connect(dsn,autocommit=True) as conn:
        assert conn.execute(
            """SELECT source_turn_id,approval_turn_id,decision FROM procedure_runtime_branch_decisions
               WHERE run_id=%s""",(run,)).fetchone()==(proposal.turn_id,approval.turn_id,choice)
        assert conn.execute(
            "SELECT count(*) FROM operations WHERE task_id=%s",(task,)).fetchone()==(0,)
    fresh=uuid4()
    _,next_reply=answer(dsn,user,instance,fresh,CONTINUE_BRANCH)
    assert (INSTRUCTION in next_reply.text)==(choice=="INCLUDE")
    if choice=="SKIP":
        assert "skipped, not completed" in next_reply.text


@pytest.mark.parametrize("mode",["undelivered","opposite","new_session","stale_version","withdrawn"])
def test_branch_confirmation_without_current_exact_delivered_challenge_is_denied(dsn,postgres,mode):
    from test_procedure_runtime_branch import read,command,decide
    from test_mvp06b_guided_procedures import answer
    from workflow_evidence_helpers import link_memory,invalidate
    user,instance,conv,run,_,_=branch_ready(dsn)
    proposal,challenge=answer(dsn,user,instance,conv,INCLUDE,deliver=mode!="undelivered")
    before=read(dsn,user,instance,run)
    if mode=="stale_version":
        decide(dsn,user,instance,command(dsn,user,instance,uuid4(),run,"SKIP"))
    elif mode=="withdrawn":
        invalidate(dsn,user,instance,link_memory(dsn,user,instance,conv,proposal.turn_id),"EXPIRE")
    expected=read(dsn,user,instance,run)
    _,reply=answer(dsn,user,instance,uuid4() if mode=="new_session" else conv,
        CONFIRM_SKIP if mode=="opposite" else CONFIRM_INCLUDE)
    assert read(dsn,user,instance,run)==expected
    assert "included by your approval" not in reply.text
    with postgres.connect(dsn,autocommit=True) as conn:
        assert conn.execute(
            "SELECT count(*) FROM procedure_runtime_branch_decisions WHERE run_id=%s",(run,)).fetchone()==(
                1 if mode=="stale_version" else 0,)


def test_review_changes_untouched_skip_but_cannot_remove_exposed_step(dsn,postgres):
    from test_procedure_runtime_branch import read,INSTRUCTION
    from test_mvp06b_guided_procedures import answer
    user,instance,conv,run,_,_=branch_ready(dsn)
    answer(dsn,user,instance,conv,SKIP)
    answer(dsn,user,instance,conv,CONFIRM_SKIP)
    answer(dsn,user,instance,conv,"Review the optional step.")
    answer(dsn,user,instance,conv,INCLUDE)
    answer(dsn,user,instance,conv,CONFIRM_INCLUDE)
    included=read(dsn,user,instance,run)
    assert included.runtime_branch.revision==2
    _,guide=answer(dsn,user,instance,conv,"Next step.")
    assert INSTRUCTION in guide.text
    exposed=read(dsn,user,instance,run)
    _,review=answer(dsn,user,instance,conv,"Review the optional step.")
    assert "cannot be removed or changed" in review.text
    answer(dsn,user,instance,conv,SKIP)
    answer(dsn,user,instance,conv,CONFIRM_SKIP)
    assert read(dsn,user,instance,run)==exposed


def test_branch_approval_rechecks_goal_dependency_and_rolls_back(dsn,postgres):
    from test_procedure_runtime_branch import read
    from test_mvp06b_guided_procedures import answer
    from test_goal_dependency_readiness import create_root
    from test_goal_relationships import change
    user,instance,conv,run,goal,_=branch_ready(dsn,with_task=True)
    answer(dsn,user,instance,conv,INCLUDE)
    prerequisite=create_root(dsn,user,instance,uuid4(),"unfinished prerequisite")
    change(dsn,user,instance,goal,prerequisite)
    before=read(dsn,user,instance,run)
    _,denied=answer(dsn,user,instance,conv,CONFIRM_INCLUDE)
    assert "included by your approval" not in denied.text
    assert read(dsn,user,instance,run)==before
    with postgres.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT count(*) FROM procedure_runtime_branch_decisions WHERE run_id=%s",(run,)).fetchone()==(0,)


@pytest.mark.parametrize("cause,detail,expected,label",[
    ("the environment","the service cannot access the file.","CHECK_ENVIRONMENT","Check the environment"),
    ("incorrect input","the file path was not the intended one.","CHECK_INPUTS","Check the inputs"),
    ("an incomplete action","the required preliminary action was not performed.","COMPLETE_REQUIRED_ACTION","unfinished required action"),
    ("a method mismatch","this procedure is incompatible with the local setup.","DIAGNOSE_STABLE_METHOD","stable method stays unchanged"),
    ("an incorrect success check","the check measures a different result.","REVIEW_SUCCESS_CRITERIA","published success check"),
    ("an unknown cause","I have no reliable explanation for the error.","CLARIFY_CAUSE","cause remains uncertain"),
])
def test_diagnosis_is_user_attributed_and_adaptation_recommendation_is_read_only(dsn,postgres,cause,detail,expected,label):
    from test_mvp06b_guided_procedures import setup,answer,START,view,DONE,CONFIRM
    from test_phase3_procedures import call,actor
    from persona_agent.procedure_learning_state import read_procedure_evaluations,read_adaptation_guidance
    user,_,instance,conv,template,run=setup(dsn)
    answer(dsn,user,instance,conv,START)
    _,obstacle=answer(dsn,user,instance,conv,"I couldn't complete this step because the file was missing.")
    before=view(dsn,user,instance,run)
    assert before.steps[0].status=="FAILED"
    assert "What caused the obstacle" in obstacle.text
    assert before.steps[0].step.instruction not in obstacle.text
    assert not call(dsn,read_procedure_evaluations,actor(user),instance,run)
    source,reply=answer(dsn,user,instance,conv,f"The failure was caused by {cause}: {detail}")
    assert label in reply.text and "not a verified diagnosis" in reply.text
    assert view(dsn,user,instance,run)==before
    assessment=call(dsn,read_procedure_evaluations,actor(user),instance,run)[0]
    assert assessment.outcome=="USER_REPORTED_FAILURE" and assessment.evidence_current
    assert assessment.supporting_step_event_ids==(before.steps[0].last_step_event_id,)
    assert assessment.rationale==detail and not assessment.independently_verified
    guidance=call(dsn,read_adaptation_guidance,actor(user),instance,run)
    assert guidance.next_action==expected and guidance.requires_approval
    with postgres.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT source_turn_id FROM procedure_run_evaluations WHERE evaluation_id=%s",
                            (assessment.evaluation_id,)).fetchone()==(source.turn_id,)
        assert conn.execute("SELECT count(*) FROM procedure_adaptation_proposals WHERE user_id=%s AND instance_id=%s",
                            (user,instance)).fetchone()==(0,)
        assert conn.execute("SELECT count(*) FROM operations WHERE user_id=%s AND instance_id=%s",
                            (user,instance)).fetchone()==(0,)
    # A diagnostic reply is not a new instruction, but can receive a
    # truthful report of recovery through the existing step owner.
    answer(dsn,user,instance,conv,DONE)
    answer(dsn,user,instance,conv,CONFIRM)
    assert view(dsn,user,instance,run).steps[0].status=="USER_CONFIRMED"


@pytest.mark.parametrize("mode",["undelivered","topic_switch","new_session","withdrawn"])
def test_diagnostic_attribution_requires_delivered_current_obstacle_context(dsn,postgres,mode):
    from test_mvp06b_guided_procedures import setup,answer,START,view,CasualModel
    from test_phase3_procedures import call,actor
    from persona_agent.procedure_learning_state import read_procedure_evaluations
    from workflow_evidence_helpers import link_memory,invalidate
    user,_,instance,conv,_,run=setup(dsn)
    answer(dsn,user,instance,conv,START)
    source,_=answer(dsn,user,instance,conv,"I'm blocked on this step because the service account lacks access.",
                    deliver=mode!="undelivered")
    before=view(dsn,user,instance,run)
    if mode=="topic_switch":
        answer(dsn,user,instance,conv,"Let's discuss gardening.",model=CasualModel())
    elif mode=="withdrawn":
        invalidate(dsn,user,instance,link_memory(dsn,user,instance,conv,source.turn_id),"EXPIRE")
    expected=view(dsn,user,instance,run)
    answer(dsn,user,instance,uuid4() if mode=="new_session" else conv,CAUSE_ENV)
    assert view(dsn,user,instance,run)==expected
    assert not call(dsn,read_procedure_evaluations,actor(user),instance,run)


def test_diagnosis_recovers_across_sessions_and_later_evidence_supersedes(dsn,postgres):
    from test_mvp06b_guided_procedures import setup,answer,START,CONTINUE,view
    from test_phase3_procedures import call,actor
    from persona_agent.procedure_learning_state import read_procedure_evaluations
    user,_,instance,conv,_,run=setup(dsn)
    answer(dsn,user,instance,conv,START)
    answer(dsn,user,instance,conv,"This step failed: The service cannot read the certificate.")
    fresh=uuid4()
    _,prompt=answer(dsn,user,instance,fresh,CONTINUE)
    assert "What caused the obstacle" in prompt.text
    answer(dsn,user,instance,fresh,CAUSE_ENV)
    first=call(dsn,read_procedure_evaluations,actor(user),instance,run)[0]
    answer(dsn,user,instance,fresh,"The failure was caused by incorrect input: the actual file path was incorrect.")
    latest,previous=call(dsn,read_procedure_evaluations,actor(user),instance,run)
    assert latest.supersedes_evaluation_id==first.evaluation_id
    assert latest.failure_cause=="INCORRECT_INPUT" and latest.evidence_current
    assert not previous.evidence_current
    assert view(dsn,user,instance,run).steps[0].status=="FAILED"


@pytest.mark.parametrize("policy,variant_mode,expected,label",[
    ("PARAMETERIZED","current","CONSIDER_PARAMETER_CHANGE","approved personal parameters"),
    ("ADAPTIVE","current","CONSIDER_PRIVATE_VARIANT","private adaptation for a future run"),
    ("ADAPTIVE","none","CONSIDER_ALTERNATIVE_METHOD","alternative method"),
    ("PARAMETERIZED","newer","REASSESS_STALE_EVIDENCE","newer revision"),
])
def test_method_mismatch_recommendation_respects_private_policy_and_revision(dsn,postgres,policy,variant_mode,expected,label):
    from test_phase3_procedures import call,actor,definition,variant_command,revise_command
    from test_phase3_runs import published,start_command
    from test_mvp06b_guided_procedures import answer,view
    from persona_agent.procedure_contracts import ProcedureDefinition
    from persona_agent.procedure_state import create_personalized_approach,revise_personalized_approach,read_personalized_approach
    from persona_agent.procedure_run_state import start_procedure_run
    from persona_agent.procedure_learning_state import read_adaptation_guidance
    if policy=="ADAPTIVE":
        data=definition().model_dump(mode="python")
        data["policy"]="ADAPTIVE"
        defined=ProcedureDefinition.model_validate(data)
        params={}
    else:
        defined=definition(policy)
        params={"hostname":"localhost","days":30}
    user,_,instance,conv,template=published(dsn,defined=defined)
    variant=None
    if variant_mode!="none":
        private=variant_command(dsn,user,instance,conv,template,1,params=params)
        call(dsn,create_personalized_approach,actor(user),private)
        variant=private.variant_id
    start=start_command(dsn,user,instance,conv,template,variant=variant,
        revision=1 if variant else None,parameters={} if variant else params)
    call(dsn,start_procedure_run,actor(user),start)
    if variant_mode=="newer":
        revision=revise_command(dsn,user,instance,conv,variant,1,1,
            params={"hostname":"localhost","days":45})
        call(dsn,revise_personalized_approach,actor(user),revision)
    before_variant=call(dsn,read_personalized_approach,actor(user),instance,variant) if variant else None
    answer(dsn,user,instance,conv,"Guide me through procedure: Self-signed TLS.")
    answer(dsn,user,instance,conv,"This step failed: The method did not fit this environment.")
    before=view(dsn,user,instance,start.run_id)
    _,reply=answer(dsn,user,instance,conv,
        "The failure was caused by a method mismatch: the assumptions do not fit my setup.")
    assert label in reply.text
    assert call(dsn,read_adaptation_guidance,actor(user),instance,start.run_id).next_action==expected
    assert view(dsn,user,instance,start.run_id)==before
    if variant:
        assert call(dsn,read_personalized_approach,actor(user),instance,variant)==before_variant
    with postgres.connect(dsn,autocommit=True) as conn:
        assert conn.execute(
            "SELECT count(*) FROM procedure_adaptation_proposals WHERE user_id=%s AND instance_id=%s",
            (user,instance)).fetchone()==(0,)
