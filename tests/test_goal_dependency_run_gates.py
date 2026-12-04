"""Goal dependency readiness for previously admitted Tasks and Procedure runs."""
from uuid import uuid4

import pytest
psycopg=pytest.importorskip("psycopg")

from persona_agent.goal_contracts import SelectGoalStrategyCommand
from persona_agent.goal_relationships import list_goal_relationships
from persona_agent.goal_lifecycle import reopen_achieved_goal
from persona_agent.procedure_run_state import (
    start_procedure_run,read_procedure_run,set_procedure_run_status,
)
from persona_agent.procedure_state import create_personalized_approach
from persona_agent.runtime import VersionConflict
from persona_agent.task_state import list_tasks
from test_phase3_goals import actor,call,turn,authorize,lifecycle_command,strategy,choose
from test_phase3_tasks import make_task,report_done,confirm_done
from test_phase3_runs import published,start_command,run_status
from test_phase3_procedures import variant_command
from test_goal_dependency_readiness import setup,create_root,version,achieved
from test_goal_relationships import change
from workflow_evidence_helpers import link_memory,invalidate


def test_task_readiness_inherits_new_root_dependency_without_rewriting_completion(dsn):
    user,instance,conv,(a,b)=setup(dsn,2)
    child=create_root(dsn,user,instance,conv,"child repair",parent=a,parent_version=1)
    planned,_,_=make_task(dsn,user,instance,conv,child,version(dsn,user,instance,child))
    finished,_,_=make_task(dsn,user,instance,conv,child,version(dsn,user,instance,child))
    reported=report_done(dsn,user,instance,conv,finished,1)
    confirm_done(dsn,user,instance,conv,finished,reported.version,reported.report_id)

    def views():
        return {r.task_id:r for r in call(dsn,list_tasks,actor(user),instance,child)}

    before=views()
    assert before[planned].actionable and before[finished].effective_completion
    change(dsn,user,instance,a,b)
    waiting=views()
    assert not waiting[planned].actionable
    assert "GOAL_PREREQUISITE_UNFINISHED" in waiting[planned].blockers
    assert waiting[finished]==before[finished]
    report,_,_=achieved(dsn,user,instance,conv,b)
    assert views()[planned].actionable
    saved=link_memory(dsn,user,instance,conv,report.evidence_turn_id)
    invalidate(dsn,user,instance,saved,"EXPIRE")
    stale=views()
    assert not stale[planned].actionable
    assert "GOAL_PREREQUISITE_REQUIRES_REASSESSMENT" in stale[planned].blockers
    assert stale[finished]==before[finished]
    change(dsn,user,instance,a,b,action="REMOVE",revision=1)
    assert views()==before


def test_task_bound_procedure_start_and_resume_revalidate_inherited_dependencies(dsn):
    user,_,instance,conv,template=published(dsn)
    a=create_root(dsn,user,instance,conv,"repair room")
    b=create_root(dsn,user,instance,conv,"prepare room")
    child=create_root(dsn,user,instance,conv,"child repair",parent=a,parent_version=1)
    task,_,_=make_task(dsn,user,instance,conv,child,version(dsn,user,instance,child))
    change(dsn,user,instance,a,b)
    start=start_command(dsn,user,instance,conv,template,task=task)
    with pytest.raises(VersionConflict,match="PREREQUISITE_UNFINISHED"):
        call(dsn,start_procedure_run,actor(user),start)
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT count(*) FROM procedure_runs WHERE run_id=%s",
                            (start.run_id,)).fetchone()==(0,)
        assert conn.execute("SELECT count(*) FROM command_receipts WHERE user_id=%s AND instance_id=%s AND idempotency_key=%s",
                            (user,instance,start.idempotency_key)).fetchone()==(0,)
    _,_,closed=achieved(dsn,user,instance,conv,b)
    created=call(dsn,start_procedure_run,actor(user),start)
    assert created.action=="RUN_STARTED"
    assert call(dsn,start_procedure_run,actor(user),start).replayed
    paused=run_status(dsn,user,instance,conv,start.run_id,created.version,"PAUSE")
    before=call(dsn,read_procedure_run,actor(user),instance,start.run_id)
    reopen=lifecycle_command(dsn,user,instance,conv,b,version(dsn,user,instance,b),"reopen",
                            closure_id=closed.entity_id,reason="The prerequisite needs more work.")
    call(dsn,reopen_achieved_goal,actor(user),authorize(dsn,user,instance,reopen))
    assert "GOAL_PREREQUISITE_UNFINISHED" in call(dsn,list_tasks,actor(user),instance,child)[0].blockers
    with pytest.raises(VersionConflict,match="PREREQUISITE_UNFINISHED"):
        run_status(dsn,user,instance,conv,start.run_id,paused.version,"RESUME")
    assert call(dsn,read_procedure_run,actor(user),instance,start.run_id)==before
    change(dsn,user,instance,a,b,action="REMOVE",revision=1)
    assert run_status(dsn,user,instance,conv,start.run_id,paused.version,"RESUME").action=="RUN_RESUMED"


