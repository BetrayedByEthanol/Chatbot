"""Runtime branch decisions: explicit observation, safe revision and recovery."""
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from pydantic import ValidationError

from persona_agent.procedure_contracts import (
    ProcedureDefinition,ProcedureStep,ProcedureComponent,ParameterSpec,ProcedureCondition,
    RuntimeOptionalStep,procedure_content_hash,
)
from persona_agent.procedure_composition import resolve_components

QUESTION="Did the initial check show that additional verification is needed?"
INSTRUCTION="Perform the optional detailed verification."


def method():
    return ProcedureDefinition(
        title="Reviewed verification",purpose="Inspect an existing local result",
        applicability="Local demonstration",limitations="No external effects",
        policy="STABLE",preconditions=("Input is available",),
        steps=(ProcedureStep(step_id="inspect",instruction="Perform the initial check.",
            executor="USER",success_test="Initial result recorded"),
            ProcedureStep(step_id="extra",instruction=INSTRUCTION,executor="USER",
                success_test="Additional result reviewed")),
        runtime_optional_step=RuntimeOptionalStep(step_id="extra",question=QUESTION),
        success_tests=("Required checks reviewed",))


@pytest.mark.parametrize("invalid",["unknown","nonterminal","no_prefix","agent",
    "start_guard","conditional_prefix","component_after_optional"])
def test_runtime_definition_boundaries(invalid):
    data=method().model_dump(mode="python")
    if invalid=="unknown":
        data["runtime_optional_step"]["step_id"]="missing"
    elif invalid=="nonterminal":
        data["runtime_optional_step"]["step_id"]="inspect"
    elif invalid=="no_prefix":
        data["steps"]=data["steps"][1:]
    elif invalid=="agent":
        data["steps"][0].update(executor="AGENT",capability="text.statistics.v1")
    elif invalid=="component_after_optional":
        data["components"]=(ProcedureComponent(alias="child",after_step_id="extra",
            template_id=uuid4(),template_version=1),)
    else:
        data.update(policy="PARAMETERIZED",parameters=(ParameterSpec(name="choice",kind="BOOLEAN"),))
        data["step_conditions"]={"extra" if invalid=="start_guard" else "inspect":
                                 ProcedureCondition(parameter="choice",equals=True)}
    with pytest.raises(ValidationError):
        ProcedureDefinition.model_validate(data)


def test_runtime_branch_is_part_of_definition_hash_and_cannot_be_embedded_as_leaf():
    from test_procedure_composition import leaf
    defined=method()
    legacy=defined.model_dump(mode="json")
    del legacy["runtime_optional_step"]
    old=ProcedureDefinition.model_validate(legacy)
    assert old.model_dump(mode="json")==legacy
    assert procedure_content_hash(old)!=procedure_content_hash(defined)
    parent=leaf(components=(ProcedureComponent(alias="child",after_step_id="prepare",
         template_id=uuid4(),template_version=1),))
    with pytest.raises(ValueError,match="runtime branch cannot be embedded"):
        resolve_components(parent,lambda *_:defined)
    parent_data=defined.model_dump(mode="python")
    parent_data["components"]=(ProcedureComponent(alias="child",after_step_id="inspect",
        template_id=uuid4(),template_version=1),)
    parent=ProcedureDefinition.model_validate(parent_data)
    agent=leaf(steps=(ProcedureStep(step_id="analyze",executor="AGENT",
        capability="text.statistics.v1",instruction="Analyze local input",success_test="Result available"),))
    with pytest.raises(ValueError,match="USER-only"):
        resolve_components(parent,lambda *_:agent)


@pytest.fixture
def postgres():
    return pytest.importorskip("psycopg")


def setup(dsn,*,with_task=False):
    from test_phase3_procedures import call,actor
    from test_phase3_runs import published,start_command
    from persona_agent.procedure_run_state import start_procedure_run
    from test_phase3_tasks import make_goal,make_task
    user,persona,instance,conv,template=published(dsn,defined=method())
    goal=task=None
    if with_task:
        goal=make_goal(dsn,user,instance,conv)
        task,_,_=make_task(dsn,user,instance,conv,goal,1)
    start=start_command(dsn,user,instance,conv,template,task=task)
    call(dsn,start_procedure_run,actor(user),start)
    return user,instance,conv,start.run_id,goal,task


