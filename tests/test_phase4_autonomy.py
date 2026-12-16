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
from test_phase3_agent_operations import staged,isolated_contested_pool
import test_phase3_procedures as procedure_fixtures


@pytest.fixture(scope="module")
def dsn(isolated_module_dsn):
    # These real workers claim globally from shared resource pools. In parallel
    # CI, keep module-local history but exclude unrelated suite reservations
    # and queued work; serial/local fixture semantics remain unchanged.
    return isolated_module_dsn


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
    from persona_agent.diagnostics import DiagnosticBuffer,Severity
    from persona_agent.diagnostic_collection import collect_diagnostics
    from persona_agent.inspection_views import trace_operation
    from test_p35_f2a_developer_cli import credential
    from test_p35_f1_inspection import operator,snapshot
    buffer=DiagnosticBuffer(minimum_level=Severity.DEBUG)
    lease=call(dsn,run_one_agent_step,worker_id="p4-04-test",diagnostics=buffer)
    assert lease.operation_id==approved.operation_id and lease.background_epoch==1
    done=call(dsn,reconcile_agent_step,
              TrustedPlatformActor(user_id=user,source_id="p4-test-result"),
              approved.operation_id)
    assert done.resolution=="VERIFIED"
    call(dsn,collect_diagnostics,operator(user),instance,buffer,limit=200)
    token=credential(dsn,user,instance)
    before=snapshot(dsn,user)
    trace=call(dsn,trace_operation,token.token,instance,approved.operation_id)
    codes={r["code"] for r in trace["diagnostics"]["records"]}
    assert {"OPERATION_CLAIMED","EXECUTION_GATE_DECISION","TOOL_INVOCATION_FINISHED","TOOL_RESULT_STAGED","OPERATION_FINISHED"}<=codes
    assert trace["procedure_authorization"]["authorization_event_id"]
    assert trace["procedure_authorization"]["result_event_id"]
    assert snapshot(dsn,user)==before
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
            with pytest.raises(GoalDependencyBlocked,match="PREREQUISITE_REASSESSMENT"):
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


# P3-F2.3b.3 — actual owner commands and the durable ALIGN ledger.
def _dependency_alignment_job(dsn,monkeypatch,*,state="SATISFIED",grant=True):
    import test_goal_dependency_readiness as dependencies
    import test_goal_relationships as relationships
    import test_phase3_goals as goals
    from workflow_evidence_helpers import link_memory,invalidate
    _close_fixture_turns(dsn,monkeypatch)
    monkeypatch.setattr(dependencies,"turn",goals.turn)
    monkeypatch.setattr(relationships,"turn",goals.turn)
    user,instance,conv,goal,task,run=staged(dsn)
    first=dependencies.create_root(dsn,user,instance,conv,"prepare analysis input")
    leaf=dependencies.create_root(dsn,user,instance,conv,"prepare source input")
    relationships.change(dsn,user,instance,goal,first)
    relationships.change(dsn,user,instance,first,leaf)
    saved=closure=assessment=None
    if state!="WAITING":
        report,assessment,closure=dependencies.achieved(dsn,user,instance,conv,leaf)
        saved=link_memory(dsn,user,instance,conv,report.evidence_turn_id)
        dependencies.achieved(dsn,user,instance,conv,first)
        if state=="REASSESSMENT_REQUIRED":
            invalidate(dsn,user,instance,saved,"EXPIRE")
    approved=None
    if grant:
        approved=prepare_approval(dsn,user,instance,conv,run)
        call(dsn,authorize_background_agent_step,user_actor(user),approved)
    return user,instance,conv,goal,task,run,first,leaf,saved,closure,assessment,approved


def _begin_dependency_alignment(dsn,user,instance):
    call(dsn,enter_background,user_actor(user),EnterBackgroundCommand(
        instance_id=instance,expected_generation=1,expected_presence_revision=0,
        reason=BackgroundReason.EXPLICIT_DEPARTURE,idempotency_key=uuid4().hex,
    ))
    drive_to_critical(dsn,user,instance,limit=96)
    assert drive_critical(dsn,user,instance,limit=48).stage=="ALIGNMENT_PENDING"


@pytest.mark.parametrize("state,decision,reason",[
    ("WAITING","BLOCKED","GOAL_PREREQUISITE_UNFINISHED"),
    ("REASSESSMENT_REQUIRED","REVIEW","GOAL_DEPENDENCY_REASSESSMENT"),
    ("SATISFIED","ELIGIBLE","VALIDATED"),
])
def test_align01_transitive_goal_dependencies_keep_independent_work_eligible(
    dsn,monkeypatch,state,decision,reason,
):
    from test_goal_dependency_readiness import create_root,version
    from test_phase3_tasks import make_task
    from test_phase3_runs import start_command
    from persona_agent.procedure_run_state import start_procedure_run
    user,instance,conv,goal,task,run,first,leaf,saved,closure,assessment,_=(
        _dependency_alignment_job(dsn,monkeypatch,state=state,grant=False))
    unrelated=create_root(dsn,user,instance,conv,"independent local analysis")
    other_task,_,_=make_task(dsn,user,instance,conv,unrelated,
        version(dsn,user,instance,unrelated),executor="AGENT",capability=SLOW_TOOL)
    template=check(dsn,"SELECT template_id FROM procedure_runs WHERE run_id=%s",(run,))[0][0]
    start=start_command(dsn,user,instance,conv,template,task=other_task)
    call(dsn,start_procedure_run,user_actor(user),start)
    other=prepare_approval(dsn,user,instance,conv,start.run_id)
    call(dsn,authorize_background_agent_step,user_actor(user),other)
    unrelated_version=version(dsn,user,instance,unrelated)
    ready(dsn,user,instance)
    rows=check(dsn,
        """SELECT task_id,decision,reason,goal_versions,goal_dependency_pins
           FROM background_alignment_task_checks
           WHERE user_id=%s AND instance_id=%s AND background_epoch=1""",
        (user,instance))
    findings={row[0]:row[1:] for row in rows}
    assert findings[task][:2]==(decision,reason)
    ancestry,pins=findings[task][2:]
    assert set(ancestry)=={str(goal)}  # ACHIEVED roots are not ACTIVE ancestry.
    assert set(pins)=={str(goal)}
    snapshot=pins[str(goal)]
    assert snapshot["state"]==state
    assert len(snapshot["relationships"])==2
    assert set(snapshot["prerequisites"])=={str(first),str(leaf)}
    if state=="SATISFIED":
        assert snapshot["prerequisites"][str(leaf)]["closure_id"]==str(closure.entity_id)
        assert snapshot["prerequisites"][str(leaf)]["assessment_id"]==str(assessment.entity_id)
    assert findings[other_task]==("ELIGIBLE","VALIDATED",{str(unrelated):unrelated_version}, {})
    # A local dependency finding is not an epoch-wide failure or a grant.
    admitted=call(dsn,dispatch_one_background_step,producer(user),instance,1)
    assert admitted.operation_id==other.operation_id
    lease=call(dsn,run_one_agent_step,worker_id="independent-aligned")
    assert lease.operation_id==other.operation_id
    result=call(dsn,reconcile_agent_step,
        TrustedPlatformActor(user_id=user,source_id="p4-test-result"),other.operation_id)
    assert result.resolution=="VERIFIED"
    assert check(dsn,"SELECT count(*) FROM operations WHERE task_id=%s",(task,))==[(0,)]


def _bump_prerequisite_version(dsn,leaf):
    # Simulate a committed owner revision, as the existing ALIGN stale
    # owner-version integration test does; the achievement remains valid.
    with psycopg.connect(dsn,autocommit=True) as conn:
        conn.execute("UPDATE goal_records SET version=version+1 WHERE goal_id=%s",(leaf,))


@pytest.mark.parametrize("change_kind",["evidence","version"])
def test_align01_prerequisite_changed_between_batch_and_certificate(dsn,monkeypatch,change_kind):
    from test_phase4_preparation import tick
    from workflow_evidence_helpers import invalidate
    user,instance,_,goal,task,_,_,leaf,saved,_,_,_=(
        _dependency_alignment_job(dsn,monkeypatch,grant=False))
    _begin_dependency_alignment(dsn,user,instance)
    assert tick(dsn,user,instance).state=="SCANNING_ALIGNMENT"
    assert check(dsn,
        """SELECT decision FROM background_alignment_task_checks
           WHERE user_id=%s AND instance_id=%s AND task_id=%s""",
        (user,instance,task))==[("ELIGIBLE",)]
    if change_kind=="evidence":
        invalidate(dsn,user,instance,saved,"EXPIRE")
    else:
        _bump_prerequisite_version(dsn,leaf)
    result=tick(dsn,user,instance)
    assert (result.stage,result.state)==("BLOCKED","REQUIRES_OPERATOR")
    assert check(dsn,"SELECT count(*) FROM background_ready_epochs WHERE user_id=%s",(user,))==[(0,)]
    assert check(dsn,"SELECT count(*) FROM background_alignment_certificates WHERE user_id=%s",(user,))==[(0,)]


