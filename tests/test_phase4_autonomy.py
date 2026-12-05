"""P4-04 real PostgreSQL: explicit opt-in -> ALIGN-01 -> bounded P0/P2."""
from uuid import uuid4

import pytest
psycopg=pytest.importorskip("psycopg")

from persona_agent.background_autonomy import (
    dispatch_one_background_step, run_autonomous_scan,
)
from persona_agent.lifecycle import (
    TrustedPlatformActor, EnterBackgroundCommand, BackgroundReason,
    PrimaryActivityCommand, enter_background, record_primary_activity,
)
from persona_agent.operation_contracts import (
    EffectClass,EnqueueOperation,Origin,Policy,Priority,Status,
)
from persona_agent.operation_scheduler import enqueue_operation
from persona_agent.operation_control import (
    cancel_operation,CancelOperationCommand,reap_stale_operations,
)
from persona_agent.procedure_agent_contracts import (
    AuthorizeBackgroundAgentStepCommand,
)
from persona_agent.procedure_agent_state import (
    authorize_background_agent_step, schedule_agent_step,
    run_one_agent_step,reconcile_agent_step,
)
from persona_agent.tool_contracts import (
    PROCEDURE_AGENT_OPERATION,RESOURCE_KEY,SLOW_TOOL,
)
from persona_agent.runtime import PermissionDenied, StaleSelection
from test_phase4_preparation import (
    _close_fixture_turns,call,drive_to_critical,drive_critical,
    advance_to_readiness,check,user_actor,
)
from test_phase3_agent_operations import staged
import test_phase3_procedures as procedure_fixtures


def producer(user):
    return TrustedPlatformActor(user_id=user,source_id="background.autonomous.dispatch")


def prepare_approval(dsn,user,instance,conv,run,*,operation_id=None,epoch=1):
    source=procedure_fixtures.turn(
        dsn,user,instance,conv,
        "Run the registered read-only step during my next Background session.",
    )
    command=AuthorizeBackgroundAgentStepCommand(
        instance_id=instance,expected_generation=1,
        idempotency_key=uuid4().hex,conversation_id=conv,
        evidence_turn_id=source.turn_id,
        evidence_quote="Run the registered read-only step",
        operation_id=operation_id or uuid4(),run_id=run,
        step_id="inspect",expected_run_version=1,
        expected_step_version=1,expected_task_version=1,
        max_words=5,expected_background_epoch=epoch,
    )
    return procedure_fixtures.approve(dsn,user,instance,command)


def ready(dsn,user,instance):
    call(dsn,enter_background,user_actor(user),EnterBackgroundCommand(
        instance_id=instance,expected_generation=1,expected_presence_revision=0,
        reason=BackgroundReason.EXPLICIT_DEPARTURE,
        idempotency_key=str(uuid4()),
    ))
    drive_to_critical(dsn,user,instance,limit=96)
    assert drive_critical(dsn,user,instance,limit=48).stage=="ALIGNMENT_PENDING"
    assert advance_to_readiness(dsn,user,instance).stage=="READY"


@pytest.fixture(autouse=True)
def cancel_other_queued_agent_operations(dsn):
    """Real cancellation, not direct mutation of the global P0 queue."""
    with psycopg.connect(dsn,autocommit=True) as conn:
        rows=conn.execute(
            """SELECT operation_id,user_id,version FROM operations
               WHERE operation_type=%s AND status IN ('QUEUED','RETRY_WAIT')""",
            (PROCEDURE_AGENT_OPERATION,),
        ).fetchall()
    for op,user,version in rows:
        call(dsn,cancel_operation,user_actor(user),CancelOperationCommand(
            operation_id=op,expected_version=version,
            idempotency_key=uuid4().hex,
        ))


