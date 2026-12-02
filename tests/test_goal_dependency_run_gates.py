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