def _legacy_alignment_check(dsn,user,instance,task):
    # Emulate a pre-0087 row: no proof of dependency evaluation.
    with psycopg.connect(dsn,autocommit=True) as conn:
        conn.execute(
            """UPDATE background_alignment_task_checks SET goal_dependency_pins=NULL
               WHERE user_id=%s AND instance_id=%s AND background_epoch=1 AND task_id=%s""",
            (user,instance,task))


def _assert_no_dependency_admission(dsn,user,instance,operation):
    assert check(dsn,"SELECT count(*) FROM operations WHERE operation_id=%s",(operation,))==[(0,)]
    assert check(dsn,
        """SELECT count(*) FROM command_receipts
           WHERE user_id=%s AND instance_id=%s AND command_type='operation.enqueue.v1'
             AND idempotency_key=%s""",
        (user,instance,f"procedure-agent:{operation}"))==[(0,)]
    assert check(dsn,
        "SELECT state FROM procedure_agent_operation_authorizations WHERE operation_id=%s",
        (operation,))==[("AUTHORIZED",)]


@pytest.mark.parametrize("change_kind",["evidence","version","legacy"])
def test_p2_enqueue_rejects_stale_goal_dependency_certificate(dsn,monkeypatch,change_kind):
    from persona_agent.runtime import VersionConflict
    from workflow_evidence_helpers import invalidate
    user,instance,_,goal,task,_,_,leaf,saved,_,_,approved=(
        _dependency_alignment_job(dsn,monkeypatch))
    ready(dsn,user,instance)
    if change_kind=="evidence":
        invalidate(dsn,user,instance,saved,"EXPIRE")
        reason="PREREQUISITE_REASSESSMENT"
    elif change_kind=="version":
        _bump_prerequisite_version(dsn,leaf)
        reason="Background Goal dependency alignment pins changed"
    else:
        _legacy_alignment_check(dsn,user,instance,task)
        reason="Background Goal dependency alignment pins changed"
    with pytest.raises(VersionConflict,match=reason):
        call(dsn,dispatch_one_background_step,producer(user),instance,1)
    _assert_no_dependency_admission(dsn,user,instance,approved.operation_id)


def test_p2_dependency_evidence_withdrawn_inside_admission_transaction(dsn,monkeypatch):
    from persona_agent.goal_dependency_readiness import GoalDependencyBlocked
    import persona_agent.operation_scheduler as scheduler
    from workflow_evidence_helpers import invalidate
    user,instance,_,goal,task,_,_,leaf,saved,_,_,approved=(
        _dependency_alignment_job(dsn,monkeypatch))
    ready(dsn,user,instance)
    original=scheduler.require_procedure_agent_gate
    observed=[]
    def after_initial_gate(cur,operation,**kwargs):
        stage=original(cur,operation,**kwargs)
        if operation["operation_id"]==approved.operation_id:
            # Commit the Memory change on an independent PostgreSQL
            # connection after the early checks, before the late fence.
            # No Goal/Task/Run version is altered.
            invalidate(dsn,user,instance,saved,"EXPIRE")
            observed.append(operation["operation_id"])
        return stage
    monkeypatch.setattr(scheduler,"require_procedure_agent_gate",after_initial_gate)
    with pytest.raises(GoalDependencyBlocked,match="PREREQUISITE_REASSESSMENT"):
        call(dsn,dispatch_one_background_step,producer(user),instance,1)
    assert observed==[approved.operation_id]
    _assert_no_dependency_admission(dsn,user,instance,approved.operation_id)


@pytest.mark.parametrize("change_at",["queued","claimed"])
def test_p2_satisfied_but_changed_dependency_pin_revokes_worker_admission(dsn,monkeypatch,change_at):
    from psycopg.rows import dict_row
    from persona_agent.operation_scheduler import claim_operation
    from persona_agent.operation_control import acknowledge_cancel
    from persona_agent.procedure_agent_state import _read_authorized_execution
    from persona_agent.runtime import VersionConflict
    user,instance,_,goal,task,_,_,leaf,_,_,_,approved=(
        _dependency_alignment_job(dsn,monkeypatch))
    ready(dsn,user,instance)
    assert call(dsn,dispatch_one_background_step,producer(user),instance,1).operation_id==approved.operation_id
    def claim():
        return call(dsn,claim_operation,worker_id="p2-dependency-pin",
                    capabilities=(SLOW_TOOL,),operation_types=(PROCEDURE_AGENT_OPERATION,),
                    scan_limit=1)
    lease=claim() if change_at=="claimed" else None
    if change_at=="claimed":
        assert lease.operation_id==approved.operation_id
    _bump_prerequisite_version(dsn,leaf)
    if change_at=="queued":
        assert claim() is None
        assert check(dsn,"SELECT status,attempt_count FROM operations WHERE operation_id=%s",
                     (approved.operation_id,))==[("QUEUED",0)]
    else:
        with psycopg.connect(dsn,autocommit=True) as conn:
            with pytest.raises(VersionConflict,match="Background Goal dependency alignment pins changed"):
                with conn.transaction():
                    with conn.cursor(row_factory=dict_row) as cur:
                        _read_authorized_execution(cur,lease)
    assert check(dsn,"SELECT count(*) FROM procedure_agent_operation_results WHERE operation_id=%s",
                 (approved.operation_id,))==[(0,)]
    version=check(dsn,"SELECT version FROM operations WHERE operation_id=%s",
                  (approved.operation_id,))[0][0]
    cancelled=call(dsn,cancel_operation,user_actor(user),CancelOperationCommand(
        operation_id=approved.operation_id,expected_version=version,idempotency_key=uuid4().hex))
    if lease is not None:
        assert cancelled==Status.CANCEL_REQUESTED
        call(dsn,acknowledge_cancel,lease)
    else:
        assert cancelled==Status.CANCELLED


@pytest.mark.parametrize("legacy", [False,True])
def test_p2_current_dependency_pins_and_legacy_edge_free_success(dsn,monkeypatch,legacy):
    if legacy:
        _close_fixture_turns(dsn,monkeypatch)
        user,instance,conv,goal,task,run=staged(dsn)
        approved=prepare_approval(dsn,user,instance,conv,run)
        call(dsn,authorize_background_agent_step,user_actor(user),approved)
    else:
        user,instance,_,goal,task,run,_,_,_,_,_,approved=(
            _dependency_alignment_job(dsn,monkeypatch))
    ready(dsn,user,instance)
    if legacy:
        _legacy_alignment_check(dsn,user,instance,task)
    admitted=call(dsn,dispatch_one_background_step,producer(user),instance,1)
    assert admitted.operation_id==approved.operation_id
    lease=call(dsn,run_one_agent_step,worker_id="current-dependency-certificate")
    assert lease.operation_id==approved.operation_id
    assert check(dsn,"SELECT status FROM operations WHERE operation_id=%s",
                 (approved.operation_id,))==[("COMPLETED",)]
    result=call(dsn,reconcile_agent_step,
        TrustedPlatformActor(user_id=user,source_id="p4-test-result"),approved.operation_id)
    assert result.resolution=="VERIFIED"