def test_authorized_background_readonly_step_executes_with_p0_and_preserves_task(dsn,monkeypatch):
    _close_fixture_turns(dsn,monkeypatch)
    user,instance,conv,goal,task,run=staged(dsn)
    approved=prepare_approval(dsn,user,instance,conv,run)
    result=call(dsn,authorize_background_agent_step,user_actor(user),approved)
    assert result.operation_id==approved.operation_id
    assert call(dsn,authorize_background_agent_step,user_actor(user),approved).replayed
    assert check(dsn,
        "SELECT count(*) FROM operations WHERE operation_id=%s",
        (approved.operation_id,),
    )==[(0,)]
    ready(dsn,user,instance)
    admitted=call(dsn,dispatch_one_background_step,
                  producer(user),instance,1)
    assert admitted.operation_id==approved.operation_id
    assert check(dsn,
        """SELECT origin,execution_policy,priority_class,background_epoch,
                  effect_class FROM operations WHERE operation_id=%s""",
        (approved.operation_id,),
    )==[("GOAL","BACKGROUND_RESUMABLE","P2",1,"READ_ONLY")]
    assert call(dsn,dispatch_one_background_step,producer(user),instance,1) is None
    lease=call(dsn,run_one_agent_step,worker_id="p4-04-test")
    assert lease.operation_id==approved.operation_id and lease.background_epoch==1
    done=call(dsn,reconcile_agent_step,
              TrustedPlatformActor(user_id=user,source_id="p4-test-result"),
              approved.operation_id)
    assert done.resolution=="VERIFIED"
    assert check(dsn,
        "SELECT status FROM goal_tasks WHERE task_id=%s",(task,),
    )==[("PLANNED",)]
    assert check(dsn,
        "SELECT status FROM operations WHERE operation_id=%s",
        (approved.operation_id,),
    )==[("COMPLETED",)]


def test_no_background_permission_cannot_dispatch_foreground_p1_approval(dsn,monkeypatch):
    _close_fixture_turns(dsn,monkeypatch)
    user,instance,conv,_,task,run=staged(dsn)
    from persona_agent.procedure_agent_contracts import AuthorizeAgentStepCommand
    src=procedure_fixtures.turn(
        dsn,user,instance,conv,"Run the read-only AGENT step in this conversation.",
    )
    p1=AuthorizeAgentStepCommand(
        instance_id=instance,expected_generation=1,idempotency_key=uuid4().hex,
        conversation_id=conv,evidence_turn_id=src.turn_id,
        evidence_quote="Run the read-only AGENT step",
        operation_id=uuid4(),run_id=run,step_id="inspect",
        expected_run_version=1,expected_step_version=1,expected_task_version=1,
        max_words=5,
    )
    p1=procedure_fixtures.approve(dsn,user,instance,p1)
    # P3-approved Foreground steps never authorize P4 P2.
    from persona_agent.procedure_agent_state import authorize_agent_step
    call(dsn,authorize_agent_step,user_actor(user),p1)
    ready(dsn,user,instance)
    assert call(dsn,dispatch_one_background_step,producer(user),instance,1) is None
    assert check(dsn,
        "SELECT count(*) FROM operations WHERE operation_id=%s",
        (p1.operation_id,),
    )==[(0,)]
    assert call(dsn,run_autonomous_scan)==()


def test_explicit_background_grant_cannot_be_promoted_to_foreground_p1(dsn,monkeypatch):
    _close_fixture_turns(dsn,monkeypatch)
    user,instance,conv,_,_,run=staged(dsn)
    granted=prepare_approval(dsn,user,instance,conv,run)
    with pytest.raises(PermissionDenied,match="Background-only"):
        call(dsn,schedule_agent_step,user_actor(user),granted)


def test_rejects_cross_epoch_and_unstaged_goal_admission(dsn,monkeypatch):
    _close_fixture_turns(dsn,monkeypatch)
    user,instance,conv,_,task,run=staged(dsn)
    grant=prepare_approval(dsn,user,instance,conv,run)
    call(dsn,authorize_background_agent_step,user_actor(user),grant)
    ready(dsn,user,instance)
    forged_id=uuid4()
    forged=EnqueueOperation(
        operation_id=forged_id,instance_id=instance,expected_generation=1,
        idempotency_key="procedure-agent:"+str(forged_id),
        operation_type=PROCEDURE_AGENT_OPERATION,
        origin=Origin.GOAL,execution_policy=Policy.BACKGROUND_RESUMABLE,
        priority_class=Priority.P2,effect_class=EffectClass.READ_ONLY,
        resources={RESOURCE_KEY:1},capabilities=(SLOW_TOOL,),
        concurrency_group="procedure.agent:"+str(forged_id),
        input_versions={"task":1,"procedure_run":1,"procedure_step":1},
        task_id=task,
    )
    # An untrusted/general platform source is barred before any DB mutation.
    with pytest.raises(PermissionDenied):
        call(dsn,enqueue_operation,
             TrustedPlatformActor(user_id=user,source_id="arbitrary.platform"),forged)
    with pytest.raises(PermissionDenied,match="approved authorization"):
        call(dsn,enqueue_operation,producer(user),forged)
    admitted=call(dsn,dispatch_one_background_step,producer(user),instance,1)
    assert admitted.operation_id==grant.operation_id
    call(dsn,record_primary_activity,user_actor(user),PrimaryActivityCommand(
        instance_id=instance,expected_generation=1,idempotency_key=uuid4().hex,
    ))
    with pytest.raises(StaleSelection):
        call(dsn,dispatch_one_background_step,producer(user),instance,1)
    # The old queued P2 operation must not carry permission to the next epoch.
    assert check(dsn,
        "SELECT background_epoch FROM operations WHERE operation_id=%s",
        (grant.operation_id,),
    )==[(1,)]