def read(dsn,user,instance,run):
    from test_phase3_procedures import call,actor
    from persona_agent.procedure_run_state import read_procedure_run
    return call(dsn,read_procedure_run,actor(user),instance,run)


def confirm_prefix(dsn,user,instance,conv,run):
    from test_phase3_runs import record
    view=read(dsn,user,instance,run)
    step=view.steps[0]
    reported=record(dsn,user,instance,conv,run,view.version,"inspect",step.version,"USER_REPORTED_DONE")
    return record(dsn,user,instance,conv,run,reported.version,"inspect",reported.step_version,"USER_CONFIRMED")


def command(dsn,user,instance,conv,run,decision,*,view=None):
    from test_phase3_procedures import turn
    from persona_agent.procedure_run_contracts import DecideRuntimeBranchCommand
    view=view or read(dsn,user,instance,run)
    text=("The initial check indicates an additional review is needed."
          if decision=="INCLUDE" else "The initial check does not require the optional additional review.")
    source=turn(dsn,user,instance,conv,text)
    return DecideRuntimeBranchCommand(instance_id=instance,expected_generation=1,
        idempotency_key=uuid4().hex,conversation_id=conv,evidence_turn_id=source.turn_id,
        evidence_quote=text,run_id=run,expected_run_version=view.version,
        step_id="extra",expected_step_version=view.steps[-1].version,
        expected_revision=view.runtime_branch.revision,decision=decision,reason=text)


def decide(dsn,user,instance,cmd):
    from test_phase3_procedures import call,actor,approve
    from persona_agent.procedure_runtime_branch import decide_runtime_branch
    return call(dsn,decide_runtime_branch,actor(user),approve(dsn,user,instance,cmd))


@pytest.mark.parametrize("decision",["INCLUDE","SKIP"])
def test_runtime_decision_requires_prefix_and_separate_approval_and_never_completes_task(
    dsn,postgres,decision,
):
    from test_phase3_procedures import call,actor,approve
    from test_phase3_runs import record,run_status
    from persona_agent.procedure_runtime_branch import decide_runtime_branch
    from persona_agent.runtime import PermissionDenied,VersionConflict,IdempotencyConflict
    from persona_agent.task_state import list_tasks
    user,instance,conv,run,goal,task=setup(dsn,with_task=True)
    view=read(dsn,user,instance,run)
    assert view.runtime_branch.state=="PENDING" and not view.runtime_branch.prefix_ready
    assert view.steps[-1].status=="AWAITING_DECISION" and view.next_step_id=="inspect"
    early=command(dsn,user,instance,conv,run,decision)
    with pytest.raises(VersionConflict,match="confirmed current prefix"):
        decide(dsn,user,instance,early)
    with pytest.raises(VersionConflict,match="current INCLUDE"):
        record(dsn,user,instance,conv,run,1,"extra",1,"USER_REPORTED_DONE")
    prefix=confirm_prefix(dsn,user,instance,conv,run)
    view=read(dsn,user,instance,run)
    assert view.next_step_id is None and view.runtime_branch.prefix_ready
    with pytest.raises(VersionConflict,match="all user steps"):
        run_status(dsn,user,instance,conv,run,view.version,"FINISH")
    cmd=command(dsn,user,instance,conv,run,decision)
    with pytest.raises(PermissionDenied):
        call(dsn,decide_runtime_branch,actor(user),cmd)
    approved=approve(dsn,user,instance,cmd)
    result=call(dsn,decide_runtime_branch,actor(user),approved)
    assert result.action=="RUNTIME_BRANCH_DECIDED"
    assert result.version==prefix.version+1 and result.step_version==2
    assert call(dsn,decide_runtime_branch,actor(user),approved).replayed
    with pytest.raises(IdempotencyConflict):
        call(dsn,decide_runtime_branch,actor(user),approved.model_copy(update={"decision":"SKIP" if decision=="INCLUDE" else "INCLUDE"}))
    after=read(dsn,user,instance,run)
    assert after.runtime_branch.state==decision and after.runtime_branch.revision==1
    assert after.runtime_branch.event_id==result.event_id and after.steps[0]==view.steps[0]
    assert after.steps[-1].last_step_event_id is None
    if decision=="INCLUDE":
        assert after.next_step_id=="extra" and after.steps[-1].status=="NOT_STARTED"
        with pytest.raises(VersionConflict,match="all user steps"):
            run_status(dsn,user,instance,conv,run,after.version,"FINISH")
        report=record(dsn,user,instance,conv,run,after.version,"extra",2,"USER_REPORTED_DONE")
        done=record(dsn,user,instance,conv,run,report.version,"extra",report.step_version,"USER_CONFIRMED")
        version=done.version
    else:
        assert after.next_step_id is None and after.steps[-1].status=="SKIPPED"
        with pytest.raises(VersionConflict,match="current INCLUDE"):
            record(dsn,user,instance,conv,run,after.version,"extra",2,"USER_REPORTED_DONE")
        version=after.version
    finished=run_status(dsn,user,instance,conv,run,version,"FINISH")
    final=read(dsn,user,instance,run)
    assert final.status=="USER_CONFIRMED" and final.version==finished.version
    assert not final.runtime_branch.choice_change_allowed and not final.operation_dispatch_authorized
    assert call(dsn,list_tasks,actor(user),instance,goal)[0].status=="PLANNED"
    with postgres.connect(dsn,autocommit=True) as conn:
        evidence=conn.execute(
            "SELECT prefix_step_events FROM procedure_runtime_branch_decisions WHERE run_id=%s",(run,)).fetchone()[0]
        assert evidence=={"inspect":str(prefix.step_event_id)}
        assert conn.execute("SELECT count(*) FROM operations WHERE task_id=%s",(task,)).fetchone()==(0,)
        if decision=="SKIP":
            assert conn.execute(
                "SELECT count(*) FROM procedure_run_step_events WHERE run_id=%s AND step_id='extra'",(run,)).fetchone()==(0,)
        with pytest.raises(postgres.Error,match="immutable"):
            conn.execute("DELETE FROM procedure_runtime_branch_decisions WHERE run_id=%s",(run,))