# P3-F3.2a: nonexclusive Goal preference in the existing P2 producer.
@pytest.mark.parametrize("mode",["preferred","withdrawn","unapproved_peer","conflict_review"])
def test_background_goal_resource_preference_only_ranks_approved_competing_steps(dsn,monkeypatch,mode):
    from test_goal_arbitration import arbitration_command,record
    import test_goal_dependency_readiness as dependencies
    import test_phase3_goals as goals
    from test_phase3_tasks import make_task
    from test_phase3_runs import start_command
    from persona_agent.procedure_run_state import start_procedure_run
    from workflow_evidence_helpers import link_memory,invalidate
    _close_fixture_turns(dsn,monkeypatch)
    monkeypatch.setattr(dependencies,"turn",goals.turn)
    user,instance,conv,goal,task,run=staged(dsn)
    other_goal=dependencies.create_root(dsn,user,instance,conv,"another local analysis")
    other_task,_,_=make_task(dsn,user,instance,conv,other_goal,1,
                            executor="AGENT",capability=SLOW_TOOL)
    template=check(dsn,"SELECT template_id FROM procedure_runs WHERE run_id=%s",(run,))[0][0]
    other_run=start_command(dsn,user,instance,conv,template,task=other_task)
    call(dsn,start_procedure_run,user_actor(user),other_run)
    # Choose the task that would otherwise sort SECOND on the deterministic
    # fallback. This proves an actual ordering change rather than chance.
    ordered=sorted([(task,goal,run),(other_task,other_goal,other_run.run_id)])
    low,high=ordered
    cmd=arbitration_command(dsn,user,instance,conv,high[1],low[1],
                            decision="PREFER",preferred=high[1])
    record(dsn,user,instance,cmd)
    if mode=="conflict_review":
        record(dsn,user,instance,arbitration_command(dsn,user,instance,conv,
            high[1],low[1],kind="OUTCOME",decision="REVIEW_REQUIRED"))
    saved=link_memory(dsn,user,instance,conv,cmd.evidence_turn_id) if mode=="withdrawn" else None
    grants={}
    for task_id,goal_id,run_id in ordered:
        if mode=="unapproved_peer" and goal_id==high[1]:
            continue
        approved=prepare_approval(dsn,user,instance,conv,run_id)
        call(dsn,authorize_background_agent_step,user_actor(user),approved)
        grants[goal_id]=approved.operation_id
    ready(dsn,user,instance)
    if saved is not None:
        # Source-only expiry after sealing READY, without changing Goal or
        # Task versions; advisory priority must not reuse the stale preference.
        invalidate(dsn,user,instance,saved,"EXPIRE")
    first=call(dsn,dispatch_one_background_step,producer(user),instance,1)
    expected=high[1] if mode=="preferred" else low[1]
    assert first is not None and first.operation_id==grants[expected]
    if mode=="unapproved_peer":
        assert call(dsn,dispatch_one_background_step,producer(user),instance,1) is None
        assert check(dsn,"SELECT count(*) FROM operations WHERE task_id=%s",(high[0],))==[(0,)]
        admissions=[first.operation_id]
    else:
        second=None
        for _ in range(4):
            second=call(dsn,dispatch_one_background_step,producer(user),instance,1)
            if second is not None:
                break
        # A nonexclusive preference never prevents the other authorized
        # step from using a free admission slot. Both existing P0 fences run.
        assert second is not None and second.operation_id==grants[low[1] if expected==high[1] else high[1]]
        admissions=[first.operation_id,second.operation_id]
    for _ in admissions:
        lease=call(dsn,run_one_agent_step,worker_id="goal-arbitration-regression")
        assert lease is not None and lease.operation_id in admissions
        result=call(dsn,reconcile_agent_step,
            TrustedPlatformActor(user_id=user,source_id="p4-test-result"),lease.operation_id)
        assert result.resolution=="VERIFIED"
    assert check(dsn,
        """SELECT count(*) FROM goal_tasks WHERE user_id=%s AND instance_id=%s
           AND status='PLANNED' AND NOT suspended AND NOT exclusive_only""",(user,instance))==[(2,)]


@pytest.mark.parametrize("withdraw_after_enqueue",[False,True])
def test_p0_revalidates_current_goal_priority_for_already_queued_background_operations(
    dsn,monkeypatch,withdraw_after_enqueue,isolated_contested_pool,
):
    from test_goal_arbitration import arbitration_command,record
    import test_goal_dependency_readiness as dependencies
    import test_phase3_goals as goals
    from test_phase3_tasks import make_task
    from test_phase3_runs import start_command
    from persona_agent.procedure_run_state import start_procedure_run
    from persona_agent.operation_scheduler import configure_resource_pool,claim_operation
    from workflow_evidence_helpers import link_memory,invalidate
    _close_fixture_turns(dsn,monkeypatch)
    monkeypatch.setattr(dependencies,"turn",goals.turn)
    user,instance,conv,a,task_a,run_a=staged(dsn)
    b=dependencies.create_root(dsn,user,instance,conv,"preferred independent local analysis")
    task_b,_,_=make_task(dsn,user,instance,conv,b,1,executor="AGENT",capability=SLOW_TOOL)
    template=check(dsn,"SELECT template_id FROM procedure_runs WHERE run_id=%s",(run_a,))[0][0]
    run_b=start_command(dsn,user,instance,conv,template,task=task_b)
    call(dsn,start_procedure_run,user_actor(user),run_b)
    rule=arbitration_command(dsn,user,instance,conv,a,b,decision="PREFER",preferred=b)
    recorded=record(dsn,user,instance,rule)
    saved=link_memory(dsn,user,instance,conv,rule.evidence_turn_id) if withdraw_after_enqueue else None
    grants=[]
    for run in (run_a,run_b.run_id):
        approval=prepare_approval(dsn,user,instance,conv,run)
        call(dsn,authorize_background_agent_step,user_actor(user),approval)
        grants.append(approval)
    ready(dsn,user,instance)
    # Exercise P0 directly through the existing authorized producer
    # identity, deliberately enqueuing A before B. No fabricated grants,
    # timestamps, ALIGN records or scheduler rows.
    for approval,task in zip(grants,(task_a,task_b)):
        command=EnqueueOperation(
            operation_id=approval.operation_id,instance_id=instance,
            expected_generation=1,idempotency_key=f"procedure-agent:{approval.operation_id}",
            operation_type=PROCEDURE_AGENT_OPERATION,origin=Origin.GOAL,
            execution_policy=Policy.BACKGROUND_RESUMABLE,priority_class=Priority.P2,
            effect_class=EffectClass.READ_ONLY,resources={RESOURCE_KEY:1},
            capabilities=(SLOW_TOOL,),concurrency_group=f"procedure.agent:{approval.operation_id}",
            input_versions={"task":1,"procedure_run":1,"procedure_step":1},task_id=task)
        call(dsn,enqueue_operation,producer(user),command)
    if saved is not None:
        invalidate(dsn,user,instance,saved,"EXPIRE")
    call(dsn,configure_resource_pool,RESOURCE_KEY,capacity_units=1,p0_reserved_units=0)
    try:
        expected=grants[0 if withdraw_after_enqueue else 1].operation_id
        later=grants[1 if withdraw_after_enqueue else 0].operation_id
        lease=call(dsn,run_one_agent_step,worker_id="p2-contested-priority")
        assert lease.operation_id==expected
        assert check(dsn,"SELECT status,attempt_count FROM operations WHERE operation_id=%s",
                     (later,))==[("QUEUED",0)]
        result=call(dsn,reconcile_agent_step,
            TrustedPlatformActor(user_id=user,source_id="p4-test-result"),expected)
        assert result.resolution=="VERIFIED"
        event=check(dsn,
            """SELECT payload FROM events WHERE event_type='operation.claimed.v1'
               AND payload->>'operation_id'=%s""",(str(expected),))[0][0]
        if withdraw_after_enqueue:
            assert "priority_arbitration" not in event
        else:
            assert event["priority_arbitration"]["event_id"]==str(recorded.event_id)
        from persona_agent.admin_execution_monitor import read_monitor
        from test_p35_f2a_developer_cli import credential
        token=credential(dsn,user,instance)
        monitor=call(dsn,read_monitor,token.token,instance)
        proof=[p for p in monitor.arbitration if p.operation_id==expected]
        if withdraw_after_enqueue:
            assert not proof
        else:
            observed,=proof
            assert observed.kind=="GOAL_RESOURCE_PREFERENCE"
            assert observed.preference_event_id==recorded.event_id
            assert observed.displaced_operation_id==later

        remaining=call(dsn,run_one_agent_step,worker_id="p2-priority-nonexclusive")
        assert remaining.operation_id==later
        assert call(dsn,reconcile_agent_step,
            TrustedPlatformActor(user_id=user,source_id="p4-test-result"),later).resolution=="VERIFIED"
    finally:
        call(dsn,configure_resource_pool,RESOURCE_KEY,capacity_units=8,p0_reserved_units=0)