def test_foreground_return_during_readonly_tool_fences_p2_result(dsn,monkeypatch):
    _close_fixture_turns(dsn,monkeypatch)
    user,instance,conv,_,task,run=staged(dsn)
    approved=prepare_approval(dsn,user,instance,conv,run)
    call(dsn,authorize_background_agent_step,user_actor(user),approved)
    ready(dsn,user,instance)
    call(dsn,dispatch_one_background_step,producer(user),instance,1)
    def interrupt(instruction,max_words):
        call(dsn,record_primary_activity,user_actor(user),PrimaryActivityCommand(
            instance_id=instance,expected_generation=1,idempotency_key=uuid4().hex,
        ))
        return "the read-only operation finished"
    lease=call(dsn,run_one_agent_step,worker_id="p4-04-race",executor=interrupt)
    assert lease.operation_id==approved.operation_id
    assert check(dsn,
        "SELECT status FROM operations WHERE operation_id=%s",(approved.operation_id,),
    )==[("SUSPENDED",)]
    assert check(dsn,
        "SELECT status FROM procedure_run_steps WHERE run_id=%s AND step_id='inspect'",
        (run,),
    )==[("NOT_STARTED",)]
    assert check(dsn,
        "SELECT status FROM goal_tasks WHERE task_id=%s",(task,),
    )==[("PLANNED",)]
    assert call(dsn,run_autonomous_scan)==()


def test_ready_epoch_scanner_does_not_starve_later_personas(dsn):
    from test_phase4_preparation import seed,tick,advance_to_readiness

    # No new permissions are issued, and no tool executes. This isolates the
    # durable READY-poll cursor from the separate P0 admission system.
    isolated=[]
    for _ in range(4):
        user,instance,_=seed(dsn)
        call(dsn,enter_background,user_actor(user),EnterBackgroundCommand(
            instance_id=instance,expected_generation=1,
            expected_presence_revision=0,
            reason=BackgroundReason.EXPLICIT_DEPARTURE,
            idempotency_key=uuid4().hex,
        ))
        assert tick(dsn,user,instance).stage=="CRITICAL_PENDING"
        assert tick(dsn,user,instance).stage=="ALIGNMENT_PENDING"
        assert advance_to_readiness(dsn,user,instance).stage=="READY"
        isolated.append((user,instance))

    count=check(dsn,
        """SELECT count(*) FROM background_preparation_epochs e
           JOIN persona_selection s ON s.user_id=e.user_id
             AND s.instance_id=e.instance_id
             AND s.background_epoch=e.background_epoch
           WHERE s.mode='BACKGROUND' AND e.status='PENDING'
             AND e.preparation_stage='READY'""",())[0][0]
    for _ in range(count+4):
        assert call(dsn,run_autonomous_scan,limit=1)==()
    for user,instance in isolated:
        assert check(dsn,
            """SELECT autonomous_polled_at IS NOT NULL
               FROM background_preparation_epochs WHERE user_id=%s
                 AND instance_id=%s AND background_epoch=1""",
            (user,instance),
        )==[(True,)]