def test_untouched_path_can_be_revised_without_rewriting_prefix_or_step_identity(dsn,postgres):
    from test_phase3_procedures import call,actor,approve
    from persona_agent.procedure_runtime_branch import decide_runtime_branch
    from persona_agent.runtime import VersionConflict,PermissionDenied
    user,instance,conv,run,_,_=setup(dsn)
    confirm_prefix(dsn,user,instance,conv,run)
    before=read(dsn,user,instance,run)
    first=decide(dsn,user,instance,command(dsn,user,instance,conv,run,"SKIP"))
    old=command(dsn,user,instance,conv,run,"INCLUDE")
    second=decide(dsn,user,instance,old)
    assert second.step_version==first.step_version+1
    third=decide(dsn,user,instance,command(dsn,user,instance,conv,run,"SKIP"))
    after=read(dsn,user,instance,run)
    assert after.runtime_branch.revision==3 and after.runtime_branch.state=="SKIP"
    assert after.steps[0]==before.steps[0] and after.steps[-1].step==before.steps[-1].step
    assert after.steps[-1].last_step_event_id is None
    with pytest.raises(VersionConflict):
        decide(dsn,user,instance,old.model_copy(update={"idempotency_key":uuid4().hex}))
    with pytest.raises(PermissionDenied):
        read(dsn,uuid4(),instance,run)
    with postgres.connect(dsn,autocommit=True) as conn:
        assert conn.execute(
            """SELECT revision,decision,event_id FROM procedure_runtime_branch_decisions
               WHERE run_id=%s ORDER BY revision""",(run,)).fetchall()==[
                   (1,"SKIP",first.event_id),(2,"INCLUDE",second.event_id),(3,"SKIP",third.event_id)]
        assert conn.execute("SELECT count(*) FROM procedure_run_step_events WHERE run_id=%s",(run,)).fetchone()==(2,)


@pytest.mark.parametrize("exposure",["attempt","generated"])
def test_exposed_optional_step_cannot_be_removed_from_path(dsn,postgres,exposure):
    from test_phase3_runs import record
    from test_mvp06b_guided_procedures import answer
    from persona_agent.runtime import VersionConflict
    user,instance,conv,run,_,_=setup(dsn)
    confirm_prefix(dsn,user,instance,conv,run)
    included=decide(dsn,user,instance,command(dsn,user,instance,conv,run,"INCLUDE"))
    if exposure=="attempt":
        record(dsn,user,instance,conv,run,included.version,"extra",included.step_version,"ATTEMPTED")
    else:
        _,reply=answer(dsn,user,instance,conv,"Continue procedure: Reviewed verification.",deliver=False)
        assert INSTRUCTION in reply.text
    before=read(dsn,user,instance,run)
    assert not before.runtime_branch.choice_change_allowed
    with pytest.raises(VersionConflict,match="after instruction or execution evidence"):
        decide(dsn,user,instance,command(dsn,user,instance,conv,run,"SKIP"))
    assert read(dsn,user,instance,run)==before