def private_variant(dsn,user,instance,conv,template,goal):
    source=turn(dsn,user,instance,conv,"Try planning meals on Sundays")
    sid,_=strategy(dsn,user,instance,conv,source,goal,"Use the pinned procedure")
    command=SelectGoalStrategyCommand(instance_id=instance,expected_generation=1,
        idempotency_key=uuid4().hex,conversation_id=conv,evidence_turn_id=source.turn_id,
        evidence_quote="Try planning meals on Sundays",goal_id=goal,strategy_id=sid,
        expected_goal_version=version(dsn,user,instance,goal))
    choose(dsn,user,instance,command)
    variant=variant_command(dsn,user,instance,conv,template,1,goal=goal,strategy=sid)
    call(dsn,create_personalized_approach,actor(user),variant)
    return variant.variant_id


def test_variant_only_and_dual_bound_runs_check_both_root_graphs(dsn):
    user,_,instance,conv,template=published(dsn)
    a,b,c,d=[create_root(dsn,user,instance,conv,title) for title in
             ("task goal","task prerequisite","variant goal","variant prerequisite")]
    task,_,_=make_task(dsn,user,instance,conv,a,version(dsn,user,instance,a))
    variant=private_variant(dsn,user,instance,conv,template,c)
    change(dsn,user,instance,a,b)
    change(dsn,user,instance,c,d)
    single=start_command(dsn,user,instance,conv,template,variant=variant,revision=1)
    both=start_command(dsn,user,instance,conv,template,variant=variant,revision=1,task=task)
    with pytest.raises(VersionConflict,match="PREREQUISITE_UNFINISHED"):
        call(dsn,start_procedure_run,actor(user),single)
    with pytest.raises(VersionConflict,match="PREREQUISITE_UNFINISHED"):
        call(dsn,start_procedure_run,actor(user),both)
    _,_,closed_d=achieved(dsn,user,instance,conv,d)
    assert call(dsn,start_procedure_run,actor(user),single).action=="RUN_STARTED"
    with pytest.raises(VersionConflict,match="PREREQUISITE_UNFINISHED"):
        call(dsn,start_procedure_run,actor(user),both)
    achieved(dsn,user,instance,conv,b)
    assert call(dsn,start_procedure_run,actor(user),both).action=="RUN_STARTED"
    for cmd in (single,both):
        run_status(dsn,user,instance,conv,cmd.run_id,1,"PAUSE")
    reopen=lifecycle_command(dsn,user,instance,conv,d,version(dsn,user,instance,d),"reopen",
                            closure_id=closed_d.entity_id,reason="The variant prerequisite was not finished.")
    call(dsn,reopen_achieved_goal,actor(user),authorize(dsn,user,instance,reopen))
    for cmd in (single,both):
        with pytest.raises(VersionConflict,match="PREREQUISITE_UNFINISHED"):
            run_status(dsn,user,instance,conv,cmd.run_id,2,"RESUME")
        assert call(dsn,read_procedure_run,actor(user),instance,cmd.run_id).status=="PAUSED"