def test_background_admission_budget_two_and_recovers_after_completed_work(dsn,monkeypatch):
    _close_fixture_turns(dsn,monkeypatch)
    from test_phase3_tasks import make_task
    from test_phase3_runs import start_command
    from persona_agent.procedure_run_state import start_procedure_run

    user,instance,conv,goal,first_task,first_run=staged(dsn)
    template=check(dsn,
        "SELECT template_id FROM procedure_runs WHERE run_id=%s",
        (first_run,),
    )[0][0]
    runs=[first_run]
    for goal_version in (2,3):
        extra,_,_=make_task(
            dsn,user,instance,conv,goal,goal_version,
            executor="AGENT",capability=SLOW_TOOL,
        )
        command=start_command(dsn,user,instance,conv,template,task=extra)
        call(dsn,start_procedure_run,user_actor(user),command)
        runs.append(command.run_id)
    for run in runs:
        grant=prepare_approval(dsn,user,instance,conv,run)
        call(dsn,authorize_background_agent_step,user_actor(user),grant)
    ready(dsn,user,instance)
    assert check(dsn,
        """SELECT count(*) FROM background_alignment_task_checks
           WHERE user_id=%s AND background_epoch=1
             AND decision='ELIGIBLE'""",(user,),
    )==[(3,)]

    first=call(dsn,dispatch_one_background_step,producer(user),instance,1)
    assert first is not None
    second=call(dsn,dispatch_one_background_step,producer(user),instance,1)
    assert second is not None and first.operation_id!=second.operation_id
    assert call(dsn,dispatch_one_background_step,producer(user),instance,1) is None
    assert check(dsn,
        """SELECT count(*) FROM operations
           WHERE user_id=%s AND instance_id=%s AND priority_class='P2'
             AND status='QUEUED'""",(user,instance),
    )==[(2,)]

    lease=call(dsn,run_one_agent_step,worker_id="p4-04-budget")
    assert lease.operation_id in {first.operation_id,second.operation_id}
    assert check(dsn,
        "SELECT status FROM operations WHERE operation_id=%s",
        (lease.operation_id,),
    )==[("COMPLETED",)]
    third=None
    for _ in range(6):
        third=call(dsn,dispatch_one_background_step,producer(user),instance,1)
        if third is not None:
            break
    assert third is not None
    assert third.operation_id not in {first.operation_id,second.operation_id}
    # A queued Task deadline can expire before resource admission.
    # P0, not the Goal/Procedure domain, durably blocks that stale operation.
    from persona_agent.operation_control import reap_invalid_background_queue
    with psycopg.connect(dsn,autocommit=True) as conn:
        conn.execute(
            """UPDATE goal_tasks SET deadline=clock_timestamp()-interval '1 second'
               WHERE task_id=(SELECT task_id FROM operations WHERE operation_id=%s)""",
            (third.operation_id,),
        )
    assert call(dsn,reap_invalid_background_queue)>=1
    assert check(dsn,
        "SELECT status FROM operations WHERE operation_id=%s",
        (third.operation_id,),
    )==[("BLOCKED",)]


def test_durable_completed_p2_result_reconciles_after_user_returns(dsn,monkeypatch):
    _close_fixture_turns(dsn,monkeypatch)
    from persona_agent.background_autonomous_worker import (
        reconcile_pending_background_results,
    )
    user,instance,conv,_,task,run=staged(dsn)
    command=prepare_approval(dsn,user,instance,conv,run)
    call(dsn,authorize_background_agent_step,user_actor(user),command)
    ready(dsn,user,instance)
    call(dsn,dispatch_one_background_step,producer(user),instance,1)
    lease=call(dsn,run_one_agent_step,worker_id="p4-durable-before-reconcile")
    assert lease.operation_id==command.operation_id
    assert check(dsn,
        "SELECT status FROM operations WHERE operation_id=%s",
        (command.operation_id,),
    )==[("COMPLETED",)]
    assert check(dsn,
        "SELECT status FROM procedure_run_steps WHERE run_id=%s AND step_id='inspect'",
        (run,),
    )==[("NOT_STARTED",)]
    # Crash/restart boundary: P0 completion happened in a valid Background
    # epoch, but the Procedure owner had not reconciled it yet.
    call(dsn,record_primary_activity,user_actor(user),PrimaryActivityCommand(
        instance_id=instance,expected_generation=1,idempotency_key=uuid4().hex,
    ))
    assert call(dsn,reconcile_pending_background_results)>=1
    assert check(dsn,
        "SELECT status FROM procedure_run_steps WHERE run_id=%s AND step_id='inspect'",
        (run,),
    )==[("VERIFIED",)]
    assert check(dsn,
        "SELECT status FROM goal_tasks WHERE task_id=%s",(task,),
    )==[("PLANNED",)]
    assert call(dsn,reconcile_pending_background_results)==0