@pytest.mark.parametrize("mode",["no_grant","success","claim"])
def test_direct_reviewed_child_requires_separate_background_grant_and_live_proof(dsn,monkeypatch,mode):
    from psycopg.rows import dict_row
    from persona_agent.runtime import VersionConflict
    from persona_agent.goal_contribution import review_goal_contribution
    from persona_agent.procedure_run_state import start_procedure_run
    from persona_agent.operation_scheduler import claim_operation
    from persona_agent.procedure_agent_state import _read_authorized_execution
    from persona_agent.task_contracts import CreateTaskCommand
    from persona_agent.task_state import create_task
    from persona_agent.operation_control import acknowledge_cancel
    from test_phase3_agent_operations import agent_method,configured_pool
    from test_phase3_runs import published,start_command
    from test_phase3_tasks import approve as approve_task
    from test_goal_dependency_readiness import version
    from test_goal_planning import create_planning_goal,contribution_command
    import test_phase3_goals as goals
    from workflow_evidence_helpers import link_memory,invalidate
    _close_fixture_turns(dsn,monkeypatch)
    user,_,instance,conv,template=published(dsn,defined=agent_method())
    configured_pool(dsn)
    parent=create_planning_goal(dsn,user,instance,conv,"analyze local instruction")
    child=create_planning_goal(dsn,user,instance,conv,"count local instruction words",parent=parent)
    assert goals.alignment_projection(dsn,user,instance,child)[0]=="REVIEW"
    review=goals.authorize(dsn,user,instance,contribution_command(dsn,user,instance,conv,parent,child))
    call(dsn,review_goal_contribution,user_actor(user),review)
    saved=link_memory(dsn,user,instance,conv,review.approval_turn_id)
    text="Please analyze this local instruction and count its words."
    source=goals.turn(dsn,user,instance,conv,text)
    task=CreateTaskCommand(instance_id=instance,expected_generation=1,idempotency_key=uuid4().hex,
        conversation_id=conv,evidence_turn_id=source.turn_id,evidence_quote=text,
        task_id=uuid4(),goal_id=child,expected_goal_version=version(dsn,user,instance,child),
        title="Inspect local instruction",action_description="Analyze the local instruction and count words",
        executor="AGENT",capability=SLOW_TOOL,completion_criterion="Return bounded text statistics",
        evidence_requirement="Claim-fenced registered result")
    call(dsn,create_task,user_actor(user),approve_task(dsn,user,instance,task))
    run=start_command(dsn,user,instance,conv,template,task=task.task_id)
    call(dsn,start_procedure_run,user_actor(user),run)
    grant=prepare_approval(dsn,user,instance,conv,run.run_id)
    if mode!="no_grant":
        call(dsn,authorize_background_agent_step,user_actor(user),grant)
    ready(dsn,user,instance)
    assert check(dsn,
        """SELECT decision,reason FROM background_alignment_task_checks
           WHERE user_id=%s AND task_id=%s""",(user,task.task_id))==[("ELIGIBLE","VALIDATED")]
    if mode=="no_grant":
        assert call(dsn,dispatch_one_background_step,producer(user),instance,1) is None
        return
    operation=call(dsn,dispatch_one_background_step,producer(user),instance,1)
    assert operation.operation_id==grant.operation_id
    if mode=="success":
        lease=call(dsn,run_one_agent_step,worker_id="direct-contribution-success")
        assert lease.operation_id==grant.operation_id
        result=call(dsn,reconcile_agent_step,TrustedPlatformActor(user_id=user,source_id="p4-test-result"),grant.operation_id)
        assert result.resolution=="VERIFIED"
        assert check(dsn,"SELECT status FROM goal_records WHERE goal_id=%s",(parent,))==[("ACTIVE",)]
        assert check(dsn,"SELECT status FROM goal_tasks WHERE task_id=%s",(task.task_id,))==[("PLANNED",)]
        return
    lease=call(dsn,claim_operation,worker_id="direct-contribution-withdrawal",
        capabilities=(SLOW_TOOL,),operation_types=(PROCEDURE_AGENT_OPERATION,),lease_seconds=120)
    assert lease.operation_id==grant.operation_id
    invalidate(dsn,user,instance,saved,"EXPIRE")
    with psycopg.connect(dsn,autocommit=True) as conn:
        with conn.transaction(),conn.cursor(row_factory=dict_row) as cur:
            with pytest.raises(VersionConflict,match="Goal contribution"):
                _read_authorized_execution(cur,lease)
    assert check(dsn,"SELECT count(*) FROM procedure_agent_operation_results WHERE operation_id=%s",
                 (grant.operation_id,))==[(0,)]
    current=check(dsn,"SELECT version FROM operations WHERE operation_id=%s",(grant.operation_id,))[0][0]
    call(dsn,cancel_operation,user_actor(user),CancelOperationCommand(
        operation_id=grant.operation_id,expected_version=current,idempotency_key=uuid4().hex))
    call(dsn,acknowledge_cancel,lease)


@pytest.mark.parametrize("withdraw_basis",["approval","report"])
def test_revised_private_method_needs_exact_contribution_and_live_p2_review(dsn,monkeypatch,withdraw_basis):
    from psycopg.rows import dict_row
    import test_phase3_goals as goals
    from test_phase3_runs import published,start_command
    from test_phase3_tasks import make_goal,make_task
    from test_phase3_agent_operations import configured_pool,agent_method
    from test_goal_dependency_readiness import version
    from test_mvp06d_strategy_research import select_command
    from persona_agent.goal_state import select_goal_strategy
    from persona_agent.procedure_state import (create_personalized_approach,
        publish_shared_procedure,revise_personalized_approach)
    from persona_agent.procedure_contracts import ReviewProcedureContributionCommand
    from persona_agent.procedure_contribution import (read_procedure_contribution,
        review_procedure_contribution,procedure_revision_issue)
    from persona_agent.procedure_run_state import start_procedure_run,read_procedure_run
    from persona_agent.operation_scheduler import claim_operation
    from persona_agent.procedure_agent_state import _read_authorized_execution
    from persona_agent.operation_control import acknowledge_cancel
    from persona_agent.runtime import VersionConflict
    from persona_agent.alignment_owner_checks import validate_task_alignment
    from workflow_evidence_helpers import link_memory,invalidate

    _close_fixture_turns(dsn,monkeypatch)
    definition=agent_method()
    user,persona,instance,conv,template=published(dsn,defined=definition)
    configured_pool(dsn)
    goal=make_goal(dsn,user,instance,conv)
    source=goals.turn(dsn,user,instance,conv,"Try planning meals on Sundays")
    strategy,_=goals.strategy(dsn,user,instance,conv,source,goal,"Meal preparation")
    call(dsn,select_goal_strategy,user_actor(user),select_command(
        dsn,user,instance,conv,goal,strategy,version(dsn,user,instance,goal)))
    variant=procedure_fixtures.variant_command(dsn,user,instance,conv,template,1,
                                               goal=goal,strategy=strategy)
    call(dsn,create_personalized_approach,user_actor(user),variant)
    task,_,_=make_task(dsn,user,instance,conv,goal,version(dsn,user,instance,goal),
                       executor="AGENT",capability=SLOW_TOOL)
    old=start_command(dsn,user,instance,conv,template,variant=variant.variant_id,revision=1,task=task)
    call(dsn,start_procedure_run,user_actor(user),old)
    # A separately published definition and approved private revision, not
    # an in-place mutation of the old run or its execution grant.
    revised_step=definition.steps[0].model_copy(update={"instruction":"Analyze the updated local input and count words"})
    revised_definition=definition.model_copy(update={"steps":(revised_step,)})
    call(dsn,publish_shared_procedure,user_actor(user),procedure_fixtures.publication(
        dsn,user,persona,instance,conv,template,1,revised_definition))
    call(dsn,revise_personalized_approach,user_actor(user),procedure_fixtures.revise_command(
        dsn,user,instance,conv,variant.variant_id,1,2))
    fresh=start_command(dsn,user,instance,conv,template,version=2,
                         variant=variant.variant_id,revision=2,task=task)
    call(dsn,start_procedure_run,user_actor(user),fresh)
    assert call(dsn,read_procedure_run,user_actor(user),instance,old.run_id).variant_revision==1

    def issue(run):
        with psycopg.connect(dsn,autocommit=True) as conn:
            with conn.transaction(),conn.cursor(row_factory=dict_row) as cur:
                return procedure_revision_issue(cur,user,instance,run,goal)

    assert issue(old.run_id)=="PROCEDURE_REVISION_CHANGED"
    assert issue(fresh.run_id)=="PROCEDURE_CONTRIBUTION_REVIEW"
    # Separate initial variant and Task under the SAME selected strategy:
    # review debt is attached to one method, not the whole Goal.
    other_variant=procedure_fixtures.variant_command(dsn,user,instance,conv,template,2,
                                                      goal=goal,strategy=strategy)
    call(dsn,create_personalized_approach,user_actor(user),other_variant)
    other_task,_,_=make_task(dsn,user,instance,conv,goal,version(dsn,user,instance,goal),
                             executor="AGENT",capability=SLOW_TOOL,title="Inspect independent input")
    other_run=start_command(dsn,user,instance,conv,template,version=2,
                             variant=other_variant.variant_id,revision=1,task=other_task)
    call(dsn,start_procedure_run,user_actor(user),other_run)

    def alignment(task_id):
        # Exercise the actual owner projection; the production batch owns
        # its locks, this isolated test uses a read transaction.
        with psycopg.connect(dsn,autocommit=True) as conn:
            with conn.transaction(),conn.cursor(row_factory=dict_row) as cur:
                cur.execute("SELECT * FROM goal_tasks WHERE task_id=%s",(task_id,))
                return validate_task_alignment(cur,user,instance,cur.fetchone(),dependency=None)

    blocked=alignment(task)
    assert (blocked["decision"],blocked["reason"])==("REVIEW","PROCEDURE_CONTRIBUTION_REVIEW")
    assert alignment(other_task)["decision"]=="ELIGIBLE"
    view=call(dsn,read_procedure_contribution,user_actor(user),instance,variant.variant_id)
    assert view.state=="UNREVIEWED" and not view.dispatch_authorized
    def command(previous=None,quote=revised_step.success_test):
        src=goals.turn(dsn,user,instance,conv,"I reviewed this revised method against my approved goal.")
        return ReviewProcedureContributionCommand(instance_id=instance,expected_generation=1,
            idempotency_key=uuid4().hex,conversation_id=conv,evidence_turn_id=src.turn_id,
            evidence_quote="I reviewed this revised method against my approved goal.",
            variant_id=variant.variant_id,expected_revision=2,goal_id=goal,
            expected_goal_version=version(dsn,user,instance,goal),selection_id=view.selection_id,
            expected_previous_review_id=previous,goal_quote="Balanced meals",method_quote=quote,
            reason="I judge this bounded analysis useful to review the preparation instructions.")
    with pytest.raises(PermissionDenied):
        call(dsn,review_procedure_contribution,user_actor(user),command())
    wrong=procedure_fixtures.approve(dsn,user,instance,command(quote="Not in the method"))
    with pytest.raises(VersionConflict,match="exact goal and rendered method"):
        call(dsn,review_procedure_contribution,user_actor(user),wrong)
    first=procedure_fixtures.approve(dsn,user,instance,command())
    result=call(dsn,review_procedure_contribution,user_actor(user),first)
    assert call(dsn,review_procedure_contribution,user_actor(user),first).replayed
    assert issue(fresh.run_id) is None
    saved=link_memory(dsn,user,instance,conv,first.approval_turn_id)
    invalidate(dsn,user,instance,saved,"EXPIRE")
    assert issue(fresh.run_id)=="PROCEDURE_CONTRIBUTION_REVIEW"
    assert alignment(other_task)["decision"]=="ELIGIBLE"
    report=None
    if withdraw_basis=="report":
        report,_=goals.outcome_report(dsn,user,instance,conv,goal,
            version(dsn,user,instance,goal),"The local input format changed; review the method.","OBSTACLE")
    second=procedure_fixtures.approve(dsn,user,instance,command(result.entity_id))
    call(dsn,review_procedure_contribution,user_actor(user),second)
    assert issue(fresh.run_id) is None
    if report is not None:
        assert call(dsn,read_procedure_contribution,user_actor(user),instance,
                    variant.variant_id).reviewed_report_id==report.evidence_id
    saved=link_memory(dsn,user,instance,conv,
                      report.evidence_turn_id if report else second.approval_turn_id)

    # Review alone cannot authorize P2. Stage the separate approved grant,
    # then use the real preparation, P0 enqueue and worker claim path.
    approved=prepare_approval(dsn,user,instance,conv,fresh.run_id)
    call(dsn,authorize_background_agent_step,user_actor(user),approved)
    ready(dsn,user,instance)
    assert check(dsn,"SELECT decision,reason FROM background_alignment_task_checks WHERE user_id=%s AND task_id=%s",
                 (user,task))==[("ELIGIBLE","VALIDATED")]
    operation=call(dsn,dispatch_one_background_step,producer(user),instance,1)
    assert operation.operation_id==approved.operation_id
    lease=call(dsn,claim_operation,worker_id="revised-method-alignment",capabilities=(SLOW_TOOL,),
               operation_types=(PROCEDURE_AGENT_OPERATION,),lease_seconds=120)
    assert lease.operation_id==approved.operation_id
    invalidate(dsn,user,instance,saved,"EXPIRE")
    with psycopg.connect(dsn,autocommit=True) as conn:
        with conn.transaction(),conn.cursor(row_factory=dict_row) as cur:
            with pytest.raises(VersionConflict,match="Procedure contribution"):
                _read_authorized_execution(cur,lease)
    assert check(dsn,"SELECT count(*) FROM procedure_agent_operation_results WHERE operation_id=%s",
                 (approved.operation_id,))==[(0,)]
    current=check(dsn,"SELECT version FROM operations WHERE operation_id=%s",(approved.operation_id,))[0][0]
    call(dsn,cancel_operation,user_actor(user),CancelOperationCommand(
        operation_id=approved.operation_id,expected_version=current,idempotency_key=uuid4().hex))
    call(dsn,acknowledge_cancel,lease)