@pytest.mark.parametrize("decision",["INCLUDE","SKIP"])
def test_prefix_correction_requires_fresh_observation_after_reconfirmation(dsn,postgres,decision):
    from test_phase3_procedures import call,actor
    from test_phase3_runs import correction,record,run_status
    from persona_agent.procedure_run_state import correct_procedure_step
    from persona_agent.runtime import VersionConflict
    user,instance,conv,run,_,_=setup(dsn)
    first=confirm_prefix(dsn,user,instance,conv,run)
    result=decide(dsn,user,instance,command(dsn,user,instance,conv,run,decision))
    if decision=="INCLUDE":
        record(dsn,user,instance,conv,run,result.version,"extra",result.step_version,"ATTEMPTED")
    before=read(dsn,user,instance,run)
    fix=correction(dsn,user,instance,conv,run,before.version,"inspect",
                   before.steps[0].version,first.step_event_id)
    call(dsn,correct_procedure_step,actor(user),fix)
    stale=read(dsn,user,instance,run)
    assert stale.runtime_branch.state=="REASSESSMENT_REQUIRED" and stale.next_step_id=="inspect"
    assert not stale.evidence_current and not stale.steps[-1].evidence_current
    assert stale.steps[-1].status==before.steps[-1].status
    with pytest.raises(VersionConflict,match="confirmed current prefix"):
        decide(dsn,user,instance,command(dsn,user,instance,conv,run,decision))
    new_prefix=confirm_prefix(dsn,user,instance,conv,run)
    repaired=read(dsn,user,instance,run)
    assert repaired.runtime_branch.state=="REASSESSMENT_REQUIRED" and repaired.runtime_branch.prefix_ready
    assert repaired.next_step_id is None
    with pytest.raises(VersionConflict,match="run source evidence"):
        run_status(dsn,user,instance,conv,run,repaired.version,"FINISH")
    renewed=decide(dsn,user,instance,command(dsn,user,instance,conv,run,decision))
    after=read(dsn,user,instance,run)
    assert after.runtime_branch.state==decision and after.runtime_branch.revision==2
    assert after.steps[-1]==before.steps[-1] and after.evidence_current
    assert renewed.step_version==before.steps[-1].version
    with postgres.connect(dsn,autocommit=True) as conn:
        pins=conn.execute(
            "SELECT prefix_step_events FROM procedure_runtime_branch_decisions WHERE run_id=%s ORDER BY revision",
            (run,)).fetchall()
        assert pins==[({"inspect":str(first.step_event_id)},),({"inspect":str(new_prefix.step_event_id)},)]


def test_withdrawn_skip_invalidates_finished_evaluation_without_erasing_history(dsn,postgres):
    from test_phase3_procedures import call,actor
    from test_phase3_runs import run_status
    from test_phase3_learning import evaluation_command
    from persona_agent.procedure_learning_state import evaluate_procedure_run,read_procedure_evaluations
    from workflow_evidence_helpers import link_memory,invalidate
    user,instance,conv,run,_,_=setup(dsn)
    prefix=confirm_prefix(dsn,user,instance,conv,run)
    cmd=command(dsn,user,instance,conv,run,"SKIP")
    skipped=decide(dsn,user,instance,cmd)
    finished=run_status(dsn,user,instance,conv,run,skipped.version,"FINISH")
    assessment=evaluation_command(dsn,user,instance,conv,run,finished.version,
        outcome="USER_REPORTED_SUCCESS",criteria=((1,"USER_REPORTED_MET"),),step_events=(prefix.step_event_id,))
    call(dsn,evaluate_procedure_run,actor(user),assessment)
    assert call(dsn,read_procedure_evaluations,actor(user),instance,run)[0].evidence_current
    invalidate(dsn,user,instance,link_memory(dsn,user,instance,conv,cmd.evidence_turn_id),"EXPIRE")
    stale=read(dsn,user,instance,run)
    assert stale.status=="USER_CONFIRMED" and stale.steps[-1].status=="SKIPPED"
    assert stale.runtime_branch.state=="REASSESSMENT_REQUIRED" and not stale.evidence_current
    assert not call(dsn,read_procedure_evaluations,actor(user),instance,run)[0].evidence_current
    renewed=decide(dsn,user,instance,command(dsn,user,instance,conv,run,"SKIP"))
    assert read(dsn,user,instance,run).runtime_branch.state=="SKIP"
    assert not call(dsn,read_procedure_evaluations,actor(user),instance,run)[0].evidence_current
    fresh=evaluation_command(dsn,user,instance,conv,run,renewed.version,
        outcome="USER_REPORTED_SUCCESS",prior=assessment.evaluation_id,
        criteria=((1,"USER_REPORTED_MET"),),step_events=(prefix.step_event_id,))
    call(dsn,evaluate_procedure_run,actor(user),fresh)
    evaluations=call(dsn,read_procedure_evaluations,actor(user),instance,run)
    assert evaluations[0].evidence_current and not evaluations[1].evidence_current