def test_generic_reaper_suspended_never_claimed_p2_can_be_safely_retired(dsn,monkeypatch):
    _close_fixture_turns(dsn,monkeypatch)
    from persona_agent.operation_control import (
        reap_stale_operations,reap_invalid_background_queue,
    )
    user,instance,conv,_,_,run=staged(dsn)
    old=prepare_approval(dsn,user,instance,conv,run)
    call(dsn,authorize_background_agent_step,user_actor(user),old)
    ready(dsn,user,instance)
    call(dsn,dispatch_one_background_step,producer(user),instance,1)
    assert check(dsn,
        "SELECT status,attempt_count FROM operations WHERE operation_id=%s",
        (old.operation_id,),
    )==[("QUEUED",0)]
    call(dsn,record_primary_activity,user_actor(user),PrimaryActivityCommand(
        instance_id=instance,expected_generation=1,idempotency_key=uuid4().hex,
    ))
    # Simulate another P0 recovery worker winning the race before the P4
    # worker reaches the stale QUEUED attempt.
    assert call(dsn,reap_stale_operations)>=1
    assert check(dsn,
        "SELECT status,attempt_count FROM operations WHERE operation_id=%s",
        (old.operation_id,),
    )==[("SUSPENDED",0)]
    assert call(dsn,reap_invalid_background_queue)>=1
    assert check(dsn,
        "SELECT status FROM operations WHERE operation_id=%s",
        (old.operation_id,),
    )==[("BLOCKED",)]
    fresh=prepare_approval(dsn,user,instance,conv,run,epoch=3)
    call(dsn,authorize_background_agent_step,user_actor(user),fresh)
    assert check(dsn,
        """SELECT operation_id,state,approved_background_epoch
           FROM procedure_agent_operation_authorizations
           WHERE operation_id IN (%s,%s) ORDER BY approved_background_epoch""",
        (old.operation_id,fresh.operation_id),
    )==[(old.operation_id,"INVALIDATED",1),
        (fresh.operation_id,"AUTHORIZED",3)]

def reviewed_child_work(dsn,monkeypatch):
    """Create real Goal review, Task, run, and separate P2 grant."""
    import test_phase3_goals as goals
    from test_phase3_runs import published,start_command
    from test_phase3_agent_operations import configured_pool,agent_method
    from persona_agent.goal_contracts import CreateGoalCommand
    from persona_agent.goal_state import create_goal
    from persona_agent.goal_decomposition import propose_derived_subgoal
    from persona_agent.goal_semantic_review import review_pending_subgoal
    from persona_agent.task_contracts import CreateTaskCommand
    from persona_agent.task_state import create_task
    from test_phase3_tasks import approve as approve_task
    from persona_agent.procedure_run_state import start_procedure_run
    _close_fixture_turns(dsn,monkeypatch)
    user,_,instance,conv,template=published(dsn,defined=agent_method())
    configured_pool(dsn)
    statement="I want to read 3 books per month."
    source=goals.turn(dsn,user,instance,conv,statement)
    root=CreateGoalCommand(instance_id=instance,expected_generation=1,
        idempotency_key=uuid4().hex,conversation_id=conv,evidence_turn_id=source.turn_id,
        evidence_quote=statement,goal_id=uuid4(),title="Read regularly",
        desired_outcome="Read 3 books per month",
        success_criterion="Read at least 3 books per month",horizon="MEDIUM")
    approved=goals.authorize(dsn,user,instance,root)
    call(dsn,create_goal,user_actor(user),approved)
    proposal=goals.generalized_command(dsn,instance,root.goal_id,
        outcome="Read 15 pages per day",criterion="Read 15 pages per day")
    pending=call(dsn,propose_derived_subgoal,goals.goal_evaluator(user),proposal)
    assert pending.status=="PENDING_REVIEW"
    review=call(dsn,review_pending_subgoal,goals.semantic_reviewer(user),
        goals.semantic_command(instance,proposal.proposal_id),
        goals.FakeSemanticGateway(goals.semantic_finding()))
    assert review.decision=="ACCEPTED"
    child=proposal.proposed_goal_id
    message="Please create a task to analyze a local reading instruction."
    task_source=goals.turn(dsn,user,instance,conv,message)
    task=CreateTaskCommand(instance_id=instance,expected_generation=1,
        idempotency_key=uuid4().hex,conversation_id=conv,evidence_turn_id=task_source.turn_id,
        evidence_quote=message,task_id=uuid4(),goal_id=child,expected_goal_version=1,
        title="Inspect reading instruction",action_description="Analyze the local reading instruction and count words",
        executor="AGENT",capability=SLOW_TOOL,completion_criterion="Return bounded text statistics",
        evidence_requirement="Claim-fenced registered result")
    call(dsn,create_task,user_actor(user),approve_task(dsn,user,instance,task))
    run=start_command(dsn,user,instance,conv,template,task=task.task_id)
    call(dsn,start_procedure_run,user_actor(user),run)
    return user,instance,conv,root.goal_id,approved.approval_turn_id,child,task.task_id,run.run_id