def test_guided_resume_refuses_without_losing_conversation_or_progress(dsn):
    from test_mvp06b_guided_procedures import nginx_definition,answer,RESUME,START
    user,_,instance,conv,template=published(dsn,defined=nginx_definition())
    a=create_root(dsn,user,instance,conv,"configure local endpoint")
    b=create_root(dsn,user,instance,conv,"prepare local endpoint")
    task,_,_=make_task(dsn,user,instance,conv,a,version(dsn,user,instance,a))
    start=start_command(dsn,user,instance,conv,template,task=task)
    call(dsn,start_procedure_run,actor(user),start)
    answer(dsn,user,instance,conv,START)
    view=call(dsn,read_procedure_run,actor(user),instance,start.run_id)
    paused=run_status(dsn,user,instance,conv,start.run_id,view.version,"PAUSE")
    before=call(dsn,read_procedure_run,actor(user),instance,start.run_id)
    change(dsn,user,instance,a,b)
    answer(dsn,user,instance,conv,RESUME)
    _,reply=answer(dsn,user,instance,conv,"Confirm procedure resume.")
    assert "prerequisite" in reply.text and "remains paused" in reply.text
    assert call(dsn,read_procedure_run,actor(user),instance,start.run_id)==before
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute(
            """SELECT count(*) FROM events WHERE user_id=%s AND instance_id=%s
               AND event_type='procedure.run.status.v1'
               AND payload->>'run_id'=%s AND payload->>'action'='RESUME'""",
            (user,instance,str(start.run_id))).fetchone()==(0,)
    achieved(dsn,user,instance,conv,b)
    answer(dsn,user,instance,conv,RESUME)
    answer(dsn,user,instance,conv,"Confirm procedure resume.")
    after=call(dsn,read_procedure_run,actor(user),instance,start.run_id)
    assert after.status=="ACTIVE" and after.version==paused.version+1

def guided_dependency_run(dsn,*,variant_only=False):
    from test_mvp06b_guided_procedures import nginx_definition
    user,_,instance,conv,template=published(dsn,defined=nginx_definition())
    a=create_root(dsn,user,instance,conv,"configure local endpoint")
    b=create_root(dsn,user,instance,conv,"prepare local endpoint")
    if variant_only:
        variant=private_variant(dsn,user,instance,conv,template,a)
        start=start_command(dsn,user,instance,conv,template,variant=variant,revision=1)
    else:
        child=create_root(dsn,user,instance,conv,"child endpoint",parent=a,parent_version=1)
        task,_,_=make_task(dsn,user,instance,conv,child,version(dsn,user,instance,child))
        start=start_command(dsn,user,instance,conv,template,task=task)
    change(dsn,user,instance,a,b)
    _,_,closed=achieved(dsn,user,instance,conv,b)
    call(dsn,start_procedure_run,actor(user),start)
    return user,instance,conv,a,b,closed.entity_id,start.run_id


def reopen_prerequisite(dsn,user,instance,b,closure):
    # A separate conversation preserves the exact adjacent guidance
    # challenge. Only the dependency changes.
    cmd=lifecycle_command(dsn,user,instance,uuid4(),b,version(dsn,user,instance,b),"reopen",
                            closure_id=closure,reason="The prerequisite requires more work.")
    call(dsn,reopen_achieved_goal,actor(user),authorize(dsn,user,instance,cmd))


@pytest.mark.parametrize("variant_only",[False,True])
def test_continuing_guidance_blocks_without_changing_active_run(dsn,variant_only):
    from test_mvp06b_guided_procedures import answer,START,CONTINUE
    user,instance,conv,a,b,closure,run=guided_dependency_run(dsn,variant_only=variant_only)
    answer(dsn,user,instance,conv,START)
    before=call(dsn,read_procedure_run,actor(user),instance,run)
    assert before.steps[0].status=="INSTRUCTED"
    reopen_prerequisite(dsn,user,instance,b,closure)
    for message in (CONTINUE,"Repeat this step.","Previous step.","Clarify this step.","Skip this step."):
        _,reply=answer(dsn,user,instance,conv,message)
        assert "goal prerequisite" in reply.text
        assert before.steps[0].step.instruction not in reply.text
        assert call(dsn,read_procedure_run,actor(user),instance,run)==before
    change(dsn,user,instance,a,b,action="REMOVE",revision=1)
    _,reply=answer(dsn,user,instance,conv,CONTINUE)
    assert before.steps[0].step.instruction in reply.text