# F12.3: actual certified P2 paths, with no synthetic admission records.
def _f123_method_fixture(dsn,monkeypatch,revisions):
    import test_phase3_goals as goals
    from test_phase3_runs import published,start_command
    from test_phase3_tasks import make_goal,make_task
    from test_phase3_agent_operations import configured_pool,agent_method
    from test_goal_dependency_readiness import version
    from test_mvp06d_strategy_research import select_command
    from persona_agent.goal_state import select_goal_strategy
    from persona_agent.procedure_state import (create_personalized_approach,
        publish_shared_procedure,revise_personalized_approach)
    from persona_agent.procedure_contracts import ReviewProcedureContributionCommand
    from persona_agent.procedure_contribution import (
        read_procedure_contribution,review_procedure_contribution,
    )
    from persona_agent.procedure_run_state import start_procedure_run

    _close_fixture_turns(dsn,monkeypatch)
    definition=agent_method()
    user,persona,instance,conv,template=published(dsn,defined=definition)
    configured_pool(dsn)
    goal=make_goal(dsn,user,instance,conv)
    candidate_source=goals.turn(dsn,user,instance,conv,"Try planning meals on Sundays")
    strategy,_=goals.strategy(dsn,user,instance,conv,candidate_source,goal,"Meal preparation")
    selection=select_command(dsn,user,instance,conv,goal,strategy,version(dsn,user,instance,goal))
    call(dsn,select_goal_strategy,user_actor(user),selection)
    variants=[]
    for revision in revisions:
        cmd=procedure_fixtures.variant_command(dsn,user,instance,conv,template,1,
                                               goal=goal,strategy=strategy)
        call(dsn,create_personalized_approach,user_actor(user),cmd)
        variants.append(cmd.variant_id)
    if 2 in revisions:
        step=definition.steps[0].model_copy(update={
            "instruction":"Analyze the updated local input and count words"})
        changed=definition.model_copy(update={"steps":(step,)})
        call(dsn,publish_shared_procedure,user_actor(user),procedure_fixtures.publication(
            dsn,user,persona,instance,conv,template,1,changed))
    methods=[]
    for index,(variant,revision) in enumerate(zip(variants,revisions)):
        if revision==2:
            call(dsn,revise_personalized_approach,user_actor(user),procedure_fixtures.revise_command(
                dsn,user,instance,conv,variant,1,2))
        task,_,_=make_task(dsn,user,instance,conv,goal,version(dsn,user,instance,goal),
                           executor="AGENT",capability=SLOW_TOOL,title=f"Inspect method {index}")
        run=start_command(dsn,user,instance,conv,template,version=revision,
                          variant=variant,revision=revision,task=task)
        call(dsn,start_procedure_run,user_actor(user),run)
        if revision==2:
            view=call(dsn,read_procedure_contribution,user_actor(user),instance,variant)
            text="I reviewed the exact revised method against my meal goal."
            src=goals.turn(dsn,user,instance,conv,text)
            review=ReviewProcedureContributionCommand(instance_id=instance,expected_generation=1,
                idempotency_key=uuid4().hex,conversation_id=conv,evidence_turn_id=src.turn_id,
                evidence_quote=text,variant_id=variant,expected_revision=revision,goal_id=goal,
                expected_goal_version=view.goal_version,selection_id=view.selection_id,
                expected_previous_review_id=view.latest_review_id,goal_quote="Balanced meals",
                method_quote=definition.steps[0].success_test,
                reason="The bounded analysis contributes to reviewing the meal preparation method.")
            call(dsn,review_procedure_contribution,user_actor(user),
                 procedure_fixtures.approve(dsn,user,instance,review))
        methods.append((variant,task,run.run_id))
    return user,instance,conv,goal,template,selection,candidate_source,methods


def _f123_claim(dsn,user,approved):
    from persona_agent.operation_scheduler import claim_operation
    lease=call(dsn,claim_operation,worker_id="f123-method-alignment",capabilities=(SLOW_TOOL,),
               operation_types=(PROCEDURE_AGENT_OPERATION,),lease_seconds=120)
    assert lease.operation_id==approved.operation_id
    return lease


def _f123_assert_execution_revoked(dsn,user,approved,lease):
    from psycopg.rows import dict_row
    from persona_agent.procedure_agent_state import _read_authorized_execution
    from persona_agent.operation_control import acknowledge_cancel
    from persona_agent.runtime import VersionConflict
    with psycopg.connect(dsn,autocommit=True) as conn:
        with conn.transaction(),conn.cursor(row_factory=dict_row) as cur:
            with pytest.raises(VersionConflict,match="Procedure contribution"):
                _read_authorized_execution(cur,lease)
    assert check(dsn,"SELECT count(*) FROM procedure_agent_operation_results WHERE operation_id=%s",
                 (approved.operation_id,))==[(0,)]
    current=check(dsn,"SELECT version FROM operations WHERE operation_id=%s",
                  (approved.operation_id,))[0][0]
    call(dsn,cancel_operation,user_actor(user),CancelOperationCommand(
        operation_id=approved.operation_id,expected_version=current,idempotency_key=uuid4().hex))
    call(dsn,acknowledge_cancel,lease)