@pytest.mark.parametrize("withdraw_after",["no_grant","success","scan","seal","claim"])
def test_reviewed_subgoal_alignment_requires_live_root_and_separate_grant(dsn,monkeypatch,withdraw_after):
    from workflow_evidence_helpers import link_memory,invalidate
    from persona_agent.runtime import VersionConflict
    from persona_agent.operation_scheduler import claim_operation
    from persona_agent.procedure_agent_state import _read_authorized_execution
    from psycopg.rows import dict_row
    from test_phase4_preparation import tick
    user,instance,conv,parent,approval,child,task,run=reviewed_child_work(dsn,monkeypatch)
    saved=link_memory(dsn,user,instance,conv,approval)
    approved=prepare_approval(dsn,user,instance,conv,run)
    if withdraw_after!="no_grant":
        call(dsn,authorize_background_agent_step,user_actor(user),approved)
    # The semantic review and Task/run approval do not constitute P2 grant.
    call(dsn,enter_background,user_actor(user),EnterBackgroundCommand(
        instance_id=instance,expected_generation=1,expected_presence_revision=0,
        reason=BackgroundReason.EXPLICIT_DEPARTURE,idempotency_key=uuid4().hex))
    drive_to_critical(dsn,user,instance,limit=96)
    assert drive_critical(dsn,user,instance,limit=48).stage=="ALIGNMENT_PENDING"
    first=tick(dsn,user,instance)
    assert first.stage=="ALIGNMENT_PENDING"
    assert check(dsn,
        """SELECT decision,reason,goal_versions FROM background_alignment_task_checks
           WHERE user_id=%s AND instance_id=%s AND task_id=%s""",(user,instance,task)
    )==[("ELIGIBLE","VALIDATED",{str(parent):2,str(child):2})]
    if withdraw_after=="scan":
        invalidate(dsn,user,instance,saved,"EXPIRE")
        assert advance_to_readiness(dsn,user,instance).stage=="BLOCKED"
        assert check(dsn,"SELECT count(*) FROM background_ready_epochs WHERE user_id=%s",(user,))==[(0,)]
        return
    assert advance_to_readiness(dsn,user,instance).stage=="READY"
    if withdraw_after=="no_grant":
        assert call(dsn,dispatch_one_background_step,producer(user),instance,1) is None
        return
    if withdraw_after=="seal":
        invalidate(dsn,user,instance,saved,"EXPIRE")
        with pytest.raises(VersionConflict,match="Goal contribution"):
            call(dsn,dispatch_one_background_step,producer(user),instance,1)
        assert check(dsn,"SELECT count(*) FROM operations WHERE operation_id=%s",
                     (approved.operation_id,))==[(0,)]
        return
    operation=call(dsn,dispatch_one_background_step,producer(user),instance,1)
    assert operation.operation_id==approved.operation_id
    if withdraw_after=="success":
        lease=call(dsn,run_one_agent_step,worker_id="delegated-alignment-success")
        assert lease.operation_id==approved.operation_id
        result=call(dsn,reconcile_agent_step,
            TrustedPlatformActor(user_id=user,source_id="p4-test-result"),approved.operation_id)
        assert result.resolution=="VERIFIED"
        assert check(dsn,"SELECT status FROM operations WHERE operation_id=%s",
                     (approved.operation_id,))==[("COMPLETED",)]
        assert check(dsn,"SELECT status FROM goal_tasks WHERE task_id=%s",(task,))==[("PLANNED",)]
        assert check(dsn,"SELECT status FROM goal_records WHERE goal_id IN (%s,%s) ORDER BY goal_id",
                     (parent,child))==[("ACTIVE",),("ACTIVE",)]
        return
    lease=call(dsn,claim_operation,worker_id="delegated-alignment",capabilities=(SLOW_TOOL,),
               operation_types=(PROCEDURE_AGENT_OPERATION,),lease_seconds=120)
    assert lease.operation_id==approved.operation_id
    invalidate(dsn,user,instance,saved,"EXPIRE")
    with psycopg.connect(dsn,autocommit=True) as conn:
        with conn.transaction(),conn.cursor(row_factory=dict_row) as cur:
            with pytest.raises(VersionConflict,match="Goal contribution"):
                _read_authorized_execution(cur,lease)
    assert check(dsn,"SELECT count(*) FROM procedure_agent_operation_results WHERE operation_id=%s",
                 (approved.operation_id,))==[(0,)]
    # Settle the deliberately interrupted claim through P0; no tool executed.
    current=check(dsn,"SELECT version FROM operations WHERE operation_id=%s",(approved.operation_id,))[0][0]
    call(dsn,cancel_operation,user_actor(user),CancelOperationCommand(
        operation_id=approved.operation_id,expected_version=current,idempotency_key=uuid4().hex))
    from persona_agent.operation_control import acknowledge_cancel
    call(dsn,acknowledge_cancel,lease)