def test_guided_historical_report_and_confirmation_do_not_issue_next_instruction(dsn):
    from test_mvp06b_guided_procedures import answer,START,DONE,CONFIRM
    user,instance,conv,a,b,closure,run=guided_dependency_run(dsn)
    answer(dsn,user,instance,conv,START)
    reopen_prerequisite(dsn,user,instance,b,closure)
    _,report=answer(dsn,user,instance,conv,DONE)
    assert "user-reported done, not independently verified" in report.text
    _,confirmation=answer(dsn,user,instance,conv,CONFIRM)
    assert "Step user-confirmed" in confirmation.text
    assert "goal prerequisite" in confirmation.text
    view=call(dsn,read_procedure_run,actor(user),instance,run)
    assert view.status=="ACTIVE"
    assert [s.status for s in view.steps]==["USER_CONFIRMED"]+["NOT_STARTED"]*3
    assert view.steps[1].step.instruction not in confirmation.text


@pytest.mark.parametrize("already_instructed",[False,True])
def test_dependency_change_between_generation_and_delivery_leaves_binding_unbound(dsn,already_instructed):
    from test_mvp06b_guided_procedures import answer,START,CONTINUE
    from persona_agent.conversation import acknowledge_text_delivery
    from persona_agent.procedure_run_contracts import AcknowledgeProcedureInstructionCommand
    from persona_agent.procedure_run_state import acknowledge_procedure_instruction
    user,instance,conv,a,b,closure,run=guided_dependency_run(dsn)
    if already_instructed:
        answer(dsn,user,instance,conv,START)
    message=CONTINUE if already_instructed else START
    request,reply=answer(dsn,user,instance,conv,message,deliver=False)
    before=call(dsn,read_procedure_run,actor(user),instance,run)
    assert before.steps[0].step.instruction in reply.text
    reopen_prerequisite(dsn,user,instance,b,closure)
    delivered=call(dsn,acknowledge_text_delivery,actor(user),reply.response_id)
    assert delivered.delivery_status=="DELIVERED"
    assert call(dsn,acknowledge_text_delivery,actor(user),reply.response_id).replayed
    assert call(dsn,read_procedure_run,actor(user),instance,run)==before
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute(
            "SELECT bound_at FROM procedure_guidance_responses WHERE response_id=%s",
            (reply.response_id,)).fetchone()==(None,)
        assert conn.execute(
            "SELECT count(*) FROM procedure_run_step_events WHERE run_id=%s AND response_id=%s",
            (run,reply.response_id)).fetchone()==(0,)
    cmd=AcknowledgeProcedureInstructionCommand(
        instance_id=instance,expected_generation=1,idempotency_key=uuid4().hex,
        conversation_id=conv,evidence_turn_id=request.turn_id,evidence_quote=message,
        run_id=run,expected_run_version=before.version,step_id=before.steps[0].step_id,
        expected_step_version=before.steps[0].version,response_id=reply.response_id)
    with pytest.raises(VersionConflict,match="PREREQUISITE_UNFINISHED"):
        call(dsn,acknowledge_procedure_instruction,actor(user),cmd)
    assert call(dsn,read_procedure_run,actor(user),instance,run)==before
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT count(*) FROM command_receipts WHERE user_id=%s AND instance_id=%s AND idempotency_key=%s",
                            (user,instance,cmd.idempotency_key)).fetchone()==(0,)
    # Fresh guide, not a replay of the unbound old response.
    change(dsn,user,instance,a,b,action="REMOVE",revision=1)
    _,fresh=answer(dsn,user,instance,conv,CONTINUE)
    assert before.steps[0].step.instruction in fresh.text
    assert call(dsn,read_procedure_run,actor(user),instance,run).steps[0].status=="INSTRUCTED"


def test_obstacle_report_survives_block_but_does_not_repeat_instruction(dsn):
    from test_mvp06b_guided_procedures import answer,START
    user,instance,conv,a,b,closure,run=guided_dependency_run(dsn)
    answer(dsn,user,instance,conv,START)
    reopen_prerequisite(dsn,user,instance,b,closure)
    _,reply=answer(dsn,user,instance,conv,"This step failed: The certificate file was not created.")
    assert "Obstacle recorded" in reply.text and "goal prerequisite" in reply.text
    view=call(dsn,read_procedure_run,actor(user),instance,run)
    assert view.steps[0].status=="FAILED"
    assert view.steps[0].step.instruction not in reply.text