def test_concurrent_runtime_decisions_cas_one_winner(dsn,postgres):
    from test_phase3_procedures import call,actor,approve
    from persona_agent.procedure_runtime_branch import decide_runtime_branch
    from persona_agent.runtime import VersionConflict
    user,instance,conv,run,_,_=setup(dsn)
    confirm_prefix(dsn,user,instance,conv,run)
    commands=[approve(dsn,user,instance,command(dsn,user,instance,conv,run,choice))
              for choice in ("INCLUDE","SKIP")]
    def submit(cmd):
        try:
            return call(dsn,decide_runtime_branch,actor(user),cmd)
        except VersionConflict:
            return None
    with ThreadPoolExecutor(max_workers=2) as workers:
        results=list(workers.map(submit,commands))
    assert sum(x is not None for x in results)==1
    assert read(dsn,user,instance,run).runtime_branch.revision==1
    with postgres.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT count(*) FROM procedure_runtime_branch_decisions WHERE run_id=%s",(run,)).fetchone()==(1,)


def test_late_branch_source_withdrawal_rolls_back_receipt_event_and_step(dsn,postgres,monkeypatch):
    from test_phase3_procedures import call,actor,approve
    import persona_agent.procedure_runtime_branch as owner
    from persona_agent.runtime import VersionConflict
    from workflow_evidence_helpers import link_memory,invalidate
    user,instance,conv,run,_,_=setup(dsn)
    confirm_prefix(dsn,user,instance,conv,run)
    cmd=command(dsn,user,instance,conv,run,"SKIP")
    approved=approve(dsn,user,instance,cmd)
    saved=link_memory(dsn,user,instance,conv,cmd.evidence_turn_id)
    original=owner.lock_scope
    def expire_then_lock(cur,uid,iid):
        invalidate(dsn,user,instance,saved,"EXPIRE")
        return original(cur,uid,iid)
    monkeypatch.setattr(owner,"lock_scope",expire_then_lock)
    before=read(dsn,user,instance,run)
    with pytest.raises(VersionConflict,match="source evidence requires reassessment"):
        call(dsn,owner.decide_runtime_branch,actor(user),approved)
    assert read(dsn,user,instance,run)==before
    with postgres.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT count(*) FROM procedure_runtime_branch_decisions WHERE run_id=%s",(run,)).fetchone()==(0,)
        assert conn.execute(
            """SELECT count(*) FROM command_receipts WHERE user_id=%s AND instance_id=%s
               AND command_type='procedure.run.branch.decide.v1'""",(user,instance)).fetchone()==(0,)
        assert conn.execute(
            """SELECT count(*) FROM events WHERE user_id=%s AND instance_id=%s
               AND event_type='procedure.run.branch.decided.v1'""",(user,instance)).fetchone()==(0,)