@pytest.mark.parametrize("withdraw_at",["queued","claimed"])
def test_background_goal_prerequisite_expiry_blocks_operation_authority(dsn,monkeypatch,withdraw_at):
    # Prove the P2 worker still requires live dependency evidence even with
    # an already sealed READY/ALIGN epoch and an exact user-approved grant.
    from psycopg.rows import dict_row
    from persona_agent.goal_dependency_readiness import GoalDependencyBlocked
    from persona_agent.operation_scheduler import claim_operation
    from persona_agent.operation_control import acknowledge_cancel
    from persona_agent.procedure_agent_state import _read_authorized_execution
    from workflow_evidence_helpers import link_memory,invalidate
    import test_goal_dependency_readiness as dependencies
    import test_goal_relationships as relationships
    import test_phase3_goals as goals
    _close_fixture_turns(dsn,monkeypatch)
    # These fixture modules hold their own imported aliases of turn().
    monkeypatch.setattr(dependencies,"turn",goals.turn)
    monkeypatch.setattr(relationships,"turn",goals.turn)
    user,instance,conv,goal,task,run=staged(dsn)
    prerequisite=dependencies.create_root(dsn,user,instance,conv,"prepare analysis input")
    relationships.change(dsn,user,instance,goal,prerequisite)
    report,_,_=dependencies.achieved(dsn,user,instance,conv,prerequisite)
    saved=link_memory(dsn,user,instance,conv,report.evidence_turn_id)
    approved=prepare_approval(dsn,user,instance,conv,run)
    call(dsn,authorize_background_agent_step,user_actor(user),approved)
    ready(dsn,user,instance)
    assert call(dsn,dispatch_one_background_step,producer(user),instance,1).operation_id==approved.operation_id

    def claim():
        return call(dsn,claim_operation,worker_id="p2-dependency-evidence",
                    capabilities=(SLOW_TOOL,),operation_types=(PROCEDURE_AGENT_OPERATION,),
                    scan_limit=1)

    lease=claim() if withdraw_at=="claimed" else None
    if withdraw_at=="claimed":
        assert lease.operation_id==approved.operation_id and lease.background_epoch==1
    invalidate(dsn,user,instance,saved,"EXPIRE")
    if withdraw_at=="queued":
        assert claim() is None
        assert check(dsn,"SELECT status,attempt_count FROM operations WHERE operation_id=%s",
                     (approved.operation_id,))==[("QUEUED",0)]
    else:
        with psycopg.connect(dsn,autocommit=True) as conn:
            with pytest.raises(GoalDependencyBlocked,match="PREREQUISITE_REQUIRES_REASSESSMENT"):
                with conn.transaction():
                    with conn.cursor(row_factory=dict_row) as cur:
                        _read_authorized_execution(cur,lease)
    assert check(dsn,
        "SELECT count(*) FROM procedure_agent_operation_results WHERE operation_id=%s",
        (approved.operation_id,))==[(0,)]
    version=check(dsn,"SELECT version FROM operations WHERE operation_id=%s",
                  (approved.operation_id,))[0][0]
    cancelled=call(dsn,cancel_operation,user_actor(user),CancelOperationCommand(
        operation_id=approved.operation_id,expected_version=version,
        idempotency_key=uuid4().hex,
    ))
    if lease is not None:
        assert cancelled==Status.CANCEL_REQUESTED
        call(dsn,acknowledge_cancel,lease)
    else:
        assert cancelled==Status.CANCELLED