def test_scoped_revised_method_obstacle_preserves_other_fresh_p2_work(dsn,monkeypatch):
    from test_p3_f123_method_obstacle_evidence import record_scope
    from test_phase3_tasks import make_goal,make_task
    from test_phase3_runs import start_command
    from persona_agent.procedure_run_state import start_procedure_run
    from workflow_evidence_helpers import link_memory,invalidate
    from psycopg.rows import dict_row
    from persona_agent.procedure_agent_state import _read_authorized_execution

    user,instance,conv,goal,template,_,_,methods=_f123_method_fixture(dsn,monkeypatch,(2,2))
    (a,at,ar),(b,bt,br)=methods
    other=make_goal(dsn,user,instance,conv)
    ot,_,_=make_task(dsn,user,instance,conv,other,1,executor="AGENT",capability=SLOW_TOOL)
    independent=start_command(dsn,user,instance,conv,template,version=2,task=ot)
    call(dsn,start_procedure_run,user_actor(user),independent)
    aa=prepare_approval(dsn,user,instance,conv,ar)
    ba=prepare_approval(dsn,user,instance,conv,br)
    call(dsn,authorize_background_agent_step,user_actor(user),aa)
    call(dsn,authorize_background_agent_step,user_actor(user),ba)
    obstacle,_=record_scope(dsn,user,instance,conv,goal,a)
    saved=link_memory(dsn,user,instance,conv,obstacle.approval_turn_id)
    ready(dsn,user,instance)
    assert check(dsn,"SELECT decision,reason FROM background_alignment_task_checks WHERE user_id=%s AND task_id=%s",
                 (user,at))==[("REVIEW","PROCEDURE_CONTRIBUTION_REVIEW")]
    assert check(dsn,"SELECT decision,reason FROM background_alignment_task_checks WHERE user_id=%s AND task_id=%s",
                 (user,bt))==[("ELIGIBLE","VALIDATED")]
    assert check(dsn,"SELECT decision,reason FROM background_alignment_task_checks WHERE user_id=%s AND task_id=%s",
                 (user,ot))==[("ELIGIBLE","VALIDATED")]
    admitted=call(dsn,dispatch_one_background_step,producer(user),instance,1)
    assert admitted.operation_id==ba.operation_id
    lease=_f123_claim(dsn,user,ba)
    with psycopg.connect(dsn,autocommit=True) as conn:
        with conn.transaction(),conn.cursor(row_factory=dict_row) as cur:
            assert _read_authorized_execution(cur,lease)[1]==ba.max_words
    # Loss of the exact scope approval makes the report potentially
    # Goal-wide again, even after the sibling's epoch and lease were valid.
    invalidate(dsn,user,instance,saved,"EXPIRE")
    _f123_assert_execution_revoked(dsn,user,ba,lease)
    assert check(dsn,"SELECT count(*) FROM operations WHERE operation_id=%s",
                 (aa.operation_id,))==[(0,)]


@pytest.mark.parametrize("revision,basis",[(1,"selection-approval"),(2,"strategy-source")])
def test_linked_method_live_selection_withdrawal_after_claim(dsn,monkeypatch,revision,basis):
    from workflow_evidence_helpers import link_memory,invalidate
    from psycopg.rows import dict_row
    from persona_agent.procedure_agent_state import _read_authorized_execution

    user,instance,conv,goal,_,selection,source,methods=_f123_method_fixture(
        dsn,monkeypatch,(revision,))
    _,task,run=methods[0]
    saved=link_memory(dsn,user,instance,conv,
        selection.approval_turn_id if basis=="selection-approval" else source.turn_id)
    approved=prepare_approval(dsn,user,instance,conv,run)
    call(dsn,authorize_background_agent_step,user_actor(user),approved)
    ready(dsn,user,instance)
    assert check(dsn,"SELECT decision,reason FROM background_alignment_task_checks WHERE user_id=%s AND task_id=%s",
                 (user,task))==[("ELIGIBLE","VALIDATED")]
    assert call(dsn,dispatch_one_background_step,producer(user),instance,1).operation_id==approved.operation_id
    lease=_f123_claim(dsn,user,approved)
    with psycopg.connect(dsn,autocommit=True) as conn:
        with conn.transaction(),conn.cursor(row_factory=dict_row) as cur:
            assert _read_authorized_execution(cur,lease)[1]==approved.max_words
    invalidate(dsn,user,instance,saved,"EXPIRE")
    _f123_assert_execution_revoked(dsn,user,approved,lease)

# F12.4: contribution review is a distinct owner decision, not a P2 grant.
def test_revised_standalone_task_method_requires_exact_review_and_live_proof(dsn,monkeypatch):
    from psycopg.rows import dict_row
    import test_phase3_goals as goals
    from test_phase3_runs import published,start_command
    from test_phase3_tasks import make_goal,make_task
    from test_phase3_agent_operations import configured_pool,agent_method
    from test_goal_dependency_readiness import version
    from test_goal_planning import plan
    from persona_agent.procedure_state import (create_personalized_approach,
        publish_shared_procedure,revise_personalized_approach)
    from persona_agent.procedure_run_state import start_procedure_run
    from persona_agent.procedure_contracts import ReviewTaskMethodContributionCommand
    from persona_agent.procedure_task_contribution import (
        read_task_method_contribution,review_task_method_contribution,
    )
    from persona_agent.procedure_contribution import procedure_revision_issue
    from persona_agent.procedure_agent_state import _read_authorized_execution
    from persona_agent.runtime import VersionConflict
    from workflow_evidence_helpers import link_memory,invalidate

    _close_fixture_turns(dsn,monkeypatch)
    definition=agent_method()
    user,persona,instance,conv,template=published(dsn,defined=definition)
    configured_pool(dsn)
    goal=make_goal(dsn,user,instance,conv)
    variant=procedure_fixtures.variant_command(dsn,user,instance,conv,template,1)
    call(dsn,create_personalized_approach,user_actor(user),variant)
    changed=definition.model_copy(update={"steps":(definition.steps[0].model_copy(update={
        "instruction":"Analyze the updated local input and count words"}),)})
    call(dsn,publish_shared_procedure,user_actor(user),procedure_fixtures.publication(
        dsn,user,persona,instance,conv,template,1,changed))
    call(dsn,revise_personalized_approach,user_actor(user),procedure_fixtures.revise_command(
        dsn,user,instance,conv,variant.variant_id,1,2))
    task,_,_=make_task(dsn,user,instance,conv,goal,version(dsn,user,instance,goal),
                        executor="AGENT",capability=SLOW_TOOL,title="Inspect revised input")
    run=start_command(dsn,user,instance,conv,template,version=2,
                      variant=variant.variant_id,revision=2,task=task)
    call(dsn,start_procedure_run,user_actor(user),run)
    # A separately approved shared method is immutable, not implicitly
    # revised by the newer publication or the private revision.
    other,_,_=make_task(dsn,user,instance,conv,goal,version(dsn,user,instance,goal),
                         executor="AGENT",capability=SLOW_TOOL,title="Inspect independent input")
    shared=start_command(dsn,user,instance,conv,template,version=1,task=other)
    call(dsn,start_procedure_run,user_actor(user),shared)
    def issue(r):
        with psycopg.connect(dsn,autocommit=True) as conn:
            with conn.transaction(),conn.cursor(row_factory=dict_row) as cur:
                return procedure_revision_issue(cur,user,instance,r,goal)
    def view():
        return call(dsn,read_task_method_contribution,user_actor(user),instance,run.run_id)
    def command(decision="ACCEPT",**changes):
        v=view()
        text="I reviewed the exact Task-bound method against the agreed goal."
        src=goals.turn(dsn,user,instance,conv,text)
        fields=dict(instance_id=instance,expected_generation=1,idempotency_key=uuid4().hex,
            conversation_id=conv,evidence_turn_id=src.turn_id,evidence_quote=text,
            run_id=v.run_id,expected_run_version=v.run_version,
            task_id=v.task_id,expected_task_version=v.task_version,
            goal_id=v.goal_id,expected_goal_version=v.goal_version,
            variant_id=v.variant_id,expected_variant_revision=v.variant_revision,
            method_sha256=v.method_sha256,expected_previous_review_id=v.latest_review_id,
            decision=decision,goal_quote="Balanced meals",task_quote="Inspect revised input",
            method_quote=changed.steps[0].instruction,
            reason="I explicitly reviewed this method for the approved Task contribution.",
            obstacle_context_sha256=v.obstacle_context_sha256 if decision=="ACCEPT" else None)
        return ReviewTaskMethodContributionCommand(**(fields|changes))
    def approve(cmd):
        return procedure_fixtures.approve(dsn,user,instance,cmd)
    def submit(cmd):
        return call(dsn,review_task_method_contribution,user_actor(user),cmd)
    assert view().state=="UNREVIEWED"
    assert issue(run.run_id)=="PROCEDURE_CONTRIBUTION_REVIEW"
    assert issue(shared.run_id) is None
    original=plan(dsn,user,instance,goal).snapshot.procedure_work_sha256
    with pytest.raises(PermissionDenied):
        submit(command())
    with pytest.raises(VersionConflict,match="binding or version"):
        submit(approve(command(task_id=other)))
    with pytest.raises(VersionConflict,match="exact Goal, Task"):
        submit(approve(command(task_quote="Not in the approved task")))
    first=approve(command())
    accepted=submit(first)
    assert submit(first).replayed
    assert view().latest_review_id==accepted.event_id and view().state=="CURRENT"
    assert issue(run.run_id) is None
    assert plan(dsn,user,instance,goal).snapshot.procedure_work_sha256!=original
    assert check(dsn,"SELECT count(*) FROM operations WHERE user_id=%s",(user,))==[(0,)]
    stale=approve(command())
    retirement=approve(command("RETIRE"))
    retired=submit(retirement)
    assert submit(retirement).replayed
    assert view().latest_review_id==retired.event_id and view().latest_decision=="RETIRE"
    assert issue(run.run_id)=="PROCEDURE_CONTRIBUTION_REVIEW"
    with pytest.raises(VersionConflict,match="review head changed"):
        submit(stale)
    saved=link_memory(dsn,user,instance,conv,retirement.approval_turn_id)
    invalidate(dsn,user,instance,saved,"EXPIRE")
    assert issue(run.run_id)=="PROCEDURE_CONTRIBUTION_REVIEW"
    assert issue(shared.run_id) is None
    renewed=approve(command())
    submit(renewed)
    assert view().state=="CURRENT"
    saved=link_memory(dsn,user,instance,conv,renewed.approval_turn_id)
    grant=prepare_approval(dsn,user,instance,conv,run.run_id)
    call(dsn,authorize_background_agent_step,user_actor(user),grant)
    ready(dsn,user,instance)
    assert check(dsn,"SELECT decision,reason FROM background_alignment_task_checks WHERE user_id=%s AND task_id=%s",
                 (user,task))==[("ELIGIBLE","VALIDATED")]
    assert check(dsn,"SELECT decision,reason FROM background_alignment_task_checks WHERE user_id=%s AND task_id=%s",
                 (user,other))==[("ELIGIBLE","VALIDATED")]
    assert call(dsn,dispatch_one_background_step,producer(user),instance,1).operation_id==grant.operation_id
    lease=_f123_claim(dsn,user,grant)
    with psycopg.connect(dsn,autocommit=True) as conn:
        with conn.transaction(),conn.cursor(row_factory=dict_row) as cur:
            assert _read_authorized_execution(cur,lease)[1]==grant.max_words
    invalidate(dsn,user,instance,saved,"EXPIRE")
    _f123_assert_execution_revoked(dsn,user,grant,lease)