def test_pending_guidance_and_late_delivery_never_instruct_stale_optional_step(dsn,postgres):
    from test_phase3_procedures import call,actor
    from test_mvp06b_guided_procedures import answer,DONE,CONFIRM
    from persona_agent.conversation import acknowledge_text_delivery
    from persona_agent.conversation_contracts import InvalidatedResponse
    from persona_agent.procedure_run_contracts import AcknowledgeProcedureInstructionCommand
    from persona_agent.procedure_run_state import acknowledge_procedure_instruction
    from persona_agent.runtime import VersionConflict
    from workflow_evidence_helpers import link_memory,invalidate
    user,instance,conv,run,_,_=setup(dsn)
    _,first=answer(dsn,user,instance,conv,"Guide me through procedure: Reviewed verification.")
    assert "Perform the initial check." in first.text and INSTRUCTION not in first.text
    answer(dsn,user,instance,conv,DONE)
    _,prompt=answer(dsn,user,instance,conv,CONFIRM)
    assert QUESTION in prompt.text and INSTRUCTION not in prompt.text
    assert read(dsn,user,instance,run).runtime_branch.state=="PENDING"
    _,skip=answer(dsn,user,instance,conv,"Skip this step.")
    assert QUESTION in skip.text and INSTRUCTION not in skip.text
    assert read(dsn,user,instance,run).steps[-1].status=="AWAITING_DECISION"
    cmd=command(dsn,user,instance,conv,run,"INCLUDE")
    decide(dsn,user,instance,cmd)
    fresh=uuid4()
    message="Continue procedure: Reviewed verification."
    request,guide=answer(dsn,user,instance,fresh,message,deliver=False)
    assert INSTRUCTION in guide.text
    invalidate(dsn,user,instance,link_memory(dsn,user,instance,conv,cmd.evidence_turn_id),"EXPIRE")
    # Withdrawal invalidates the outer Conversation response fence before
    # the Procedure binding callback runs. Do not weaken that protection.
    with pytest.raises(InvalidatedResponse,match="response evidence no longer current"):
        call(dsn,acknowledge_text_delivery,actor(user),guide.response_id)
    view=read(dsn,user,instance,run)
    assert view.runtime_branch.state=="REASSESSMENT_REQUIRED"
    assert view.steps[-1].status=="NOT_STARTED" and view.steps[-1].last_step_event_id is None
    # Also exercise the typed Procedure admission boundary independently:
    # the stale branch must be rejected before checking delivery status.
    typed=AcknowledgeProcedureInstructionCommand(
        instance_id=instance,expected_generation=1,idempotency_key=uuid4().hex,
        conversation_id=fresh,evidence_turn_id=request.turn_id,evidence_quote=message,
        run_id=run,expected_run_version=view.version,step_id="extra",
        expected_step_version=view.steps[-1].version,response_id=guide.response_id)
    with pytest.raises(VersionConflict,match="current INCLUDE"):
        call(dsn,acknowledge_procedure_instruction,actor(user),typed)
    assert read(dsn,user,instance,run)==view
    _,again=answer(dsn,user,instance,uuid4(),message)
    assert QUESTION in again.text and INSTRUCTION not in again.text
    with postgres.connect(dsn,autocommit=True) as conn:
        assert conn.execute(
            "SELECT bound_at FROM procedure_guidance_responses WHERE response_id=%s",(guide.response_id,)).fetchone()==(None,)
        assert conn.execute(
            "SELECT delivery_status FROM conversation_responses WHERE response_id=%s",(guide.response_id,)).fetchone()==("GENERATED",)
        assert conn.execute(
            "SELECT count(*) FROM procedure_run_step_events WHERE run_id=%s AND step_id='extra'",(run,)).fetchone()==(0,)
        assert conn.execute(
            "SELECT count(*) FROM command_receipts WHERE user_id=%s AND instance_id=%s AND idempotency_key=%s",
            (user,instance,typed.idempotency_key)).fetchone()==(0,)


def test_runtime_choice_rechecks_goal_dependency_at_admission(dsn,postgres):
    from test_goal_dependency_readiness import create_root
    from test_goal_relationships import change
    from persona_agent.runtime import VersionConflict
    user,instance,conv,run,goal,_=setup(dsn,with_task=True)
    confirm_prefix(dsn,user,instance,conv,run)
    prerequisite=create_root(dsn,user,instance,conv,"unfinished prerequisite")
    change(dsn,user,instance,goal,prerequisite)
    with pytest.raises(VersionConflict,match="PREREQUISITE_UNFINISHED"):
        decide(dsn,user,instance,command(dsn,user,instance,conv,run,"INCLUDE"))
    view=read(dsn,user,instance,run)
    assert view.runtime_branch.state=="PENDING" and view.steps[-1].status=="AWAITING_DECISION"