def test_recursive_contribution_gates_changed_branch_not_independent_sibling(dsn,monkeypatch):
    from psycopg.rows import dict_row
    import test_phase3_goals as goals
    from test_goal_planning import create_planning_goal,contribution_command,accept_contribution
    from test_goal_dependency_readiness import version
    from test_phase3_tasks import make_task,make_goal
    from test_phase3_runs import start_command
    from test_mvp06d_strategy_research import select_command
    from test_p3_f123_method_obstacle_evidence import record_scope
    from persona_agent.goal_state import select_goal_strategy,list_goals
    from persona_agent.procedure_run_state import start_procedure_run
    from persona_agent.procedure_agent_state import _read_authorized_execution
    from persona_agent.operation_control import acknowledge_cancel
    from persona_agent.runtime import VersionConflict
    from workflow_evidence_helpers import link_memory,invalidate

    user,instance,conv,root,template,_,_,methods=_f123_method_fixture(dsn,monkeypatch,(2,))
    variant,root_task,_=methods[0]
    child=create_planning_goal(dsn,user,instance,conv,"inspect damaged part",parent=root)
    accept_contribution(dsn,user,instance,contribution_command(dsn,user,instance,conv,root,child))
    grand=create_planning_goal(dsn,user,instance,conv,"inspect bracket",parent=child)
    accept_contribution(dsn,user,instance,contribution_command(dsn,user,instance,conv,child,grand))
    leaf=create_planning_goal(dsn,user,instance,conv,"inspect screws",parent=grand)
    accept_contribution(dsn,user,instance,contribution_command(dsn,user,instance,conv,grand,leaf))
    sibling=create_planning_goal(dsn,user,instance,conv,"prepare tools",parent=root)
    accept_contribution(dsn,user,instance,contribution_command(dsn,user,instance,conv,root,sibling))
    independent=make_goal(dsn,user,instance,conv)
    before={g.goal_id:(g.desired_outcome,g.success_criterion) for g in
            call(dsn,list_goals,user_actor(user),instance)}
    def alignment(gid):
        return goals.alignment_projection(dsn,user,instance,gid)[:2]
    assert all(alignment(g)==("ELIGIBLE","VALIDATED") for g in (root,child,grand,leaf,sibling,independent))
    report,_=record_scope(dsn,user,instance,conv,root,variant)
    saved=link_memory(dsn,user,instance,conv,report.approval_turn_id)
    assert all(alignment(g)==("ELIGIBLE","VALIDATED") for g in (child,grand,leaf,sibling))
    work={}
    for gid in (leaf,sibling,independent):
        task,_,_=make_task(dsn,user,instance,conv,gid,version(dsn,user,instance,gid),
                           executor="AGENT",capability=SLOW_TOOL,title="Inspect approved local input")
        run=start_command(dsn,user,instance,conv,template,version=2,task=task)
        call(dsn,start_procedure_run,user_actor(user),run)
        work[gid]=(task,run.run_id)
    source=goals.turn(dsn,user,instance,conv,"Try planning meals on Sundays")
    strategy,_=goals.strategy(dsn,user,instance,conv,source,grand,"Changed grandchild method")
    call(dsn,select_goal_strategy,user_actor(user),select_command(
        dsn,user,instance,conv,grand,strategy,version(dsn,user,instance,grand)))
    assert alignment(grand)[0]==alignment(leaf)[0]=="REVIEW"
    assert all(alignment(g)==("ELIGIBLE","VALIDATED") for g in (root,child,sibling,independent))
    assert {g.goal_id:(g.desired_outcome,g.success_criterion) for g in
            call(dsn,list_goals,user_actor(user),instance)}==before
    grant=prepare_approval(dsn,user,instance,conv,work[sibling][1])
    call(dsn,authorize_background_agent_step,user_actor(user),grant)
    ready(dsn,user,instance)
    assert check(dsn,"SELECT decision,reason FROM background_alignment_task_checks WHERE user_id=%s AND task_id=%s",
                 (user,root_task))==[("REVIEW","PROCEDURE_CONTRIBUTION_REVIEW")]
    assert check(dsn,"SELECT decision,reason FROM background_alignment_task_checks WHERE user_id=%s AND task_id=%s",
                 (user,work[leaf][0]))==[("REVIEW","GOAL_LINEAGE_UNVERIFIED")]
    for gid in (sibling,independent):
        assert check(dsn,"SELECT decision,reason FROM background_alignment_task_checks WHERE user_id=%s AND task_id=%s",
                     (user,work[gid][0]))==[("ELIGIBLE","VALIDATED")]
    assert call(dsn,dispatch_one_background_step,producer(user),instance,1).operation_id==grant.operation_id
    lease=_f123_claim(dsn,user,grant)
    with psycopg.connect(dsn,autocommit=True) as conn:
        with conn.transaction(),conn.cursor(row_factory=dict_row) as cur:
            assert _read_authorized_execution(cur,lease)[1]==grant.max_words
    invalidate(dsn,user,instance,saved,"EXPIRE")
    assert alignment(sibling)[0]=="REVIEW"
    assert alignment(independent)==("ELIGIBLE","VALIDATED")
    with psycopg.connect(dsn,autocommit=True) as conn:
        with conn.transaction(),conn.cursor(row_factory=dict_row) as cur:
            with pytest.raises(VersionConflict,match="Goal contribution"):
                _read_authorized_execution(cur,lease)
    assert check(dsn,"SELECT count(*) FROM procedure_agent_operation_results WHERE operation_id=%s",
                 (grant.operation_id,))==[(0,)]
    current=check(dsn,"SELECT version FROM operations WHERE operation_id=%s",(grant.operation_id,))[0][0]
    call(dsn,cancel_operation,user_actor(user),CancelOperationCommand(
        operation_id=grant.operation_id,expected_version=current,idempotency_key=uuid4().hex))
    call(dsn,acknowledge_cancel,lease)


def test_f125_consolidated_material_contribution_and_independent_execution(dsn,monkeypatch):
    """US-058 C1/C2: real owner decisions, fresh ALIGN and registered P2 work.

    The semantic relevance decision is explicitly user-approved testimony,
    not independently judged by a model or this fixture. A changed child
    edge and affected revised method must not grant or stall other work.
    """
    import test_phase3_goals as goals
    from test_goal_planning import create_planning_goal,contribution_command,accept_contribution
    from test_goal_dependency_readiness import version
    from test_phase3_tasks import make_task
    from test_phase3_runs import start_command
    from test_mvp06d_strategy_research import select_command
    from test_p3_f123_method_obstacle_evidence import record_scope
    from persona_agent.goal_state import select_goal_strategy,list_goals
    from persona_agent.procedure_contracts import ReviewProcedureContributionCommand
    from persona_agent.procedure_contribution import (
        read_procedure_contribution,review_procedure_contribution,procedure_revision_issue,
    )
    from persona_agent.procedure_run_state import start_procedure_run
    from persona_agent.runtime import VersionConflict
    from psycopg.rows import dict_row

    user,instance,conv,root,template,_,_,methods=_f123_method_fixture(dsn,monkeypatch,(2,2))
    (affected,at,ar),(independent,bt,br)=methods
    child=create_planning_goal(dsn,user,instance,conv,"inspect damaged part",parent=root)
    child_review=accept_contribution(dsn,user,instance,contribution_command(
        dsn,user,instance,conv,root,child))
    leaf=create_planning_goal(dsn,user,instance,conv,"inspect screws",parent=child)
    leaf_review=accept_contribution(dsn,user,instance,contribution_command(
        dsn,user,instance,conv,child,leaf))
    sibling=create_planning_goal(dsn,user,instance,conv,"prepare tools",parent=root)
    accept_contribution(dsn,user,instance,contribution_command(dsn,user,instance,conv,root,sibling))

    tasks={}
    for gid in (leaf,sibling):
        task,_,_=make_task(dsn,user,instance,conv,gid,version(dsn,user,instance,gid),
                           executor="AGENT",capability=SLOW_TOOL,title="Inspect approved local input")
        run=start_command(dsn,user,instance,conv,template,version=2,task=task)
        call(dsn,start_procedure_run,user_actor(user),run)
        tasks[gid]=(task,run.run_id)
    before={g.goal_id:(g.desired_outcome,g.success_criterion,g.status) for g in
            call(dsn,list_goals,user_actor(user),instance)}
    def alignment(gid):
        return goals.alignment_projection(dsn,user,instance,gid)[:2]
    def method_state(variant):
        return call(dsn,read_procedure_contribution,user_actor(user),instance,variant)
    def issue(run):
        with psycopg.connect(dsn,autocommit=True) as conn:
            with conn.transaction(),conn.cursor(row_factory=dict_row) as cur:
                return procedure_revision_issue(cur,user,instance,run,root)
    def command(decision="ACCEPT",**changes):
        v=method_state(affected)
        src=goals.turn(dsn,user,instance,conv,"Review the affected revised method explicitly.")
        fields=dict(instance_id=instance,expected_generation=1,idempotency_key=uuid4().hex,
            conversation_id=conv,evidence_turn_id=src.turn_id,
            evidence_quote="Review the affected revised method explicitly.",
            variant_id=affected,expected_revision=2,goal_id=root,
            expected_goal_version=v.goal_version,selection_id=v.selection_id,
            expected_previous_review_id=v.latest_review_id,decision=decision,
            goal_quote="Balanced meals",method_quote="Registered read-only operation has a trusted result",
            reason="I explicitly reviewed whether this method serves the unchanged approved outcome.",
            obstacle_context_sha256=v.obstacle_context_sha256 if decision=="ACCEPT" else None)
        return ReviewProcedureContributionCommand(**(fields|changes))
    def submit(cmd):
        return call(dsn,review_procedure_contribution,user_actor(user),
                    procedure_fixtures.approve(dsn,user,instance,cmd))

    assert all(alignment(g)==("ELIGIBLE","VALIDATED") for g in (root,child,leaf,sibling))
    assert issue(ar) is None and issue(br) is None
    # A contribution review alone grants no execution. The sibling will
    # deliberately have no separate grant throughout this scenario.
    grants=[prepare_approval(dsn,user,instance,conv,r) for r in (ar,br,tasks[leaf][1])]
    for grant in grants:
        call(dsn,authorize_background_agent_step,user_actor(user),grant)
    assert check(dsn,"SELECT count(*) FROM operations WHERE user_id=%s",(user,))==[(0,)]

    src=goals.turn(dsn,user,instance,conv,"Try planning meals on Sundays")
    strategy,_=goals.strategy(dsn,user,instance,conv,src,child,"Changed descendant approach")
    call(dsn,select_goal_strategy,user_actor(user),select_command(
        dsn,user,instance,conv,child,strategy,version(dsn,user,instance,child)))
    assert alignment(child)[0]==alignment(leaf)[0]=="REVIEW"
    assert alignment(sibling)==("ELIGIBLE","VALIDATED")
    with pytest.raises(VersionConflict,match="exact approved objective quotes"):
        accept_contribution(dsn,user,instance,contribution_command(
            dsn,user,instance,conv,root,child,previous=child_review.entity_id,
            parent_quote="Unapproved replacement outcome"))
    renewed=accept_contribution(dsn,user,instance,contribution_command(
        dsn,user,instance,conv,root,child,previous=child_review.entity_id))
    assert renewed.entity_id!=child_review.entity_id
    assert alignment(child)==("ELIGIBLE","VALIDATED")
    assert alignment(leaf)[0]=="REVIEW"  # the separate affected edge is not renewed
    accept_contribution(dsn,user,instance,contribution_command(
        dsn,user,instance,conv,child,leaf,decision="RETIRE",previous=leaf_review.entity_id))
    assert alignment(leaf)[0]=="REVIEW"

    obstacle,_=record_scope(dsn,user,instance,conv,root,affected)
    assert issue(ar)=="PROCEDURE_CONTRIBUTION_REVIEW" and issue(br) is None
    assert alignment(child)==alignment(sibling)==("ELIGIBLE","VALIDATED")
    view=method_state(affected)
    assert [o.evidence_id for o in view.obstacles]==[obstacle.evidence_id]
    assert method_state(independent).state=="CURRENT"
    with pytest.raises(VersionConflict,match="obstacle context changed"):
        submit(command(obstacle_context_sha256="0"*64))
    accepted=submit(command())
    assert method_state(affected).latest_review_id==accepted.entity_id
    assert issue(ar) is None
    # A later explicit negative decision wins, even with an existing grant.
    retired=submit(command("RETIRE"))
    assert method_state(affected).latest_review_id==retired.entity_id
    assert issue(ar)=="PROCEDURE_CONTRIBUTION_REVIEW" and issue(br) is None
    assert check(dsn,"SELECT count(*) FROM operations WHERE user_id=%s",(user,))==[(0,)]

    ready(dsn,user,instance)
    for task,expected in ((at,("REVIEW","PROCEDURE_CONTRIBUTION_REVIEW")),
                          (bt,("ELIGIBLE","VALIDATED")),
                          (tasks[leaf][0],("REVIEW","GOAL_LINEAGE_UNVERIFIED")),
                          (tasks[sibling][0],("ELIGIBLE","VALIDATED"))):
        assert check(dsn,"SELECT decision,reason FROM background_alignment_task_checks "
                     "WHERE user_id=%s AND task_id=%s",(user,task))==[expected]
    assert call(dsn,dispatch_one_background_step,producer(user),instance,1).operation_id==grants[1].operation_id
    lease=call(dsn,run_one_agent_step,worker_id="f125-consolidated-contribution")
    assert lease.operation_id==grants[1].operation_id and lease.background_epoch==1
    result=call(dsn,reconcile_agent_step,TrustedPlatformActor(
        user_id=user,source_id="p4-test-result"),grants[1].operation_id)
    assert result.resolution=="VERIFIED"
    assert call(dsn,dispatch_one_background_step,producer(user),instance,1) is None
    # Background preparation also journals operations with no Task.
    # Require exactly the separately authorized AGENT operation, not
    # zero unrelated preparation work.
    assert check(dsn,"SELECT operation_id,task_id,status FROM operations "
                 "WHERE user_id=%s AND instance_id=%s AND operation_type=%s",
                 (user,instance,PROCEDURE_AGENT_OPERATION))==[(grants[1].operation_id,bt,"COMPLETED")]
    assert check(dsn,"SELECT operation_id,task_id,status FROM operations "
                 "WHERE user_id=%s AND instance_id=%s AND task_id IS NOT NULL",
                 (user,instance))==[(grants[1].operation_id,bt,"COMPLETED")]
    assert check(dsn,"SELECT count(*) FROM procedure_agent_operation_results WHERE operation_id=%s",
                 (grants[1].operation_id,))==[(1,)]
    # No objective rewrite, achievement, implicit Task completion or new
    # grant for the independently aligned sibling follows from the review.
    assert {g.goal_id:(g.desired_outcome,g.success_criterion,g.status) for g in
            call(dsn,list_goals,user_actor(user),instance)}==before
    assert check(dsn,"SELECT status FROM goal_tasks WHERE user_id=%s",(user,))==[("PLANNED",)]*4
