"""P3-04 AGENT operation vertical slice: P0 scheduler + scoped read-only tool."""
from uuid import uuid4
from datetime import datetime, timedelta, timezone
from concurrent.futures import ThreadPoolExecutor
from queue import Queue
import time

import pytest
psycopg=pytest.importorskip("psycopg")
from psycopg.rows import dict_row

from persona_agent.lifecycle import (
    SwitchPersonaCommand, TrustedPlatformActor, switch_persona,
)
from persona_agent.operation_contracts import (
    EffectClass, EnqueueOperation, OperationLease, Policy, Priority, StaleOperation,
)
from persona_agent.operation_scheduler import (
    claim_operation, configure_resource_pool, enqueue_operation,
)
from persona_agent.operation_control import (
    CancelOperationCommand, acknowledge_cancel, cancel_operation,
    complete_operation, reap_stale_operations,
)
from persona_agent.procedure_contracts import (
    ProcedureDefinition, ProcedureStep,
)
from persona_agent.procedure_agent_contracts import AuthorizeAgentStepCommand
import persona_agent.procedure_agent_state as agent_state
from persona_agent.procedure_agent_state import (
    _read_authorized_execution, authorize_agent_step, reconcile_agent_step,
    run_one_agent_step, schedule_agent_step,
)
from persona_agent.procedure_run_state import (
    read_procedure_run, start_procedure_run,
)
from persona_agent.runtime import PermissionDenied, StaleSelection, VersionConflict
from persona_agent.task_contracts import SetTaskPriorityCommand
from persona_agent.task_state import list_tasks, set_task_priority
from persona_agent.tool_contracts import (
    PROCEDURE_AGENT_OPERATION, SLOW_TOOL, RESOURCE_KEY,
)

from test_phase3_procedures import actor, approve, turn
from test_phase3_runs import published, run_status, start_command
from test_phase3_tasks import approve as approve_task, make_goal, make_task, priority


def call(dsn,fn,*args,**kwargs):
    with psycopg.connect(dsn,autocommit=True) as conn:
        return fn(conn,*args,**kwargs)


@pytest.fixture(autouse=True)
def isolate_older_queued_agent_jobs(dsn):
    """Keep this module's claims independent of earlier queued test jobs.

    P0 is a global priority queue: a valid older registered AGENT operation
    can be claimed before this test's own job. Use the *real* cancellation
    contract instead of changing statuses behind P0's back. In-flight jobs
    are not touched; only QUEUED/RETRY_WAIT entries are runnable candidates.
    """
    with psycopg.connect(dsn,autocommit=True) as conn:
        previous=conn.execute(
            """SELECT operation_id,user_id,version FROM operations
               WHERE operation_type=%s AND status IN ('QUEUED','RETRY_WAIT')""",
            (PROCEDURE_AGENT_OPERATION,),
        ).fetchall()
    for operation_id,user_id,version in previous:
        call(dsn,cancel_operation,actor(user_id),CancelOperationCommand(
            operation_id=operation_id,expected_version=version,
            idempotency_key=uuid4().hex,
        ))


def configured_pool(dsn):
    call(dsn,configure_resource_pool,RESOURCE_KEY,
         capacity_units=8,p0_reserved_units=0)


def agent_method(capability=SLOW_TOOL):
    return ProcedureDefinition(
        title="Analyze a procedure instruction",
        purpose="Run bounded registered read-only text analysis",
        applicability="Local non-sensitive demonstration data",
        limitations="No browsing or external side effects",
        policy="STABLE",preconditions=("Approved task",),
        steps=(ProcedureStep(
            step_id="inspect",instruction="Analyze the local test input and count words",
            executor="AGENT",capability=capability,
            success_test="Registered read-only operation has a trusted result",
        ),),
        success_tests=("Operation result has claim-generation provenance",),
    )


def staged(dsn,*,configured=True,capability=SLOW_TOOL,definition=None):
    user,persona,instance,conv,template=published(
        dsn,defined=definition or agent_method(capability),
    )
    if configured:
        configured_pool(dsn)
    goal=make_goal(dsn,user,instance,conv)
    task,_,_=make_task(dsn,user,instance,conv,goal,1,
                       executor="AGENT",capability=capability)
    command=start_command(dsn,user,instance,conv,template,task=task)
    call(dsn,start_procedure_run,actor(user),command)
    return user,instance,conv,goal,task,command.run_id


def authorization(dsn,user,instance,conv,run,*,task_version=1,
                  run_version=1,step_version=1,operation_id=None,
                  step_id="inspect"):
    evidence=turn(dsn,user,instance,conv,
                  "Please execute this registered read-only AGENT step.")
    request=AuthorizeAgentStepCommand(
        instance_id=instance,expected_generation=1,
        idempotency_key=uuid4().hex,conversation_id=conv,
        evidence_turn_id=evidence.turn_id,
        evidence_quote="Please execute this registered read-only AGENT step",
        operation_id=operation_id or uuid4(),
        run_id=run,expected_run_version=run_version,
        step_id=step_id,expected_step_version=step_version,
        expected_task_version=task_version,max_words=5,
    )
    return approve(dsn,user,instance,request)


def platform(user):
    return TrustedPlatformActor(
        user_id=user,source_id="procedure.agent.test.reconciler",
    )


def operation_row(dsn,operation_id):
    with psycopg.connect(dsn,autocommit=True) as conn:
        return conn.execute(
            """SELECT status,effect_status,task_id,claim_generation,
                      result_ref,version FROM operations WHERE operation_id=%s""",
            (operation_id,),
        ).fetchone()


def test_agent_step_executes_only_with_versioned_explicit_user_approval(dsn):
    user,instance,conv,goal,task,run=staged(dsn)
    cmd=authorization(dsn,user,instance,conv,run)
    admitted=call(dsn,schedule_agent_step,actor(user),cmd)
    assert admitted.status.value=="QUEUED"
    assert call(dsn,schedule_agent_step,actor(user),cmd).replayed
    assert operation_row(dsn,cmd.operation_id)[2]==task
    view=call(dsn,read_procedure_run,actor(user),instance,run)
    assert view.steps[0].status=="NOT_STARTED"
    assert not view.operation_dispatch_authorized

    lease=call(dsn,run_one_agent_step,worker_id="agent-worker-1")
    assert lease is not None and lease.operation_id==cmd.operation_id
    row=operation_row(dsn,cmd.operation_id)
    assert row[0]=="COMPLETED" and row[1]=="CONFIRMED"
    accepted=call(dsn,reconcile_agent_step,platform(user),cmd.operation_id)
    assert accepted.resolution=="VERIFIED"
    assert accepted.step_event_id is not None
    replay=call(dsn,reconcile_agent_step,platform(user),cmd.operation_id)
    assert replay.replayed and replay.resolution=="VERIFIED"
    assert replay.step_event_id==accepted.step_event_id
    state=call(dsn,read_procedure_run,actor(user),instance,run)
    assert state.steps[0].status=="VERIFIED" and state.steps[0].independently_verified
    assert state.next_step_id is None
    from test_mvp06b_guided_procedures import answer
    _,guide=answer(dsn,user,instance,conv,f"Continue procedure: {run}.")
    assert "not finalized automatically" in guide.text
    _,review=answer(dsn,user,instance,conv,"Back.")
    assert "Review step 1" in review.text
    _,refused=answer(dsn,user,instance,conv,"Correct this step: The previous result may be mistaken.")
    assert "Confirm correcting this step." not in refused.text
    assert call(dsn,read_procedure_run,actor(user),instance,run)==state
    assert call(dsn,list_tasks,actor(user),instance,goal)[0].status=="PLANNED"
    final=run_status(dsn,user,instance,conv,run,state.version,"FINISH")
    assert final.action=="RUN_USER_CONFIRMED"
    assert call(dsn,list_tasks,actor(user),instance,goal)[0].status=="PLANNED"
    with psycopg.connect(dsn,autocommit=True) as conn:
        row=conn.execute(
            """SELECT e.trust_level FROM procedure_run_step_events se
               JOIN events e ON e.event_id=se.event_id
               WHERE se.step_event_id=%s""",
            (accepted.step_event_id,),
        ).fetchone()
        assert row==("TRUSTED_PLATFORM",)


def test_forged_task_owned_enqueue_is_denied_without_staged_grant(dsn):
    user,instance,conv,goal,task,run=staged(dsn)
    with pytest.raises(ValueError,match="registered procedure gate"):
        EnqueueOperation(
            operation_id=uuid4(),instance_id=instance,expected_generation=1,
            idempotency_key=uuid4().hex,operation_type="arbitrary.code.exec",
            resources={RESOURCE_KEY:1},task_id=task,
        )
    operation_id=uuid4()
    cmd=EnqueueOperation(
        operation_id=operation_id,instance_id=instance,
        expected_generation=1,
        idempotency_key=f"procedure-agent:{operation_id}",
        operation_type=PROCEDURE_AGENT_OPERATION,
        execution_policy=Policy.FOREGROUND_ASYNC,
        priority_class=Priority.P1,effect_class=EffectClass.READ_ONLY,
        resources={RESOURCE_KEY:1},capabilities=(SLOW_TOOL,),
        concurrency_group=f"procedure.agent:{operation_id}",
        input_versions={"task":1,"procedure_run":1,"procedure_step":1},
        task_id=task,
    )
    with pytest.raises(PermissionDenied,match="authorization"):
        call(dsn,enqueue_operation,actor(user),cmd)
    assert operation_row(dsn,operation_id) is None


def test_nonregistered_or_mismatched_capability_cannot_be_authorized(dsn):
    user,instance,conv,goal,task,run=staged(
        dsn,capability="browser.search",
    )
    cmd=authorization(dsn,user,instance,conv,run)
    with pytest.raises(PermissionDenied,match="registered read-only"):
        call(dsn,authorize_agent_step,actor(user),cmd)
    assert operation_row(dsn,cmd.operation_id) is None


def test_task_priority_change_revokes_queued_operation_and_reconciliation(dsn):
    user,instance,conv,goal,task,run=staged(dsn)
    cmd=authorization(dsn,user,instance,conv,run)
    call(dsn,schedule_agent_step,actor(user),cmd)
    changed=priority(dsn,user,instance,conv,task,1,"SUSPEND")
    assert changed.version==2
    assert call(dsn,claim_operation,worker_id="invalid-claim",
                capabilities=(SLOW_TOOL,),
                operation_types=(PROCEDURE_AGENT_OPERATION,)) is None
    assert operation_row(dsn,cmd.operation_id)[0]=="QUEUED"
    # Existing P0 user cancellation closes the outstanding operation.
    status=call(dsn,cancel_operation,actor(user),CancelOperationCommand(
        operation_id=cmd.operation_id,expected_version=0,
        idempotency_key=uuid4().hex,
    ))
    assert status.value=="CANCELLED"
    result=call(dsn,reconcile_agent_step,platform(user),cmd.operation_id)
    assert result.resolution=="INVALIDATED"
    assert call(dsn,read_procedure_run,actor(user),instance,run
                ).steps[0].status=="NOT_STARTED"
    assert call(dsn,list_tasks,actor(user),instance,goal)[0].status=="PLANNED"


def test_cancellation_during_worker_prevents_fenced_completion(dsn):
    user,instance,conv,goal,task,run=staged(dsn)
    cmd=authorization(dsn,user,instance,conv,run)
    call(dsn,schedule_agent_step,actor(user),cmd)
    def cancel_mid_tool(text,max_words):
        with psycopg.connect(dsn,autocommit=True) as conn:
            row=conn.execute(
                "SELECT version FROM operations WHERE operation_id=%s",
                (cmd.operation_id,),
            ).fetchone()
        assert row is not None
        call(dsn,cancel_operation,actor(user),CancelOperationCommand(
            operation_id=cmd.operation_id,expected_version=row[0],
            idempotency_key=uuid4().hex,
        ))
        return "Text analysis: fake result is never accepted."
    lease=call(dsn,run_one_agent_step,worker_id="cancel-worker",
               executor=cancel_mid_tool)
    assert lease is not None and lease.operation_id==cmd.operation_id
    assert operation_row(dsn,cmd.operation_id)[0]=="CANCEL_REQUESTED"
    # An unacknowledged pending cancellation cannot pass COMPLETED or VERIFIED.
    with pytest.raises(VersionConflict,match="not terminal"):
        call(dsn,reconcile_agent_step,platform(user),cmd.operation_id)
    assert call(dsn,read_procedure_run,actor(user),instance,run
                ).steps[0].status=="NOT_STARTED"


def test_completed_operation_is_not_accepted_after_run_version_change(dsn):
    user,instance,conv,goal,task,run=staged(dsn)
    cmd=authorization(dsn,user,instance,conv,run)
    call(dsn,schedule_agent_step,actor(user),cmd)
    call(dsn,run_one_agent_step,worker_id="late-reconcile-worker")
    assert operation_row(dsn,cmd.operation_id)[0]=="COMPLETED"
    # A new user-approved pause invalidates original run input versions.
    run_status(dsn,user,instance,conv,run,1,"PAUSE")
    result=call(dsn,reconcile_agent_step,platform(user),cmd.operation_id)
    assert result.resolution=="INVALIDATED"
    assert call(dsn,read_procedure_run,actor(user),instance,run
                ).steps[0].status=="NOT_STARTED"


def test_user_approval_is_mandatory_and_run_cancellation_revokes_claim(dsn):
    user,instance,conv,goal,task,run=staged(dsn)
    approved=authorization(dsn,user,instance,conv,run)
    tampered=approved.model_copy(update={
        "approval_turn_id":None,"idempotency_key":uuid4().hex,
    })
    with pytest.raises(PermissionDenied,match="separate user approval"):
        call(dsn,authorize_agent_step,actor(user),tampered)
    queued=call(dsn,schedule_agent_step,actor(user),approved)
    assert queued.status.value=="QUEUED"
    run_status(dsn,user,instance,conv,run,1,"CANCEL")
    assert call(dsn,claim_operation,worker_id="revoked-after-run-stop",
                capabilities=(SLOW_TOOL,),
                operation_types=(PROCEDURE_AGENT_OPERATION,)) is None
    assert operation_row(dsn,approved.operation_id)[0]=="QUEUED"
    assert call(dsn,read_procedure_run,actor(user),instance,run
                ).steps[0].status=="NOT_STARTED"


def test_task_version_revocation_during_read_only_execution_rejects_result(dsn):
    user,instance,conv,goal,task,run=staged(dsn)
    approved=authorization(dsn,user,instance,conv,run)
    call(dsn,schedule_agent_step,actor(user),approved)
    def mutate_authority_during_tool(instruction,max_words):
        changed=priority(dsn,user,instance,conv,task,1,"SUSPEND")
        assert changed.version==2
        return "Text analysis: valid text from an obsolete task execution."
    lease=call(dsn,run_one_agent_step,worker_id="stale-task-version",
               executor=mutate_authority_during_tool)
    assert lease is not None
    # The tool ran with no DB lock. P0 refused its stale completion after
    # the Task domain changed while the worker was outside the transaction.
    current=operation_row(dsn,approved.operation_id)
    assert current[0]=="RUNNING" and current[3]==1
    assert current[4] is None
    assert call(dsn,read_procedure_run,actor(user),instance,run
                ).steps[0].status=="NOT_STARTED"


def test_completed_result_reconciliation_waits_for_persona_reactivation(dsn):
    user,instance,conv,goal,task,run=staged(dsn)
    cmd=authorization(dsn,user,instance,conv,run)
    call(dsn,schedule_agent_step,actor(user),cmd)
    call(dsn,run_one_agent_step,worker_id="completed-before-switch")
    assert operation_row(dsn,cmd.operation_id)[0]=="COMPLETED"
    # Create another instance and switch through the real lifecycle command.
    other_persona,other_instance=uuid4(),uuid4()
    with psycopg.connect(dsn,autocommit=True) as conn:
        conn.execute(
            "INSERT INTO persona_definitions(id,stable_key) VALUES(%s,%s)",
            (other_persona,"agent-test-"+other_persona.hex),
        )
        conn.execute(
            """INSERT INTO persona_instances(id,user_id,persona_id,label)
               VALUES(%s,%s,%s,'Other persona')""",
            (other_instance,user,other_persona),
        )
    switched=call(dsn,switch_persona,actor(user),SwitchPersonaCommand(
        expected_instance_id=instance,target_instance_id=other_instance,
        expected_generation=1,idempotency_key=uuid4().hex,
    ))
    assert switched.generation==2
    with pytest.raises(StaleSelection,match="defer"):
        call(dsn,reconcile_agent_step,platform(user),cmd.operation_id)
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute(
            "SELECT state FROM procedure_agent_operation_authorizations "
            "WHERE operation_id=%s",(cmd.operation_id,),
        ).fetchone()==("AUTHORIZED",)
    returned=call(dsn,switch_persona,actor(user),SwitchPersonaCommand(
        expected_instance_id=other_instance,target_instance_id=instance,
        expected_generation=2,idempotency_key=uuid4().hex,
    ))
    assert returned.generation==3
    accepted=call(dsn,reconcile_agent_step,platform(user),cmd.operation_id)
    assert accepted.resolution=="VERIFIED"
    assert call(dsn,read_procedure_run,actor(user),instance,run
                ).steps[0].status=="VERIFIED"


def test_late_reconciliation_accepts_work_completed_before_task_deadline(dsn):
    user,instance,conv,goal,task,run=staged(dsn)
    evidence=turn(dsn,user,instance,conv,
                  "Give this AGENT task a deadline.")
    rule=SetTaskPriorityCommand(
        instance_id=instance,expected_generation=1,
        idempotency_key=uuid4().hex,conversation_id=conv,
        evidence_turn_id=evidence.turn_id,
        evidence_quote="Give this AGENT task a deadline",
        task_id=task,expected_task_version=1,
        rule="SET_DEADLINE",
        deadline=datetime.now(timezone.utc)+timedelta(days=1),
    )
    call(dsn,set_task_priority,actor(user),approve_task(dsn,user,instance,rule))
    cmd=authorization(dsn,user,instance,conv,run,task_version=2)
    call(dsn,schedule_agent_step,actor(user),cmd)
    call(dsn,run_one_agent_step,worker_id="before-expiry")
    assert operation_row(dsn,cmd.operation_id)[0]=="COMPLETED"
    # The already completed operation remains valid historical evidence.
    # Simulate the clock passing without delaying an integration suite.
    with psycopg.connect(dsn,autocommit=True) as conn:
        conn.execute(
            "UPDATE goal_tasks SET deadline=clock_timestamp()-INTERVAL '1 day'"
            " WHERE task_id=%s",(task,),
        )
    assert "DEADLINE_EXPIRED" in call(
        dsn,list_tasks,actor(user),instance,goal,
    )[0].blockers
    accepted=call(dsn,reconcile_agent_step,platform(user),cmd.operation_id)
    assert accepted.resolution=="VERIFIED"
    assert call(dsn,read_procedure_run,actor(user),instance,run
                ).steps[0].status=="VERIFIED"
    assert call(dsn,list_tasks,actor(user),instance,goal)[0].status=="PLANNED"


def test_orphaned_staging_can_be_superseded_with_new_explicit_approval(dsn):
    user,instance,conv,goal,task,run=staged(dsn)
    first=authorization(dsn,user,instance,conv,run)
    granted=call(dsn,authorize_agent_step,actor(user),first)
    assert granted.operation_id==first.operation_id
    assert operation_row(dsn,first.operation_id) is None
    # The first process crashed after Procedure staging, before P0 enqueue.
    # Reauthorization, NOT silent reuse, replaces the orphaned grant.
    second=authorization(dsn,user,instance,conv,run)
    queued=call(dsn,schedule_agent_step,actor(user),second)
    assert queued.status.value=="QUEUED"
    with psycopg.connect(dsn,autocommit=True) as conn:
        rows=conn.execute(
            """SELECT operation_id,state FROM procedure_agent_operation_authorizations
               WHERE run_id=%s ORDER BY created_at,operation_id""",
            (run,),
        ).fetchall()
        assert len(rows)==2
        assert dict(rows)[first.operation_id]=="INVALIDATED"
        assert dict(rows)[second.operation_id]=="AUTHORIZED"
    with pytest.raises(PermissionDenied,match="authorization"):
        call(dsn,schedule_agent_step,actor(user),first)
    assert operation_row(dsn,first.operation_id) is None
    assert operation_row(dsn,second.operation_id)[0]=="QUEUED"


def _wait_until_db_lock(dsn, pid: int, *, max_wait: float=8.0) -> None:
    """Ensure the worker passed its initial fence and is actually blocked.

    Poll the PostgreSQL worker's wait state instead of assuming that a
    thread's start or an arbitrary sleep proves the intended lock race.
    """
    end=time.monotonic()+max_wait
    with psycopg.connect(dsn,autocommit=True) as monitor:
        while time.monotonic()<end:
            row=monitor.execute(
                "SELECT wait_event_type FROM pg_stat_activity WHERE pid=%s",
                (pid,),
            ).fetchone()
            if row is not None and row[0]=="Lock":
                return
            time.sleep(.025)
    raise AssertionError("worker never blocked on the intended database lock")


def _wait_past_postgres_timestamp(dsn, query: str, params=(), *,
                                  max_wait: float=12.0) -> None:
    """Wait for a database-clock boundary without mutating locked rows."""
    end=time.monotonic()+max_wait
    with psycopg.connect(dsn,autocommit=True) as monitor:
        while time.monotonic()<end:
            row=monitor.execute(query,params).fetchone()
            if row is not None and row[0]:
                return
            time.sleep(.035)
    raise AssertionError("deadline/lease did not expire within test bound")


def test_task_deadline_fenced_after_resource_pool_lock_wait(dsn):
    """The Task deadline must be live in P0's FINAL completion UPDATE.

    A task deadline can expire after the first admission check, while the
    completion transaction is blocked releasing a resource reservation.
    """
    user,instance,conv,goal,task,run=staged(dsn)
    cmd=authorization(dsn,user,instance,conv,run)
    call(dsn,schedule_agent_step,actor(user),cmd)
    lease=call(
        dsn,claim_operation,worker_id="deadline-race",
        capabilities=(SLOW_TOOL,),operation_types=(PROCEDURE_AGENT_OPERATION,),
        lease_seconds=30,
    )
    assert lease and lease.operation_id==cmd.operation_id
    with psycopg.connect(dsn,autocommit=True) as conn:
        conn.execute(
            """UPDATE goal_tasks
               SET deadline=clock_timestamp()+INTERVAL '5 seconds'
               WHERE task_id=%s AND user_id=%s AND instance_id=%s""",
            (task,user,instance),
        )
        assert conn.execute(
            "SELECT deadline>clock_timestamp() FROM goal_tasks WHERE task_id=%s",
            (task,),
        ).fetchone()==(True,)

    pid_queue=Queue()

    def complete_after_lock():
        with psycopg.connect(dsn,autocommit=True) as conn:
            pid_queue.put(conn.info.backend_pid)
            complete_operation(conn,lease,result_ref="untrusted-after-deadline")

    with ThreadPoolExecutor(max_workers=1) as pool:
        with psycopg.connect(dsn,autocommit=True) as locker:
            with locker.transaction():
                locker.execute(
                    "SELECT resource_key FROM execution_resource_pools "
                    "WHERE resource_key=%s FOR UPDATE",
                    (RESOURCE_KEY,),
                ).fetchone()
                future=pool.submit(complete_after_lock)
                backend_pid=pid_queue.get(timeout=5)
                _wait_until_db_lock(dsn,backend_pid)
                # First gate passed; completion is WAITING to release its
                # resource. Keep this lock held through Task expiry.
                _wait_past_postgres_timestamp(
                    dsn,
                    "SELECT deadline<=clock_timestamp() "
                    "FROM goal_tasks WHERE task_id=%s",
                    (task,),
                )
            # Locker committed, so completion can reach the final SQL fence.
            with pytest.raises(StaleOperation,match="completion fence"):
                future.result(timeout=10)

    row=operation_row(dsn,cmd.operation_id)
    assert row[0]=="RUNNING" and row[4] is None
    assert call(dsn,read_procedure_run,actor(user),instance,run
                ).steps[0].status=="NOT_STARTED"
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute(
            "SELECT active_units FROM execution_resource_pools WHERE resource_key=%s",
            (RESOURCE_KEY,),
        ).fetchone()[0]>=1  # release_resources was rolled back
    cancelled=call(dsn,cancel_operation,actor(user),CancelOperationCommand(
        operation_id=cmd.operation_id,expected_version=row[5],
        idempotency_key=uuid4().hex,
    ))
    assert cancelled.value=="CANCEL_REQUESTED"
    call(dsn,acknowledge_cancel,lease)


def test_claim_revalidated_after_goal_lock_wait_before_tool_dispatch(dsn):
    """An expired claim cannot invoke an AGENT tool after a slow authority read."""
    user,instance,conv,goal,task,run=staged(dsn)
    cmd=authorization(dsn,user,instance,conv,run)
    call(dsn,schedule_agent_step,actor(user),cmd)
    lease=call(
        dsn,claim_operation,worker_id="goal-lock-lease-race",
        capabilities=(SLOW_TOOL,),operation_types=(PROCEDURE_AGENT_OPERATION,),
        lease_seconds=3,
    )
    assert lease and lease.operation_id==cmd.operation_id
    pid_queue=Queue()
    executed=[]

    def prepare_then_dispatch():
        with psycopg.connect(dsn,autocommit=True) as conn:
            pid_queue.put(conn.info.backend_pid)
            with conn.transaction():
                with conn.cursor(row_factory=dict_row) as cur:
                    instruction,max_words=_read_authorized_execution(cur,lease)
            # Only reached if the pre-dispatch lease remains valid.
            executed.append((instruction,max_words))

    with ThreadPoolExecutor(max_workers=1) as pool:
        with psycopg.connect(dsn,autocommit=True) as locker:
            with locker.transaction():
                locker.execute(
                    "SELECT goal_id FROM goal_records WHERE goal_id=%s FOR UPDATE",
                    (goal,),
                ).fetchone()
                future=pool.submit(prepare_then_dispatch)
                backend_pid=pid_queue.get(timeout=5)
                _wait_until_db_lock(dsn,backend_pid)
                # Hold the goal ancestor lock after the FIRST claim check
                # until its P0 lease expires.
                _wait_past_postgres_timestamp(
                    dsn,"SELECT clock_timestamp()>=%s::timestamptz",
                    (lease.lease_until,),
                )
            with pytest.raises(StaleOperation,match="attempt is no longer valid"):
                future.result(timeout=10)

    assert executed==[]
    row=operation_row(dsn,cmd.operation_id)
    assert row[0]=="RUNNING" and row[4] is None
    call(dsn,reap_stale_operations,limit=100)
    recovered=operation_row(dsn,cmd.operation_id)
    assert recovered[0] in ("RETRY_WAIT","FAILED","BLOCKED","SUSPENDED")
    if recovered[0]=="RETRY_WAIT":
        call(dsn,cancel_operation,actor(user),CancelOperationCommand(
            operation_id=cmd.operation_id,expected_version=recovered[5],
            idempotency_key=uuid4().hex,
        ))


def test_task_deadline_expires_while_goal_lock_blocks_pre_dispatch(dsn,monkeypatch):
    """A live P0 lease must not authorize a tool after Task deadline expiry.

    The Task gate reads its deadline before _active_goal_chain takes its
    shared goal lock. Force that lock to wait across the task deadline,
    while the lease remains valid, and assert the executor is NOT called.
    """
    user,instance,conv,goal,task,run=staged(dsn)
    cmd=authorization(dsn,user,instance,conv,run)
    call(dsn,schedule_agent_step,actor(user),cmd)
    lease=call(
        dsn,claim_operation,worker_id="task-deadline-pre-dispatch",
        capabilities=(SLOW_TOOL,),operation_types=(PROCEDURE_AGENT_OPERATION,),
        lease_seconds=30,
    )
    assert lease is not None and lease.operation_id==cmd.operation_id
    with psycopg.connect(dsn,autocommit=True) as conn:
        conn.execute(
            """UPDATE goal_tasks
               SET deadline=clock_timestamp()+INTERVAL '5 seconds'
               WHERE task_id=%s AND user_id=%s AND instance_id=%s""",
            (task,user,instance),
        )
        assert conn.execute(
            """SELECT deadline>clock_timestamp() FROM goal_tasks
               WHERE task_id=%s""",(task,),
        ).fetchone()==(True,)

    # The production runner uses P0's claim_operation. Supply the already
    # claimed lease to exercise its real pre-dispatch read without allowing
    # it to claim another job from the global P0 queue.
    monkeypatch.setattr(agent_state,"claim_operation",lambda *args,**kwargs:lease)
    executed=[]
    pid_queue=Queue()

    def executor(instruction,max_words):
        executed.append((instruction,max_words))
        return "This result must not exist"

    def run_after_goal_wait():
        with psycopg.connect(dsn,autocommit=True) as conn:
            pid_queue.put(conn.info.backend_pid)
            return agent_state.run_one_agent_step(
                conn,worker_id=lease.worker_id,executor=executor,
                lease_seconds=30,
            )

    with ThreadPoolExecutor(max_workers=1) as pool:
        with psycopg.connect(dsn,autocommit=True) as locker:
            with locker.transaction():
                locker.execute(
                    """SELECT goal_id FROM goal_records
                       WHERE goal_id=%s FOR UPDATE""",(goal,),
                ).fetchone()
                future=pool.submit(run_after_goal_wait)
                pid=pid_queue.get(timeout=5)
                _wait_until_db_lock(dsn,pid)
                # The worker is blocked in _active_goal_chain, after the
                # first Task deadline gate but before final dispatch checks.
                _wait_past_postgres_timestamp(
                    dsn,
                    """SELECT deadline<=clock_timestamp() FROM goal_tasks
                       WHERE task_id=%s""",
                    (task,),
                )
                with psycopg.connect(dsn,autocommit=True) as monitor:
                    assert monitor.execute(
                        """SELECT lease_until>clock_timestamp()
                           FROM operations WHERE operation_id=%s""",
                        (cmd.operation_id,),
                    ).fetchone()==(True,)
            result=future.result(timeout=10)

    assert result is not None and result.operation_id==cmd.operation_id
    assert executed==[]
    operation=operation_row(dsn,cmd.operation_id)
    assert operation[0]=="RUNNING" and operation[4] is None
    assert call(dsn,read_procedure_run,actor(user),instance,run
                ).steps[0].status=="NOT_STARTED"
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute(
            """SELECT count(*) FROM procedure_agent_operation_results
               WHERE operation_id=%s""",(cmd.operation_id,),
        ).fetchone()==(0,)
    cancelled=call(dsn,cancel_operation,actor(user),CancelOperationCommand(
        operation_id=cmd.operation_id,expected_version=operation[5],
        idempotency_key=uuid4().hex,
    ))
    assert cancelled.value=="CANCEL_REQUESTED"
    call(dsn,acknowledge_cancel,lease)


def test_parallel_completed_agent_steps_reconcile_serially_without_deadlock(dsn):
    """Two P0-completed operations in one run must not upgrade run SHARE locks.

    They originate from distinct AGENT steps with the same pinned run
    revision. Both results are valid before reconciliation; the first
    committed procedure result increments the run revision, and the second
    is then intentionally INVALIDATED. Neither may deadlock the other.
    """
    definition=ProcedureDefinition(
        title="Two independent read-only steps",
        purpose="Exercise concurrent result reconciliation in one run",
        applicability="Deterministic locally registered text statistics",
        limitations="No external side effects",
        policy="STABLE",preconditions=("User approved both AGENT steps",),
        steps=(
            ProcedureStep(
                step_id="inspect",
                instruction="Analyze the first local text sample",
                executor="AGENT",capability=SLOW_TOOL,
                success_test="First registered tool result persisted",
            ),
            ProcedureStep(
                step_id="inspect_more",
                instruction="Analyze the second local text sample",
                executor="AGENT",capability=SLOW_TOOL,
                success_test="Second registered tool result persisted",
            ),
        ),
        success_tests=("Both outputs have independently fenced provenance",),
    )
    user,instance,conv,goal,task,run=staged(dsn,definition=definition)
    first=authorization(dsn,user,instance,conv,run,step_id="inspect")
    second=authorization(dsn,user,instance,conv,run,step_id="inspect_more")
    for cmd in (first,second):
        queued=call(dsn,schedule_agent_step,actor(user),cmd)
        assert queued.status.value=="QUEUED"
    claimed=[]
    for i in range(2):
        lease=call(dsn,run_one_agent_step,worker_id=f"two-step-worker-{i}")
        assert lease is not None
        claimed.append(lease.operation_id)
    assert set(claimed)=={first.operation_id,second.operation_id}
    assert all(operation_row(dsn,cmd.operation_id)[0]=="COMPLETED"
               for cmd in (first,second))
    initial=call(dsn,read_procedure_run,actor(user),instance,run)
    assert initial.version==1
    assert all(step.status=="NOT_STARTED" for step in initial.steps)

    # Real PostgreSQL row lock: both result consumers must block while
    # the run is held FOR SHARE, then serialize their exclusive writes.
    # An attempt to obtain shared run locks before upgrading them can
    # create the exact lock-upgrade deadlock reported by Codex.
    pids=Queue()

    def reconcile_on_connection(cmd):
        with psycopg.connect(dsn,autocommit=True) as conn:
            pids.put(conn.info.backend_pid)
            return reconcile_agent_step(conn,platform(user),cmd.operation_id)

    with ThreadPoolExecutor(max_workers=2) as pool:
        with psycopg.connect(dsn,autocommit=True) as blocker:
            with blocker.transaction():
                blocker.execute(
                    """SELECT run_id FROM procedure_runs WHERE run_id=%s
                       FOR SHARE""",(run,),
                ).fetchone()
                futures=[pool.submit(reconcile_on_connection,cmd)
                         for cmd in (first,second)]
                worker_pids={pids.get(timeout=5) for _ in range(2)}
                assert len(worker_pids)==2
                for pid in worker_pids:
                    _wait_until_db_lock(dsn,pid)
            outcomes=[future.result(timeout=15) for future in futures]

    assert sorted(out.resolution for out in outcomes)==["INVALIDATED","VERIFIED"]
    winner=next(out for out in outcomes if out.resolution=="VERIFIED")
    assert winner.step_event_id is not None
    state=call(dsn,read_procedure_run,actor(user),instance,run)
    assert state.version==2
    assert sum(step.status=="VERIFIED" for step in state.steps)==1
    assert sum(step.status=="NOT_STARTED" for step in state.steps)==1
    assert call(dsn,list_tasks,actor(user),instance,goal)[0].status=="PLANNED"

    with psycopg.connect(dsn,autocommit=True) as conn:
        events=conn.execute(
            """SELECT event_type,count(*) FROM events
               WHERE user_id=%s AND instance_id=%s AND event_type IN
                 ('procedure.agent.result_accepted.v1',
                  'procedure.agent.result_invalidated.v1')
               GROUP BY event_type""",(user,instance),
        ).fetchall()
        assert dict(events)=={
            "procedure.agent.result_accepted.v1":1,
            "procedure.agent.result_invalidated.v1":1,
        }
        rows=conn.execute(
            """SELECT state,count(*) FROM procedure_agent_operation_authorizations
               WHERE run_id=%s GROUP BY state""",(run,),
        ).fetchall()
        assert dict(rows)=={"RECONCILED":1,"INVALIDATED":1}
    assert all(
        call(dsn,reconcile_agent_step,platform(user),cmd.operation_id).replayed
        for cmd in (first,second)
    )


@pytest.mark.parametrize("when",["DURING","AFTER_COMPLETION"])
def test_memory_invalidates_agent_grant_without_erasing_actual_result(dsn,when):
    from workflow_evidence_helpers import link_memory,invalidate
    user,instance,conv,goal,task,run=staged(dsn)
    cmd=authorization(dsn,user,instance,conv,run)
    saved=link_memory(dsn,user,instance,conv,cmd.evidence_turn_id)
    call(dsn,schedule_agent_step,actor(user),cmd)
    invoked=[]
    def executor(instruction,max_words):
        invoked.append(instruction)
        if when=="DURING":
            invalidate(dsn,user,instance,saved)
        return "Text analysis: actual read-only result."
    lease=call(dsn,run_one_agent_step,worker_id="source-fence",executor=executor)
    assert lease.operation_id==cmd.operation_id and len(invoked)==1
    row=operation_row(dsn,cmd.operation_id)
    if when=="DURING":
        assert row[0]=="RUNNING" and row[4] is None
        call(dsn,cancel_operation,actor(user),CancelOperationCommand(
            operation_id=cmd.operation_id,expected_version=row[5],idempotency_key=uuid4().hex))
        call(dsn,acknowledge_cancel,lease)
    else:
        assert row[0]=="COMPLETED" and row[4]
        invalidate(dsn,user,instance,saved)
    assert call(dsn,reconcile_agent_step,platform(user),cmd.operation_id).resolution=="INVALIDATED"
    assert call(dsn,read_procedure_run,actor(user),instance,run).steps[0].status=="NOT_STARTED"
    assert operation_row(dsn,cmd.operation_id)[0]==("CANCELLED" if when=="DURING" else "COMPLETED")
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT count(*) FROM procedure_agent_operation_results WHERE operation_id=%s",
                            (cmd.operation_id,)).fetchone()[0]==1


def test_reconfirmed_prerequisite_does_not_revive_old_agent_grant(dsn):
    from test_phase3_tasks import edge,report_done,confirm_done,correction_command
    from persona_agent.task_state import correct_task_outcome
    user,instance,conv,goal,task,run=staged(dsn)
    prerequisite,_,_=make_task(dsn,user,instance,conv,goal,2,title="Prerequisite")
    linked=edge(dsn,user,instance,conv,task,prerequisite,3)
    report=report_done(dsn,user,instance,conv,prerequisite,1)
    first=confirm_done(dsn,user,instance,conv,prerequisite,report.version,report.report_id)
    cmd=authorization(dsn,user,instance,conv,run,task_version=linked.version)
    call(dsn,schedule_agent_step,actor(user),cmd)
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT task_prerequisite_confirmations FROM procedure_agent_operation_authorizations WHERE operation_id=%s",
                            (cmd.operation_id,)).fetchone()[0]=={str(prerequisite):str(first.confirmation_id)}
    corrected=call(dsn,correct_task_outcome,actor(user),correction_command(
        dsn,user,instance,conv,prerequisite,first.version,confirmation_id=first.confirmation_id))
    fresh=report_done(dsn,user,instance,conv,prerequisite,corrected.version)
    second=confirm_done(dsn,user,instance,conv,prerequisite,fresh.version,fresh.report_id)
    assert second.confirmation_id!=first.confirmation_id
    assert call(dsn,claim_operation,worker_id="old-pinned-grant",capabilities=(SLOW_TOOL,),
                operation_types=(PROCEDURE_AGENT_OPERATION,)) is None
    row=operation_row(dsn,cmd.operation_id)
    assert row[0]=="QUEUED"
    call(dsn,cancel_operation,actor(user),CancelOperationCommand(
        operation_id=cmd.operation_id,expected_version=row[5],idempotency_key=uuid4().hex))
    assert call(dsn,reconcile_agent_step,platform(user),cmd.operation_id).resolution=="INVALIDATED"
    renewed=authorization(dsn,user,instance,conv,run,task_version=linked.version)
    call(dsn,schedule_agent_step,actor(user),renewed)
    lease=call(dsn,run_one_agent_step,worker_id="new-pinned-grant")
    assert lease.operation_id==renewed.operation_id
    assert call(dsn,reconcile_agent_step,platform(user),renewed.operation_id).resolution=="VERIFIED"

# P3-F1.2a uses real owner-approved tasks, runs and operations. No direct
# state mutation or injected result data in the qualification read.
def qualified_staged(dsn, *, input_text=None, max_words=5, exact_goal=False):
    from persona_agent.task_contracts import CreateTaskCommand
    from persona_agent.task_state import create_task
    from persona_agent.task_outcome_contracts import TextStatisticsCriterion
    method = agent_method()
    criterion = TextStatisticsCriterion(
        input_text=method.steps[0].instruction if input_text is None else input_text,
        max_words=max_words,
    )
    user,_,instance,conv,template=published(dsn,defined=method)
    configured_pool(dsn)
    if exact_goal:
        from persona_agent.goal_contracts import CreateGoalCommand
        from persona_agent.goal_outcome import one_time_text_statistics_goal_fields
        from persona_agent.goal_state import create_goal
        from test_phase3_goals import authorize
        source=turn(dsn,user,instance,conv,"Obtain the exact local text statistics once.")
        goal_command=CreateGoalCommand(
            instance_id=instance,expected_generation=1,idempotency_key=uuid4().hex,
            conversation_id=conv,evidence_turn_id=source.turn_id,
            evidence_quote="Obtain the exact local text statistics once.",
            goal_id=uuid4(),title="Obtain exact text statistics",horizon="SHORT",
            **one_time_text_statistics_goal_fields(criterion),
        )
        call(dsn,create_goal,actor(user),authorize(dsn,user,instance,goal_command))
        goal=goal_command.goal_id
    else:
        goal=make_goal(dsn,user,instance,conv)
    text="Create a task to return these exact text statistics."
    source=turn(dsn,user,instance,conv,text)
    task=CreateTaskCommand(
        instance_id=instance,expected_generation=1,idempotency_key=uuid4().hex,
        conversation_id=conv,evidence_turn_id=source.turn_id,evidence_quote=text,
        task_id=uuid4(),goal_id=goal,expected_goal_version=1,title="Text statistics",
        action_description="Return the approved text statistics",
        completion_criterion=criterion.render(),
        evidence_requirement="Claim-fenced registered result and exact criterion check",
        executor="AGENT",capability=SLOW_TOOL,
    )
    call(dsn,create_task,actor(user),approve_task(dsn,user,instance,task))
    run=start_command(dsn,user,instance,conv,template,task=task.task_id)
    call(dsn,start_procedure_run,actor(user),run)
    return user,instance,conv,goal,task.task_id,run.run_id,criterion


def qualify(dsn,user,instance,task,operation,criterion):
    from persona_agent.task_outcome import read_agent_task_outcome
    from persona_agent.task_outcome_contracts import ReadAgentTaskOutcome
    return call(dsn,read_agent_task_outcome,
        TrustedPlatformActor(user_id=user,source_id="task.outcome_verification.v1"),
        ReadAgentTaskOutcome(instance_id=instance,task_id=task,
                             operation_id=operation,criterion=criterion))


def test_task_criterion_is_qualified_only_after_fenced_reconciliation(dsn):
    from persona_agent.goal_state import list_goals
    from persona_agent.task_outcome import read_agent_task_outcome
    from persona_agent.task_outcome_contracts import ReadAgentTaskOutcome
    user,instance,conv,goal,task,run,criterion=qualified_staged(dsn)
    cmd=authorization(dsn,user,instance,conv,run)
    call(dsn,schedule_agent_step,actor(user),cmd)
    assert qualify(dsn,user,instance,task,cmd.operation_id,criterion).reason=="OPERATION_NOT_COMPLETED"
    lease=call(dsn,run_one_agent_step,worker_id="task-criterion")
    assert lease.operation_id==cmd.operation_id
    assert qualify(dsn,user,instance,task,cmd.operation_id,criterion).reason=="RESULT_NOT_RECONCILED"
    accepted=call(dsn,reconcile_agent_step,platform(user),cmd.operation_id)
    assert accepted.resolution=="VERIFIED"
    assessment=qualify(dsn,user,instance,task,cmd.operation_id,criterion)
    assert assessment.disposition=="MATCHED"
    assert assessment.proof.step_event_id==accepted.step_event_id
    assert assessment.proof.claim_generation==lease.claim_generation
    assert assessment.proof.prerequisites==()
    assert not assessment.task_completion_changed and not assessment.dispatch_authorized
    wrong=criterion.model_copy(update={"max_words":6})
    assert qualify(dsn,user,instance,task,cmd.operation_id,wrong).reason=="UNSUPPORTED_CRITERION"
    state=call(dsn,read_procedure_run,actor(user),instance,run)
    run_status(dsn,user,instance,conv,run,state.version,"FINISH")
    assert qualify(dsn,user,instance,task,cmd.operation_id,criterion).disposition=="MATCHED"
    assert call(dsn,list_tasks,actor(user),instance,goal)[0].status=="PLANNED"
    assert call(dsn,list_goals,actor(user),instance)[0].status=="ACTIVE"
    request=ReadAgentTaskOutcome(instance_id=instance,task_id=task,
                                 operation_id=cmd.operation_id,criterion=criterion)
    with pytest.raises(PermissionDenied):
        call(dsn,read_agent_task_outcome,actor(user),request)
    with pytest.raises(PermissionDenied):
        call(dsn,read_agent_task_outcome,platform(user),request)
    with pytest.raises(PermissionDenied):
        qualify(dsn,uuid4(),instance,task,cmd.operation_id,criterion)
    with pytest.raises(PermissionDenied):
        qualify(dsn,user,instance,uuid4(),cmd.operation_id,criterion)


@pytest.mark.parametrize("case",["OTHER_INPUT","OTHER_LIMIT","WRONG_OUTPUT","FREE_TEXT"])
def test_operation_success_is_not_proof_of_arbitrary_task_criteria(dsn,case):
    from persona_agent.task_outcome_contracts import TextStatisticsCriterion
    if case=="FREE_TEXT":
        user,instance,conv,goal,task,run=staged(dsn)
        criterion=TextStatisticsCriterion(input_text=agent_method().steps[0].instruction,max_words=5)
    else:
        user,instance,conv,goal,task,run,criterion=qualified_staged(
            dsn,input_text="A different approved text" if case=="OTHER_INPUT" else None,
            max_words=6 if case=="OTHER_LIMIT" else 5,
        )
    cmd=authorization(dsn,user,instance,conv,run)
    call(dsn,schedule_agent_step,actor(user),cmd)
    if case=="WRONG_OUTPUT":
        lease=call(dsn,run_one_agent_step,worker_id="task-mismatch",
                   executor=lambda *_:"Incorrect but nonempty registered result")
    else:
        lease=call(dsn,run_one_agent_step,worker_id="task-mismatch")
    assert lease.operation_id==cmd.operation_id
    assert call(dsn,reconcile_agent_step,platform(user),cmd.operation_id).resolution=="VERIFIED"
    observed=qualify(dsn,user,instance,task,cmd.operation_id,criterion)
    expected={
        "OTHER_INPUT":("UNKNOWN","INPUT_NOT_APPROVED"),
        "OTHER_LIMIT":("UNKNOWN","INPUT_NOT_APPROVED"),
        "FREE_TEXT":("UNKNOWN","UNSUPPORTED_CRITERION"),
        "WRONG_OUTPUT":("MISMATCH","OUTPUT_MISMATCH"),
    }[case]
    assert (observed.disposition,observed.reason)==expected
    assert (observed.proof is not None)==(case=="WRONG_OUTPUT")
    assert call(dsn,list_tasks,actor(user),instance,goal)[0].status=="PLANNED"


@pytest.mark.parametrize("revocation",["MEMORY","STEP"])
def test_task_qualification_rechecks_corrected_evidence(dsn,revocation):
    from workflow_evidence_helpers import link_memory,invalidate
    from test_phase3_runs import correction
    from persona_agent.procedure_run_state import correct_procedure_step
    user,instance,conv,goal,task,run,criterion=qualified_staged(dsn)
    cmd=authorization(dsn,user,instance,conv,run)
    saved=link_memory(dsn,user,instance,conv,cmd.evidence_turn_id) if revocation=="MEMORY" else None
    call(dsn,schedule_agent_step,actor(user),cmd)
    lease=call(dsn,run_one_agent_step,worker_id="task-correction")
    assert lease.operation_id==cmd.operation_id
    assert call(dsn,reconcile_agent_step,platform(user),cmd.operation_id).resolution=="VERIFIED"
    assert qualify(dsn,user,instance,task,cmd.operation_id,criterion).disposition=="MATCHED"
    assert call(dsn,read_procedure_run,actor(user),instance,run).steps[0].independently_verified
    if revocation=="MEMORY":
        invalidate(dsn,user,instance,saved)
    else:
        state=call(dsn,read_procedure_run,actor(user),instance,run)
        step=state.steps[0]
        fix=correction(dsn,user,instance,conv,run,state.version,step.step_id,step.version,
                       step.last_step_event_id)
        call(dsn,correct_procedure_step,actor(user),fix)
    read=qualify(dsn,user,instance,task,cmd.operation_id,criterion)
    assert read.disposition=="UNKNOWN" and read.proof is None
    step=call(dsn,read_procedure_run,actor(user),instance,run).steps[0]
    assert not step.independently_verified
    assert step.status==("VERIFIED" if revocation=="MEMORY" else "NEEDS_REVIEW")
    assert operation_row(dsn,cmd.operation_id)[0]=="COMPLETED"


def test_task_qualification_does_not_reuse_reconfirmed_prerequisite(dsn):
    from test_phase3_tasks import edge,report_done,confirm_done,correction_command
    from persona_agent.task_state import correct_task_outcome
    user,instance,conv,goal,task,run,criterion=qualified_staged(dsn)
    prereq,_,_=make_task(dsn,user,instance,conv,goal,2,title="Prerequisite")
    linked=edge(dsn,user,instance,conv,task,prereq,3)
    report=report_done(dsn,user,instance,conv,prereq,1)
    confirmed=confirm_done(dsn,user,instance,conv,prereq,report.version,report.report_id)
    cmd=authorization(dsn,user,instance,conv,run,task_version=linked.version)
    call(dsn,schedule_agent_step,actor(user),cmd)
    lease=call(dsn,run_one_agent_step,worker_id="task-dependency")
    assert lease.operation_id==cmd.operation_id
    assert call(dsn,reconcile_agent_step,platform(user),cmd.operation_id).resolution=="VERIFIED"
    matched=qualify(dsn,user,instance,task,cmd.operation_id,criterion)
    assert matched.disposition=="MATCHED"
    assert matched.proof.prerequisites[0].confirmation_id==confirmed.confirmation_id
    corrected=call(dsn,correct_task_outcome,actor(user),correction_command(
        dsn,user,instance,conv,prereq,confirmed.version,confirmation_id=confirmed.confirmation_id))
    assert qualify(dsn,user,instance,task,cmd.operation_id,criterion).reason=="PREREQUISITES_CHANGED"
    fresh=report_done(dsn,user,instance,conv,prereq,corrected.version)
    replacement=confirm_done(dsn,user,instance,conv,prereq,fresh.version,fresh.report_id)
    assert replacement.confirmation_id!=confirmed.confirmation_id
    assert qualify(dsn,user,instance,task,cmd.operation_id,criterion).reason=="PREREQUISITES_CHANGED"

# P3-F1.2b: explicit owner acceptance, mixed immutable evidence identities.
def accept_command(instance,task,operation,criterion,version=1):
    from persona_agent.task_outcome_contracts import AcceptAgentTaskOutcome
    return AcceptAgentTaskOutcome(instance_id=instance,task_id=task,operation_id=operation,
        criterion=criterion,expected_task_version=version,expected_generation=1,
        idempotency_key=uuid4().hex)


def accept_task(dsn,user,command):
    from persona_agent.task_completion import accept_agent_task_outcome
    return call(dsn,accept_agent_task_outcome,
        TrustedPlatformActor(user_id=user,source_id="task.outcome_verification.v1"),command)


def completed_candidate(dsn,*,wrong=False,exact_goal=False):
    user,instance,conv,goal,task,run,criterion=qualified_staged(dsn,exact_goal=exact_goal)
    cmd=authorization(dsn,user,instance,conv,run)
    call(dsn,schedule_agent_step,actor(user),cmd)
    kwargs={"executor":lambda *_:"Not the registered deterministic output"} if wrong else {}
    lease=call(dsn,run_one_agent_step,worker_id="task-owner-accept",**kwargs)
    assert lease.operation_id==cmd.operation_id
    assert call(dsn,reconcile_agent_step,platform(user),cmd.operation_id).resolution=="VERIFIED"
    return user,instance,conv,goal,task,run,accept_command(instance,task,cmd.operation_id,criterion)


def test_durable_agent_completion_and_user_dependency_pins(dsn):
    from persona_agent.goal_state import list_goals
    from persona_agent.task_completion import accept_agent_task_outcome
    from persona_agent.task_state import reopen_verified_agent_task
    from persona_agent.task_contracts import ReopenVerifiedAgentTaskCommand
    from test_phase3_tasks import edge,report_done,confirm_done
    user,instance,conv,goal,task,run,command=completed_candidate(dsn)
    assert call(dsn,list_tasks,actor(user),instance,goal)[0].status=="PLANNED"
    with pytest.raises(PermissionDenied):
        call(dsn,accept_agent_task_outcome,actor(user),command)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(lambda _:accept_task(dsn,user,command),range(2)))
    assert results[0].completion_id==results[1].completion_id
    assert sum(r.replayed for r in results)==1
    completed=results[0]
    view=call(dsn,list_tasks,actor(user),instance,goal)[0]
    assert view.status=="AGENT_VERIFIED" and view.effective_completion
    assert view.independently_verified and view.completion_id==completed.completion_id
    assert not view.actionable and not view.dispatch_authorized
    assert call(dsn,list_goals,actor(user),instance)[0].status=="ACTIVE"
    with pytest.raises(VersionConflict):
        accept_task(dsn,user,command.model_copy(update={"idempotency_key":uuid4().hex}))

    downstream,_,_=make_task(dsn,user,instance,conv,goal,2)
    linked=edge(dsn,user,instance,conv,downstream,task,3)
    report=report_done(dsn,user,instance,conv,downstream,linked.version)
    confirmed=confirm_done(dsn,user,instance,conv,downstream,report.version,report.report_id)
    views={v.task_id:v for v in call(dsn,list_tasks,actor(user),instance,goal)}
    assert views[downstream].effective_completion and not views[downstream].independently_verified
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute(
            """SELECT prerequisite_confirmation_id FROM task_confirmation_prerequisites
               WHERE confirmation_id=%s""",(confirmed.confirmation_id,)
        ).fetchone()==(completed.completion_id,)
        assert conn.execute(
            "SELECT kind FROM task_completion_identities WHERE completion_id=%s",
            (confirmed.confirmation_id,)
        ).fetchone()==("USER_CONFIRMED",)
        template=conn.execute("SELECT template_id FROM procedure_runs WHERE run_id=%s",(run,)).fetchone()[0]

    text="The result needs a fresh verified execution."
    source=turn(dsn,user,instance,conv,text)
    reopen=ReopenVerifiedAgentTaskCommand(instance_id=instance,expected_generation=1,
        idempotency_key=uuid4().hex,conversation_id=conv,evidence_turn_id=source.turn_id,
        evidence_quote=text,task_id=task,expected_task_version=completed.version,
        completion_id=completed.completion_id,reason=text)
    reopened=call(dsn,reopen_verified_agent_task,actor(user),approve_task(dsn,user,instance,reopen))
    views={v.task_id:v for v in call(dsn,list_tasks,actor(user),instance,goal)}
    assert views[task].status=="PLANNED" and not views[task].effective_completion
    assert views[downstream].needs_reassessment and not views[downstream].effective_completion
    with pytest.raises(VersionConflict):
        accept_task(dsn,user,command.model_copy(update={
            "idempotency_key":uuid4().hex,"expected_task_version":reopened.version}))
    fresh_run=start_command(dsn,user,instance,conv,template,task=task)
    call(dsn,start_procedure_run,actor(user),fresh_run)
    fresh=authorization(dsn,user,instance,conv,fresh_run.run_id,task_version=reopened.version)
    call(dsn,schedule_agent_step,actor(user),fresh)
    lease=call(dsn,run_one_agent_step,worker_id="task-owner-replacement")
    assert lease.operation_id==fresh.operation_id
    assert call(dsn,reconcile_agent_step,platform(user),fresh.operation_id).resolution=="VERIFIED"
    replacement=accept_task(dsn,user,accept_command(instance,task,fresh.operation_id,
        command.criterion,reopened.version))
    assert replacement.completion_id!=completed.completion_id
    views={v.task_id:v for v in call(dsn,list_tasks,actor(user),instance,goal)}
    assert views[task].effective_completion
    assert not views[downstream].effective_completion
    assert views[downstream].status=="USER_CONFIRMED"
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT count(*) FROM task_agent_completions WHERE task_id=%s",
                            (task,)).fetchone()==(2,)
        assert conn.execute("SELECT count(*) FROM task_agent_completion_reopenings WHERE task_id=%s",
                            (task,)).fetchone()==(1,)


def test_unqualified_operation_cannot_commit_task_completion(dsn):
    user,instance,conv,goal,task,run,command=completed_candidate(dsn,wrong=True)
    with pytest.raises(VersionConflict,match="OUTPUT_MISMATCH"):
        accept_task(dsn,user,command)
    assert call(dsn,list_tasks,actor(user),instance,goal)[0].status=="PLANNED"
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT count(*) FROM task_agent_completions WHERE task_id=%s",
                            (task,)).fetchone()==(0,)


@pytest.mark.parametrize("revocation",["STEP","MEMORY","CANCEL"])
def test_durable_agent_completion_effective_evidence_can_be_revoked(dsn,revocation):
    from workflow_evidence_helpers import link_memory,invalidate
    from test_phase3_runs import correction
    from persona_agent.procedure_run_state import correct_procedure_step
    user,instance,conv,goal,task,run,command=completed_candidate(dsn)
    if revocation=="MEMORY":
        with psycopg.connect(dsn,autocommit=True) as conn:
            turn_id=conn.execute(
                """SELECT source_turn_id FROM procedure_agent_operation_authorizations
                   WHERE operation_id=%s""",(command.operation_id,)
            ).fetchone()[0]
        saved=link_memory(dsn,user,instance,conv,turn_id)
    completed=accept_task(dsn,user,command)
    state=call(dsn,read_procedure_run,actor(user),instance,run)
    if revocation=="STEP":
        step=state.steps[0]
        fix=correction(dsn,user,instance,conv,run,state.version,step.step_id,step.version,
                       step.last_step_event_id)
        call(dsn,correct_procedure_step,actor(user),fix)
    elif revocation=="MEMORY":
        invalidate(dsn,user,instance,saved)
    else:
        run_status(dsn,user,instance,conv,run,state.version,"CANCEL")
    view=call(dsn,list_tasks,actor(user),instance,goal)[0]
    assert view.status=="AGENT_VERIFIED" and view.completion_id==completed.completion_id
    assert view.needs_reassessment and not view.effective_completion
    assert not view.independently_verified and not view.actionable
    assert operation_row(dsn,command.operation_id)[0]=="COMPLETED"

def test_agent_completion_pins_mixed_prerequisites_and_revokes_transitively(dsn):
    from persona_agent.task_contracts import CreateTaskCommand
    from persona_agent.task_state import create_task,correct_task_outcome
    from test_phase3_tasks import edge,report_done,confirm_done,correction_command
    user,instance,conv,goal,task,run,command=completed_candidate(dsn)
    first=accept_task(dsn,user,command)
    with psycopg.connect(dsn,autocommit=True) as conn:
        template=conn.execute("SELECT template_id FROM procedure_runs WHERE run_id=%s",(run,)).fetchone()[0]
    user_task,_,_=make_task(dsn,user,instance,conv,goal,2)
    report=report_done(dsn,user,instance,conv,user_task,1)
    confirmed=confirm_done(dsn,user,instance,conv,user_task,report.version,report.report_id)
    source=turn(dsn,user,instance,conv,"Create the next exact text analysis task.")
    next_task=CreateTaskCommand(
        instance_id=instance,expected_generation=1,idempotency_key=uuid4().hex,
        conversation_id=conv,evidence_turn_id=source.turn_id,
        evidence_quote="Create the next exact text analysis task.",
        task_id=uuid4(),goal_id=goal,expected_goal_version=3,title="Second text statistics task",
        action_description="Return approved text statistics",
        completion_criterion=command.criterion.render(),
        evidence_requirement="Claim-fenced registered result and exact criterion check",
        executor="AGENT",capability=SLOW_TOOL,
    )
    call(dsn,create_task,actor(user),approve_task(dsn,user,instance,next_task))
    edge(dsn,user,instance,conv,next_task.task_id,task,4)
    linked=edge(dsn,user,instance,conv,next_task.task_id,user_task,5)
    next_run=start_command(dsn,user,instance,conv,template,task=next_task.task_id)
    call(dsn,start_procedure_run,actor(user),next_run)
    next_op=authorization(dsn,user,instance,conv,next_run.run_id,task_version=linked.version)
    call(dsn,schedule_agent_step,actor(user),next_op)
    lease=call(dsn,run_one_agent_step,worker_id="mixed-agent-prerequisites")
    assert lease.operation_id==next_op.operation_id
    assert call(dsn,reconcile_agent_step,platform(user),next_op.operation_id).resolution=="VERIFIED"
    second=accept_task(dsn,user,accept_command(instance,next_task.task_id,next_op.operation_id,
                                               command.criterion,linked.version))
    dependent,_,_=make_task(dsn,user,instance,conv,goal,6)
    edge(dsn,user,instance,conv,dependent,next_task.task_id,7)
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert dict(conn.execute(
            """SELECT prerequisite_task_id,prerequisite_confirmation_id
               FROM task_confirmation_prerequisites WHERE confirmation_id=%s""",
            (second.completion_id,)).fetchall())=={
                task:first.completion_id,user_task:confirmed.confirmation_id}
    before={v.task_id:v for v in call(dsn,list_tasks,actor(user),instance,goal)}
    assert before[dependent].actionable and before[next_task.task_id].effective_completion
    corrected=call(dsn,correct_task_outcome,actor(user),correction_command(
        dsn,user,instance,conv,user_task,confirmed.version,confirmation_id=confirmed.confirmation_id))
    after={v.task_id:v for v in call(dsn,list_tasks,actor(user),instance,goal)}
    assert after[task].effective_completion
    assert after[next_task.task_id].status=="AGENT_VERIFIED"
    assert not after[next_task.task_id].effective_completion
    assert not after[dependent].actionable
    report=report_done(dsn,user,instance,conv,user_task,corrected.version)
    confirm_done(dsn,user,instance,conv,user_task,report.version,report.report_id)
    after={v.task_id:v for v in call(dsn,list_tasks,actor(user),instance,goal)}
    assert not after[next_task.task_id].effective_completion and not after[dependent].actionable


def test_task_acceptance_revalidates_memory_after_qualification(dsn,monkeypatch):
    import persona_agent.task_completion as owner
    from workflow_evidence_helpers import link_memory,invalidate
    user,instance,conv,goal,task,run,command=completed_candidate(dsn)
    with psycopg.connect(dsn,autocommit=True) as conn:
        source=conn.execute(
            """SELECT source_turn_id FROM procedure_agent_operation_authorizations
               WHERE operation_id=%s""",(command.operation_id,)).fetchone()[0]
    saved=link_memory(dsn,user,instance,conv,source)
    original=owner.read_agent_task_outcome
    def changed_after_read(*args,**kwargs):
        assessment=original(*args,**kwargs)
        assert assessment.disposition=="MATCHED"
        invalidate(dsn,user,instance,saved)
        return assessment
    monkeypatch.setattr(owner,"read_agent_task_outcome",changed_after_read)
    with pytest.raises(VersionConflict,match="evidence revision changed"):
        accept_task(dsn,user,command)
    assert call(dsn,list_tasks,actor(user),instance,goal)[0].status=="PLANNED"
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT count(*) FROM task_agent_completions WHERE task_id=%s",
                            (task,)).fetchone()==(0,)
        assert conn.execute(
            """SELECT count(*) FROM command_receipts
               WHERE instance_id=%s AND idempotency_key=%s
                 AND command_type='goal.task.agent_completion.accept.v1'""",
            (instance,command.idempotency_key)).fetchone()==(0,)

@pytest.mark.parametrize("exact_goal",[False,True])
def test_goal_independent_assessment_requires_own_approved_criterion(dsn,exact_goal):
    from persona_agent.goal_contracts import GoalAgentCompletionPin,ReadGoalOutcome
    from persona_agent.goal_outcome import read_goal_outcome,review_goal_outcome
    from test_phase3_goals import outcome_review,outcome_window,authorize
    from persona_agent.goal_state import list_goals
    from test_phase3_runs import correction
    from persona_agent.procedure_run_state import correct_procedure_step
    user,instance,conv,goal,task,run,command=completed_candidate(dsn,exact_goal=exact_goal)
    completed=accept_task(dsn,user,command)
    version=call(dsn,list_goals,actor(user),instance)[0].version
    window=outcome_window(dsn,goal)
    pin=GoalAgentCompletionPin(task_id=task,completion_id=completed.completion_id)
    read=ReadGoalOutcome(instance_id=instance,goal_id=goal,window=window)
    review=outcome_review(dsn,user,instance,conv,goal,version,window,
        basis="VERIFIED_AGENT_TASK",agent_completion=pin,report_ids=())
    approved=authorize(dsn,user,instance,review)
    assert call(dsn,read_goal_outcome,actor(user),read).disposition=="UNKNOWN"
    if not exact_goal:
        with pytest.raises(VersionConflict):
            call(dsn,review_goal_outcome,actor(user),approved)
        assert call(dsn,read_goal_outcome,actor(user),read).state=="NO_ASSESSMENT"
        return
    accepted=call(dsn,review_goal_outcome,actor(user),approved)
    view=call(dsn,read_goal_outcome,actor(user),read)
    assert view.disposition=="MET" and view.epistemic_status=="INDEPENDENTLY_VERIFIED"
    assert view.agent_completion==pin and view.assessment_id==accepted.entity_id
    assert view.goal_status=="ACTIVE" and not view.goal_completion_changed
    state=call(dsn,read_procedure_run,actor(user),instance,run)
    step=state.steps[0]
    fix=correction(dsn,user,instance,conv,run,state.version,step.step_id,step.version,
                   step.last_step_event_id)
    call(dsn,correct_procedure_step,actor(user),fix)
    stale=call(dsn,read_goal_outcome,actor(user),read)
    assert stale.state=="REQUIRES_REASSESSMENT" and stale.disposition=="UNKNOWN"
    assert stale.recorded_disposition=="MET" and stale.agent_completion is None
    assert call(dsn,list_goals,actor(user),instance)[0].status=="ACTIVE"

def test_independently_achieved_goal_requires_finished_run_and_reopening(dsn):
    from persona_agent.goal_lifecycle import declare_one_time_goal,close_achieved_goal,read_goal_lifecycle,reopen_achieved_goal
    from persona_agent.goal_outcome import review_goal_outcome
    from persona_agent.goal_contracts import GoalAgentCompletionPin
    from test_phase3_goals import outcome_review,outcome_window,lifecycle_command,authorize
    from persona_agent.goal_state import list_goals
    from test_phase3_runs import correction
    from persona_agent.procedure_run_state import correct_procedure_step
    user,instance,conv,goal,task,run,command=completed_candidate(dsn,exact_goal=True)
    completion=accept_task(dsn,user,command)
    version=call(dsn,list_goals,actor(user),instance)[0].version
    declare=lifecycle_command(dsn,user,instance,conv,goal,version,"declare")
    declared=call(dsn,declare_one_time_goal,actor(user),authorize(dsn,user,instance,declare))
    assessment=outcome_review(dsn,user,instance,conv,goal,declared.goal_version,outcome_window(dsn,goal),
        basis="VERIFIED_AGENT_TASK",agent_completion=GoalAgentCompletionPin(
            task_id=task,completion_id=completion.completion_id),report_ids=())
    reviewed=call(dsn,review_goal_outcome,actor(user),authorize(dsn,user,instance,assessment))
    close=lifecycle_command(dsn,user,instance,conv,goal,reviewed.goal_version,"close",
                             assessment_id=reviewed.entity_id)
    with pytest.raises(VersionConflict,match="outstanding Procedure"):
        call(dsn,close_achieved_goal,actor(user),authorize(dsn,user,instance,close))
    state=call(dsn,read_procedure_run,actor(user),instance,run)
    run_status(dsn,user,instance,conv,run,state.version,"FINISH")
    closed=call(dsn,close_achieved_goal,actor(user),authorize(dsn,user,instance,close))
    effective=call(dsn,read_goal_lifecycle,actor(user),instance,goal)
    assert effective.effective_achievement and effective.epistemic_status=="INDEPENDENTLY_VERIFIED"
    state=call(dsn,read_procedure_run,actor(user),instance,run)
    step=state.steps[0]
    fix=correction(dsn,user,instance,conv,run,state.version,step.step_id,step.version,
                   step.last_step_event_id)
    call(dsn,correct_procedure_step,actor(user),fix)
    stale=call(dsn,read_goal_lifecycle,actor(user),instance,goal)
    assert stale.status=="ACHIEVED" and stale.needs_reassessment
    assert not stale.effective_achievement
    assert not call(dsn,list_tasks,actor(user),instance,goal)[0].actionable
    reopen=lifecycle_command(dsn,user,instance,conv,goal,closed.goal_version,"reopen",
                            closure_id=closed.entity_id,reason="The verified procedure evidence needs reassessment.")
    call(dsn,reopen_achieved_goal,actor(user),authorize(dsn,user,instance,reopen))
    assert call(dsn,read_goal_lifecycle,actor(user),instance,goal).status=="ACTIVE"
    assert operation_row(dsn,command.operation_id)[0]=="COMPLETED"



# P3-F2.3b.2c: use actual Goal lifecycle/relationship commands, not SQL
# status mutations, to exercise the same authority and provenance paths.
def _goal_dependency_agent_job(dsn,*,child=False,variant_binding=False):
    from test_goal_dependency_readiness import create_root,version
    from test_goal_dependency_run_gates import private_variant
    user,_,instance,conv,template=published(dsn,defined=agent_method())
    configured_pool(dsn)
    root=create_root(dsn,user,instance,conv,"analyze local input")
    goal=(create_root(dsn,user,instance,conv,"count local input",
                      parent=root,parent_version=1) if child else root)
    task,_,_=make_task(dsn,user,instance,conv,goal,version(dsn,user,instance,goal),
                      executor="AGENT",capability=SLOW_TOOL)
    binding=root
    if variant_binding:
        binding=create_root(dsn,user,instance,conv,"variant outcome")
        variant=private_variant(dsn,user,instance,conv,template,binding)
        start=start_command(dsn,user,instance,conv,template,task=task,
                            variant=variant,revision=1)
    else:
        start=start_command(dsn,user,instance,conv,template,task=task)
    call(dsn,start_procedure_run,actor(user),start)
    cmd=authorization(dsn,user,instance,conv,start.run_id)
    call(dsn,schedule_agent_step,actor(user),cmd)
    return user,instance,conv,root,binding,goal,task,start.run_id,cmd


def _claim_dependency_job(dsn,worker="dependency-claim",scan_limit=1):
    return call(dsn,claim_operation,worker_id=worker,capabilities=(SLOW_TOOL,),
                operation_types=(PROCEDURE_AGENT_OPERATION,),scan_limit=scan_limit)


def _cancel_dependency_claim(dsn,user,lease):
    # The fixture database is session scoped. Release real claims rather
    # than carrying resource reservations into subsequent test modules.
    version=operation_row(dsn,lease.operation_id)[5]
    assert call(dsn,cancel_operation,actor(user),CancelOperationCommand(
        operation_id=lease.operation_id,expected_version=version,
        idempotency_key=uuid4().hex,
    )).value=="CANCEL_REQUESTED"
    call(dsn,acknowledge_cancel,lease)


@pytest.mark.parametrize("binding_kind",["root","child","variant"])
def test_goal_dependency_blocks_claim_without_attempt_and_recovers(dsn,binding_kind):
    from test_goal_dependency_readiness import create_root,achieved
    from test_goal_relationships import change
    user,instance,conv,root,binding,goal,task,run,cmd=_goal_dependency_agent_job(
        dsn,child=binding_kind=="child",variant_binding=binding_kind=="variant")
    prerequisite=create_root(dsn,user,instance,conv,"prepare input")
    change(dsn,user,instance,binding,prerequisite)
    before=operation_row(dsn,cmd.operation_id)
    assert _claim_dependency_job(dsn) is None
    assert operation_row(dsn,cmd.operation_id)==before
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute(
            "SELECT attempt_count FROM operations WHERE operation_id=%s",
            (cmd.operation_id,)).fetchone()==(0,)
        assert conn.execute(
            "SELECT count(*) FROM operation_resource_reservations WHERE operation_id=%s",
            (cmd.operation_id,)).fetchone()==(0,)
        assert conn.execute(
            "SELECT count(*) FROM operation_concurrency_locks WHERE operation_id=%s",
            (cmd.operation_id,)).fetchone()==(0,)
    achieved(dsn,user,instance,conv,prerequisite)
    lease=call(dsn,run_one_agent_step,worker_id="dependency-restored")
    assert lease.operation_id==cmd.operation_id and lease.attempt_count==1
    assert operation_row(dsn,cmd.operation_id)[0]=="COMPLETED"


def test_transitive_goal_dependency_does_not_hide_unrelated_work(dsn):
    from test_goal_dependency_readiness import create_root,achieved
    from test_goal_relationships import change
    from test_goal_dependency_run_gates import reopen_prerequisite
    user,instance,conv,root,_,goal,task,run,cmd=_goal_dependency_agent_job(dsn,child=True)
    middle=create_root(dsn,user,instance,conv,"prepare intermediate input")
    leaf=create_root(dsn,user,instance,conv,"prepare source input")
    change(dsn,user,instance,root,middle)
    change(dsn,user,instance,middle,leaf)
    _,_,closed=achieved(dsn,user,instance,conv,leaf)
    achieved(dsn,user,instance,conv,middle)
    reopen_prerequisite(dsn,user,instance,leaf,closed.entity_id)
    before=operation_row(dsn,cmd.operation_id)
    other,other_instance,other_conv,_,_,other_run=staged(dsn,configured=False)
    other_cmd=authorization(dsn,other,other_instance,other_conv,other_run)
    call(dsn,schedule_agent_step,actor(other),other_cmd)
    lease=_claim_dependency_job(dsn)
    assert lease.operation_id==other_cmd.operation_id
    _cancel_dependency_claim(dsn,other,lease)
    assert operation_row(dsn,cmd.operation_id)==before
    assert _claim_dependency_job(dsn,worker="blocked-only") is None
    # Retire the blocking link via the normal authenticated command.
    change(dsn,user,instance,middle,leaf,action="REMOVE",revision=1)
    lease=_claim_dependency_job(dsn,worker="transitive-restored")
    assert lease.operation_id==cmd.operation_id and lease.attempt_count==1
    _cancel_dependency_claim(dsn,user,lease)


@pytest.mark.parametrize("revocation",["reopen","withdraw"])
def test_goal_prerequisite_revoked_between_claim_and_dispatch(dsn,monkeypatch,revocation):
    from test_goal_dependency_readiness import create_root,achieved
    from test_goal_relationships import change
    from test_goal_dependency_run_gates import reopen_prerequisite
    from workflow_evidence_helpers import link_memory,invalidate
    user,instance,conv,root,_,goal,task,run,cmd=_goal_dependency_agent_job(dsn,child=True)
    prerequisite=create_root(dsn,user,instance,conv,"prepare input")
    change(dsn,user,instance,root,prerequisite)
    report,_,closed=achieved(dsn,user,instance,conv,prerequisite)
    saved=(link_memory(dsn,user,instance,conv,report.evidence_turn_id)
           if revocation=="withdraw" else None)
    original_claim=agent_state.claim_operation
    def claim_then_revoke(connection,**kwargs):
        lease=original_claim(connection,**kwargs)
        assert lease.operation_id==cmd.operation_id
        if revocation=="reopen":
            reopen_prerequisite(dsn,user,instance,prerequisite,closed.entity_id)
        else:
            invalidate(dsn,user,instance,saved,"EXPIRE")
        return lease
    monkeypatch.setattr(agent_state,"claim_operation",claim_then_revoke)
    invoked=[]
    def executor(*args):
        invoked.append(args)
        return "Text analysis: must not execute."
    lease=call(dsn,run_one_agent_step,worker_id="dependency-revoked",executor=executor)
    assert lease.operation_id==cmd.operation_id and not invoked
    assert operation_row(dsn,cmd.operation_id)[0]=="RUNNING"
    assert call(dsn,read_procedure_run,actor(user),instance,run).steps[0].status=="NOT_STARTED"
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute(
            "SELECT count(*) FROM procedure_agent_operation_results WHERE operation_id=%s",
            (cmd.operation_id,)).fetchone()==(0,)
        reason=("PREREQUISITE_UNFINISHED" if revocation=="reopen"
                else "PREREQUISITE_REASSESSMENT")
        with pytest.raises(VersionConflict,match=reason):
            with conn.transaction():
                with conn.cursor(row_factory=dict_row) as cur:
                    _read_authorized_execution(cur,lease)
    # Existing claim recovery is unchanged; retirement permits revalidation
    # of this still-current lease, not a fresh grant or automatic invocation.
    change(dsn,user,instance,root,prerequisite,action="REMOVE",revision=1)
    with psycopg.connect(dsn,autocommit=True) as conn:
        with conn.transaction():
            with conn.cursor(row_factory=dict_row) as cur:
                instruction,max_words=_read_authorized_execution(cur,lease)
                assert instruction and max_words==5
    _cancel_dependency_claim(dsn,user,lease)


def test_goal_dependency_reopened_during_tool_preserves_historical_result(dsn):
    from test_goal_dependency_readiness import create_root,achieved
    from test_goal_relationships import change
    from test_goal_dependency_run_gates import reopen_prerequisite
    user,instance,conv,root,_,goal,task,run,cmd=_goal_dependency_agent_job(dsn)
    prerequisite=create_root(dsn,user,instance,conv,"prepare input")
    change(dsn,user,instance,root,prerequisite)
    _,_,closed=achieved(dsn,user,instance,conv,prerequisite)
    def executor(instruction,max_words):
        # The real tool call is outside the DB transaction. A later
        # dependency change is not proof this earlier invocation never ran.
        reopen_prerequisite(dsn,user,instance,prerequisite,closed.entity_id)
        return "Text analysis: the already invoked read-only tool returned."
    lease=call(dsn,run_one_agent_step,worker_id="dependency-historical",executor=executor)
    assert lease.operation_id==cmd.operation_id
    assert operation_row(dsn,cmd.operation_id)[:2]==("COMPLETED","CONFIRMED")
    accepted=call(dsn,reconcile_agent_step,platform(user),cmd.operation_id)
    assert accepted.resolution=="VERIFIED"
    assert call(dsn,read_procedure_run,actor(user),instance,run).steps[0].status=="VERIFIED"
    assert call(dsn,list_tasks,actor(user),instance,goal)[0].status=="PLANNED"


# P3-F3.2b: preference is applied at the actual contested P0 claim, not
# merely when a producer inserts the queue row.
def _retire_contested_pool_test_work(dsn):
    """Retire abandoned test attempts through P0's real release contracts.

    Tests share one database and no worker survives a finished test. Older
    tests deliberately leave some attempts RUNNING after a fenced result
    denial. The ordinary queue fixture cancels pending AGENT work only;
    those legitimate reservations must be settled before shrinking the pool.
    Do not reset counters, delete reservations, fake expiry or weaken P0.
    """
    with psycopg.connect(dsn,autocommit=True) as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """SELECT o.* FROM operations o
                   WHERE EXISTS (
                       SELECT 1 FROM operation_resource_reservations res
                       WHERE res.operation_id=o.operation_id AND res.resource_key=%s
                   ) OR (o.status IN ('QUEUED','RETRY_WAIT') AND EXISTS (
                       SELECT 1 FROM operation_resource_requests req
                       WHERE req.operation_id=o.operation_id AND req.resource_key=%s
                   ))
                   ORDER BY o.operation_id""",(RESOURCE_KEY,RESOURCE_KEY))
            rows=cur.fetchall()
    recovery_needed=False
    for row in rows:
        # All matching attempts are from completed test invocations. Never
        # simulate cooperative acknowledgement for an external effect.
        assert row["effect_class"] in ("NONE","READ_ONLY")
        assert row["effect_status"]!="DISPATCHED"
        assert row["status"] in (
            "QUEUED","RETRY_WAIT","RUNNING","CANCEL_REQUESTED","SUSPEND_REQUESTED")
        status=call(dsn,cancel_operation,actor(row["user_id"]),CancelOperationCommand(
            operation_id=row["operation_id"],expected_version=row["version"],
            idempotency_key=uuid4().hex))
        if status.value=="CANCEL_REQUESTED":
            lease=OperationLease(**{key:row[key] for key in OperationLease.model_fields})
            try:
                call(dsn,acknowledge_cancel,lease)
            except StaleOperation:
                # An expired attempt cannot acknowledge; the real recovery
                # path must release its claim instead.
                recovery_needed=True
        else:
            assert status.value=="CANCELLED"
    # Recover only after cancelling all snapshot rows: the global reaper
    # can also revise other expired rows, invalidating their snapshot CAS.
    if recovery_needed:
        call(dsn,reap_stale_operations,limit=1000)
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute(
            "SELECT count(*) FROM operation_resource_reservations WHERE resource_key=%s",
            (RESOURCE_KEY,)).fetchone()==(0,)
        pool=conn.execute(
            """SELECT active_units,active_non_p0_units FROM execution_resource_pools
               WHERE resource_key=%s""",(RESOURCE_KEY,)).fetchone()
        assert pool is None or pool==(0,0)


@pytest.fixture
def isolated_contested_pool(dsn):
    # Isolate only tests that intentionally shrink the shared read-only pool.
    # Also retire this test's unfinished peers/claims if an assertion fails,
    # so a failure cannot cascade into the next parametrized case.
    _retire_contested_pool_test_work(dsn)
    try:
        yield
    finally:
        _retire_contested_pool_test_work(dsn)
        configured_pool(dsn)


def _priority_pair(dsn,*,holder=False,task_preference=False,deadline=False):
    from test_goal_dependency_readiness import create_root,version
    from test_goal_arbitration import arbitration_command,record
    from datetime import timedelta
    user,instance,conv,goal_a,task_a,run_a=staged(dsn)
    with psycopg.connect(dsn,autocommit=True) as conn:
        template=conn.execute("SELECT template_id FROM procedure_runs WHERE run_id=%s",(run_a,)).fetchone()[0]
    goal_b=create_root(dsn,user,instance,conv,"another read-only analysis")
    task_b,_,_=make_task(dsn,user,instance,conv,goal_b,version(dsn,user,instance,goal_b),
                        executor="AGENT",capability=SLOW_TOOL)
    run_b=start_command(dsn,user,instance,conv,template,task=task_b)
    call(dsn,start_procedure_run,actor(user),run_b)
    if holder:
        goal_c=create_root(dsn,user,instance,conv,"independent in-flight analysis")
        task_c,_,_=make_task(dsn,user,instance,conv,goal_c,1,executor="AGENT",capability=SLOW_TOOL)
        run_c=start_command(dsn,user,instance,conv,template,task=task_c)
        call(dsn,start_procedure_run,actor(user),run_c)
        active=authorization(dsn,user,instance,conv,run_c.run_id)
        call(dsn,schedule_agent_step,actor(user),active)
    else:
        active=None
    rule=None
    task_version=1
    if task_preference:
        task_version=priority(dsn,user,instance,conv,task_b,1,"PREFER_OVER",other=task_a).version
    elif deadline:
        task_version=priority(dsn,user,instance,conv,task_b,1,"SET_DEADLINE",
            deadline=datetime.now(timezone.utc)+timedelta(days=1)).version
    first=authorization(dsn,user,instance,conv,run_a)
    second=authorization(dsn,user,instance,conv,run_b.run_id,task_version=task_version)
    # Force chronological queue order using the ordinary admission path.
    call(dsn,schedule_agent_step,actor(user),first)
    call(dsn,schedule_agent_step,actor(user),second)
    if not task_preference:
        rule=arbitration_command(dsn,user,instance,conv,goal_a,goal_b,
            decision="PREFER",preferred=goal_a if holder else goal_b)
        result=record(dsn,user,instance,rule)
    else:
        result=None
    return user,instance,conv,goal_a,goal_b,first,second,active,rule,result


def _claim_priority(dsn,worker="contested-priority"):
    return call(dsn,claim_operation,worker_id=worker,capabilities=(SLOW_TOOL,),
                operation_types=(PROCEDURE_AGENT_OPERATION,),scan_limit=1)


def _priority_pool(dsn,capacity=1,reserve=0):
    call(dsn,configure_resource_pool,RESOURCE_KEY,capacity_units=capacity,p0_reserved_units=reserve)


def _claim_event(dsn,operation):
    with psycopg.connect(dsn,autocommit=True) as conn:
        return conn.execute(
            """SELECT payload FROM events WHERE event_type='operation.claimed.v1'
               AND payload->>'operation_id'=%s ORDER BY stream_sequence DESC LIMIT 1""",
            (str(operation),)).fetchone()[0]


def _assert_unclaimed_priority(dsn,operation):
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute(
            "SELECT status,attempt_count,claim_generation FROM operations WHERE operation_id=%s",
            (operation,)).fetchone()==("QUEUED",0,0)
        for table in ("operation_resource_reservations","operation_concurrency_locks"):
            assert conn.execute("SELECT count(*) FROM "+table+" WHERE operation_id=%s",
                                (operation,)).fetchone()==(0,)


@pytest.mark.parametrize("capacity,reserve,expected",[(1,0,"B"),(2,1,"B"),(2,0,"A")])
def test_goal_preference_promotes_only_when_physical_or_non_p0_quota_contested(dsn,isolated_contested_pool,capacity,reserve,expected):
    user,instance,conv,a,b,first,second,_,_,rule=_priority_pair(dsn)
    _priority_pool(dsn,capacity,reserve)
    try:
        # Page size 1: the preferred peer lies beyond the current FIFO page.
        lease=_claim_priority(dsn)
        wanted=second.operation_id if expected=="B" else first.operation_id
        skipped=first.operation_id if expected=="B" else second.operation_id
        assert lease.operation_id==wanted and lease.attempt_count==1
        _assert_unclaimed_priority(dsn,skipped)
        proof=_claim_event(dsn,wanted).get("priority_arbitration")
        if expected=="B":
            assert proof==dict(kind="GOAL_RESOURCE_PREFERENCE",event_id=str(rule.event_id),
                arbitration_id=str(rule.entity_id),revision=1,
                displaced_operation_id=str(skipped),resource_key=RESOURCE_KEY)
        else:
            assert proof is None
        if capacity-reserve==1:
            assert _claim_priority(dsn,"capacity-exhausted") is None
        _cancel_dependency_claim(dsn,user,lease)
        # With no competing preferred peer, the other Goal is not suspended.
        next_lease=_claim_priority(dsn,"remaining-independent")
        assert next_lease.operation_id==skipped
        assert "priority_arbitration" not in _claim_event(dsn,skipped)
        _cancel_dependency_claim(dsn,user,next_lease)
    finally:
        _priority_pool(dsn,8)


def test_r09_priority_edit_during_actual_tool_changes_next_contested_admission(dsn,isolated_contested_pool):
    from test_goal_arbitration import arbitration_command,record
    user,instance,conv,a,b,first,second,holder,_,initial=_priority_pair(dsn,holder=True)
    _priority_pool(dsn)
    revisions=[]
    try:
        def change_during_tool(instruction,max_words):
            # Executor runs outside the claim transaction. A real user edit
            # while the unrelated operation is RUNNING must not cancel it.
            assert operation_row(dsn,holder.operation_id)[0]=="RUNNING"
            revised=record(dsn,user,instance,arbitration_command(dsn,user,instance,conv,a,b,
                decision="PREFER",preferred=b,revision=1))
            revisions.append(revised)
            assert operation_row(dsn,holder.operation_id)[0]=="RUNNING"
            assert _claim_priority(dsn,"while-resource-held") is None
            return agent_state.analyze_text(instruction,max_words)
        running=call(dsn,run_one_agent_step,worker_id="r09-in-flight",executor=change_during_tool)
        assert running.operation_id==holder.operation_id and len(revisions)==1
        assert operation_row(dsn,holder.operation_id)[0]=="COMPLETED"
        assert call(dsn,reconcile_agent_step,platform(user),holder.operation_id).resolution=="VERIFIED"
        _assert_unclaimed_priority(dsn,first.operation_id)
        _assert_unclaimed_priority(dsn,second.operation_id)
        next_lease=call(dsn,run_one_agent_step,worker_id="r09-next-slot")
        assert next_lease.operation_id==second.operation_id
        proof=_claim_event(dsn,second.operation_id)["priority_arbitration"]
        assert proof["event_id"]==str(revisions[0].event_id)
        assert proof["revision"]==2 and proof["displaced_operation_id"]==str(first.operation_id)
        assert call(dsn,reconcile_agent_step,platform(user),second.operation_id).resolution=="VERIFIED"
        remaining=call(dsn,run_one_agent_step,worker_id="r09-nonexclusive")
        assert remaining.operation_id==first.operation_id
        assert call(dsn,reconcile_agent_step,platform(user),first.operation_id).resolution=="VERIFIED"
        assert "priority_arbitration" not in _claim_event(dsn,first.operation_id)
    finally:
        _priority_pool(dsn,8)


@pytest.mark.parametrize("mode",["withdrawn","deadline","dependency","conflict"])
def test_stale_or_blocked_preferred_peer_never_withholds_fifo_work(dsn,isolated_contested_pool,mode):
    from test_goal_arbitration import arbitration_command,record
    from test_goal_dependency_readiness import create_root
    from test_goal_relationships import change
    from workflow_evidence_helpers import link_memory,invalidate
    user,instance,conv,a,b,first,second,_,rule,_=_priority_pair(dsn,deadline=mode=="deadline")
    if mode=="withdrawn":
        invalidate(dsn,user,instance,link_memory(dsn,user,instance,conv,rule.evidence_turn_id),"EXPIRE")
    elif mode=="dependency":
        prerequisite=create_root(dsn,user,instance,conv,"unfinished prerequisite")
        change(dsn,user,instance,b,prerequisite)
    elif mode=="conflict":
        record(dsn,user,instance,arbitration_command(dsn,user,instance,conv,a,b,
            kind="OUTCOME",decision="REVIEW_REQUIRED"))
    _priority_pool(dsn)
    try:
        lease=_claim_priority(dsn)
        assert lease.operation_id==first.operation_id and lease.attempt_count==1
        _assert_unclaimed_priority(dsn,second.operation_id)
        assert "priority_arbitration" not in _claim_event(dsn,first.operation_id)
        _cancel_dependency_claim(dsn,user,lease)
    finally:
        _priority_pool(dsn,8)


def test_preference_withdrawn_between_probe_and_promoted_claim_falls_back(dsn,isolated_contested_pool,monkeypatch):
    import persona_agent.operation_scheduler as scheduler
    from workflow_evidence_helpers import link_memory,invalidate
    user,instance,conv,a,b,first,second,_,rule,_=_priority_pair(dsn)
    saved=link_memory(dsn,user,instance,conv,rule.evidence_turn_id)
    original=scheduler.require_procedure_agent_gate
    observed=[]
    def revoke_before_preferred_gate(cur,op,**kwargs):
        if op["operation_id"]==second.operation_id:
            # The probe savepoint has been rolled back. No graph/Memory
            # locks or tentative resource reservations survive from A.
            invalidate(dsn,user,instance,saved,"EXPIRE")
            observed.append(op["operation_id"])
        return original(cur,op,**kwargs)
    monkeypatch.setattr(scheduler,"require_procedure_agent_gate",revoke_before_preferred_gate)
    _priority_pool(dsn)
    try:
        lease=_claim_priority(dsn)
        assert observed==[second.operation_id]
        assert lease.operation_id==first.operation_id
        _assert_unclaimed_priority(dsn,second.operation_id)
        assert "priority_arbitration" not in _claim_event(dsn,first.operation_id)
        _cancel_dependency_claim(dsn,user,lease)
    finally:
        _priority_pool(dsn,8)


def test_current_task_prefer_over_is_enforced_at_contested_claim(dsn,isolated_contested_pool):
    user,instance,conv,a,b,first,second,_,_,_=_priority_pair(dsn,task_preference=True)
    _priority_pool(dsn)
    try:
        lease=_claim_priority(dsn)
        assert lease.operation_id==second.operation_id
        proof=_claim_event(dsn,second.operation_id)["priority_arbitration"]
        assert proof["kind"]=="TASK_PREFER_OVER"
        assert proof["displaced_operation_id"]==str(first.operation_id)
        _assert_unclaimed_priority(dsn,first.operation_id)
        _cancel_dependency_claim(dsn,user,lease)
        remaining=_claim_priority(dsn)
        assert remaining.operation_id==first.operation_id
        _cancel_dependency_claim(dsn,user,remaining)
    finally:
        _priority_pool(dsn,8)


def test_locked_preferred_peer_does_not_give_last_slot_to_displaced_candidate(dsn,isolated_contested_pool):
    user,instance,conv,a,b,first,second,_,_,_=_priority_pair(dsn)
    _priority_pool(dsn)
    try:
        with psycopg.connect(dsn,autocommit=True) as locker:
            with locker.transaction():
                locker.execute("SELECT operation_id FROM operations WHERE operation_id=%s FOR UPDATE",
                               (second.operation_id,))
                # A nonblocking pass can defer; it cannot bypass this peer
                # by claiming the lower-ranked contender under contention.
                assert _claim_priority(dsn,"peer-being-claimed") is None
                _assert_unclaimed_priority(dsn,first.operation_id)
        lease=_claim_priority(dsn)
        assert lease.operation_id==second.operation_id
        _cancel_dependency_claim(dsn,user,lease)
        remaining=_claim_priority(dsn)
        assert remaining.operation_id==first.operation_id
        _cancel_dependency_claim(dsn,user,remaining)
    finally:
        _priority_pool(dsn,8)


def test_parallel_claims_do_not_overbook_contested_last_slot(dsn,isolated_contested_pool):
    user,instance,conv,a,b,first,second,_,_,_=_priority_pair(dsn)
    _priority_pool(dsn)
    try:
        with ThreadPoolExecutor(max_workers=2) as workers:
            leases=list(workers.map(lambda i:_claim_priority(dsn,f"parallel-priority-{i}"),range(2)))
        live=[lease for lease in leases if lease is not None]
        # SKIP LOCKED permits both passes to defer on transient locks.
        assert len(live)<=1
        lease=live[0] if live else _claim_priority(dsn,"retry-priority")
        assert lease.operation_id==second.operation_id
        _assert_unclaimed_priority(dsn,first.operation_id)
        with psycopg.connect(dsn,autocommit=True) as conn:
            assert conn.execute(
                "SELECT active_units,active_non_p0_units FROM execution_resource_pools WHERE resource_key=%s",
                (RESOURCE_KEY,)).fetchone()==(1,1)
        _cancel_dependency_claim(dsn,user,lease)
        remaining=_claim_priority(dsn)
        assert remaining.operation_id==first.operation_id
        _cancel_dependency_claim(dsn,user,remaining)
    finally:
        _priority_pool(dsn,8)


def test_goal_preference_does_not_raise_operation_above_p0_or_other_persona_fifo(dsn,isolated_contested_pool):
    from test_phase0_operations import cmd,seed as seed_operation
    from persona_agent.operation_contracts import Priority
    other_user,other_instance,other_conv,_,_,other_run=staged(dsn)
    unrelated=authorization(dsn,other_user,other_instance,other_conv,other_run)
    call(dsn,schedule_agent_step,actor(other_user),unrelated)
    user,instance,conv,a,b,first,second,_,_,_=_priority_pair(dsn)
    high_user,high_instance=seed_operation(dsn)
    high=cmd(high_instance,RESOURCE_KEY,priority=Priority.P0)
    call(dsn,enqueue_operation,actor(high_user),high)
    _priority_pool(dsn)
    try:
        # Worker can claim both operation types. P0 wins without any
        # Goal preference rewriting an execution priority class.
        lease=call(dsn,claim_operation,worker_id="p0-first",
            capabilities=(SLOW_TOOL,),operation_types=("test.operation",PROCEDURE_AGENT_OPERATION),
            scan_limit=1)
        assert lease.operation_id==high.operation_id
        call(dsn,complete_operation,lease,result_ref="interactive-complete")
        lease=_claim_priority(dsn,"other-persona-fifo")
        assert lease.operation_id==unrelated.operation_id
        assert "priority_arbitration" not in _claim_event(dsn,unrelated.operation_id)
        _cancel_dependency_claim(dsn,other_user,lease)
        lease=_claim_priority(dsn,"same-persona-preference")
        assert lease.operation_id==second.operation_id
        _cancel_dependency_claim(dsn,user,lease)
        lease=_claim_priority(dsn,"nonexclusive-fallback")
        assert lease.operation_id==first.operation_id
        _cancel_dependency_claim(dsn,user,lease)
    finally:
        _priority_pool(dsn,8)


@pytest.mark.parametrize("include",[False,True])
def test_composed_agent_step_requires_selected_path_and_separate_grant(dsn,isolated_contested_pool,include):
    from persona_agent.procedure_contracts import ParameterSpec,ProcedureComponent,ProcedureCondition
    from persona_agent.procedure_state import publish_shared_procedure
    from test_phase3_procedures import publication
    user,persona,instance,conv,child=published(dsn,defined=agent_method())
    parent=uuid4()
    defined=ProcedureDefinition(
        title="Optional registered analysis",purpose="Choose an approved local analysis path",
        applicability="Local test data",limitations="No external effects",
        policy="PARAMETERIZED",preconditions=("Input is available",),
        parameters=(ParameterSpec(name="analyze",kind="BOOLEAN"),),
        steps=(ProcedureStep(step_id="prepare",instruction="Prepare the input",
                            executor="USER",success_test="Input is ready"),),
        components=(ProcedureComponent(alias="analysis",after_step_id="prepare",
            template_id=child,template_version=1,
            condition=ProcedureCondition(parameter="analyze",equals=True)),),
        success_tests=("Selected path reviewed",))
    call(dsn,publish_shared_procedure,actor(user),publication(
        dsn,user,persona,instance,conv,parent,0,defined))
    configured_pool(dsn)
    goal=make_goal(dsn,user,instance,conv)
    task,_,_=make_task(dsn,user,instance,conv,goal,1,
                      executor="AGENT" if include else "USER",
                      capability=SLOW_TOOL if include else None)
    if include:
        # A selected composed AGENT step cannot enter a USER-owned Task.
        other_goal=make_goal(dsn,user,instance,conv)
        other_task,_,_=make_task(dsn,user,instance,conv,other_goal,1)
        unauthorized=start_command(dsn,user,instance,conv,parent,task=other_task,
                                   parameters={"analyze":True})
        with pytest.raises(PermissionDenied,match="AGENT procedure needs"):
            call(dsn,start_procedure_run,actor(user),unauthorized)
    start=start_command(dsn,user,instance,conv,parent,task=task,parameters={"analyze":include})
    call(dsn,start_procedure_run,actor(user),start)
    view=call(dsn,read_procedure_run,actor(user),instance,start.run_id)
    assert view.path.components[0].included is include
    assert not view.operation_dispatch_authorized
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT count(*) FROM operations WHERE task_id=%s",(task,)).fetchone()==(0,)
    approved=authorization(dsn,user,instance,conv,start.run_id,step_id="analysis__inspect")
    if not include:
        assert view.path.omitted_step_ids==("analysis__inspect",)
        with pytest.raises(PermissionDenied,match="not in the pinned procedure run"):
            call(dsn,schedule_agent_step,actor(user),approved)
        with psycopg.connect(dsn,autocommit=True) as conn:
            assert conn.execute("SELECT count(*) FROM operations WHERE task_id=%s",(task,)).fetchone()==(0,)
        return
    assert view.path.selected_step_ids==("prepare","analysis__inspect")
    with pytest.raises(PermissionDenied):
        call(dsn,schedule_agent_step,actor(user),approved.model_copy(update={"approval_turn_id":None}))
    queued=call(dsn,schedule_agent_step,actor(user),approved)
    assert queued.status.value=="QUEUED"
    lease=call(dsn,run_one_agent_step,worker_id="composed-agent-step")
    assert lease.operation_id==approved.operation_id
    assert call(dsn,reconcile_agent_step,platform(user),lease.operation_id).resolution=="VERIFIED"
    after=call(dsn,read_procedure_run,actor(user),instance,start.run_id)
    assert after.path==view.path and after.steps[1].status=="VERIFIED"
    assert after.steps[0].status=="NOT_STARTED"
    assert call(dsn,list_tasks,actor(user),instance,goal)[0].status=="PLANNED"


@pytest.mark.parametrize("task_preference",[False,True])
@pytest.mark.parametrize("withdrawal",["none","before","after_probe"])
def test_resolved_conflict_evidence_at_contested_claim(dsn,isolated_contested_pool,monkeypatch,
                                                      task_preference,withdrawal):
    import persona_agent.operation_scheduler as scheduler
    from persona_agent.goal_arbitration import set_goal_arbitration
    from test_goal_arbitration import arbitration_command,record
    from test_phase3_goals import authorize
    from workflow_evidence_helpers import link_memory,invalidate
    user,instance,conv,a,b,first,second,_,_,_=_priority_pair(dsn,task_preference=task_preference)
    record(dsn,user,instance,arbitration_command(dsn,user,instance,conv,a,b,kind="OUTCOME"))
    resolution=authorize(dsn,user,instance,arbitration_command(dsn,user,instance,conv,a,b,
        kind="OUTCOME",decision="RESOLVED",revision=1))
    call(dsn,set_goal_arbitration,actor(user),resolution)
    saved=link_memory(dsn,user,instance,conv,resolution.approval_turn_id)
    observed=[]
    if withdrawal=="before":
        invalidate(dsn,user,instance,saved,"EXPIRE")
    elif withdrawal=="after_probe":
        original=scheduler.require_procedure_agent_gate
        def withdraw_resolution(cur,op,**kwargs):
            if op["operation_id"]==second.operation_id and not observed:
                invalidate(dsn,user,instance,saved,"EXPIRE")
                observed.append(op["operation_id"])
            return original(cur,op,**kwargs)
        monkeypatch.setattr(scheduler,"require_procedure_agent_gate",withdraw_resolution)
    _priority_pool(dsn)
    try:
        lease=_claim_priority(dsn)
        wanted,skipped=(second,first) if withdrawal=="none" else (first,second)
        assert lease.operation_id==wanted.operation_id and lease.attempt_count==1
        if withdrawal=="after_probe":
            assert observed==[second.operation_id]
        _assert_unclaimed_priority(dsn,skipped.operation_id)
        proof=_claim_event(dsn,wanted.operation_id).get("priority_arbitration")
        if withdrawal=="none":
            assert proof["kind"]==("TASK_PREFER_OVER" if task_preference else "GOAL_RESOURCE_PREFERENCE")
        else:
            assert proof is None
        _cancel_dependency_claim(dsn,user,lease)
        remaining=_claim_priority(dsn,"remaining-after-resolution")
        assert remaining.operation_id==skipped.operation_id
        assert "priority_arbitration" not in _claim_event(dsn,skipped.operation_id)
        _cancel_dependency_claim(dsn,user,remaining)
    finally:
        _priority_pool(dsn,8)


@pytest.mark.parametrize("change",["FINISH","REVIEW_WITHDRAWAL","COMPLETION_WITHDRAWAL",
                                    "RETIRE","REOPEN","OTHER_RUN"])
def test_revised_task_method_completion_remains_historical_planning_evidence(dsn,change):
    """Actual acceptance, not merely a VERIFIED step or synthetic DB status.

    All cases first prove the exact reviewed run can contribute completed
    evidence. The alternative-run case also gives another run an ACCEPT
    at the same Task version, without executing that other run.
    """
    import test_phase3_procedures as methods
    from persona_agent.goal_plan_advice import assess_goal_plan
    from persona_agent.goal_state import list_goals
    from persona_agent.procedure_contracts import ReviewTaskMethodContributionCommand
    from persona_agent.procedure_contribution import procedure_revision_issue
    from persona_agent.procedure_state import (create_personalized_approach,
        publish_shared_procedure,revise_personalized_approach)
    from persona_agent.procedure_task_contribution import (
        read_task_method_contribution,review_task_method_contribution,
        task_method_planning_state,task_method_state,
    )
    from persona_agent.task_contracts import CreateTaskCommand,ReopenVerifiedAgentTaskCommand
    from persona_agent.task_state import create_task,reopen_verified_agent_task
    from persona_agent.task_outcome_contracts import TextStatisticsCriterion
    from test_goal_planning import plan
    from test_p3_f84_contextual_goal_advice import ContextGateway
    from test_p3_f84_contextual_goal_advice import request
    from workflow_evidence_helpers import link_memory,invalidate

    definition=agent_method()
    user,persona,instance,conv,template=published(dsn,defined=definition)
    configured_pool(dsn)
    goal=make_goal(dsn,user,instance,conv)
    variant=methods.variant_command(dsn,user,instance,conv,template,1)
    call(dsn,create_personalized_approach,actor(user),variant)
    changed=definition.model_copy(update={"steps":(definition.steps[0].model_copy(update={
        "instruction":"Analyze the updated local input and count words"}),)})
    call(dsn,publish_shared_procedure,actor(user),methods.publication(
        dsn,user,persona,instance,conv,template,1,changed))
    call(dsn,revise_personalized_approach,actor(user),methods.revise_command(
        dsn,user,instance,conv,variant.variant_id,1,2))
    criterion=TextStatisticsCriterion(input_text=changed.steps[0].instruction,max_words=5)
    source=turn(dsn,user,instance,conv,"Create the approved exact statistics task.")
    task=CreateTaskCommand(instance_id=instance,expected_generation=1,idempotency_key=uuid4().hex,
        conversation_id=conv,evidence_turn_id=source.turn_id,evidence_quote="Create the approved exact statistics task.",
        task_id=uuid4(),goal_id=goal,expected_goal_version=1,title="Text statistics",
        action_description="Return the approved text statistics",completion_criterion=criterion.render(),
        evidence_requirement="Claim-fenced registered result and exact criterion check",
        executor="AGENT",capability=SLOW_TOOL)
    call(dsn,create_task,actor(user),approve_task(dsn,user,instance,task))

    def start():
        cmd=start_command(dsn,user,instance,conv,template,version=2,
                          variant=variant.variant_id,revision=2,task=task.task_id)
        call(dsn,start_procedure_run,actor(user),cmd)
        return cmd.run_id

    def review(run,decision="ACCEPT"):
        v=call(dsn,read_task_method_contribution,actor(user),instance,run)
        text="Review the exact method against the approved Task and Goal."
        src=turn(dsn,user,instance,conv,text)
        cmd=ReviewTaskMethodContributionCommand(instance_id=instance,expected_generation=1,
            idempotency_key=uuid4().hex,conversation_id=conv,evidence_turn_id=src.turn_id,evidence_quote=text,
            run_id=v.run_id,expected_run_version=v.run_version,
            task_id=v.task_id,expected_task_version=v.task_version,
            goal_id=v.goal_id,expected_goal_version=v.goal_version,
            variant_id=v.variant_id,expected_variant_revision=v.variant_revision,
            method_sha256=v.method_sha256,expected_previous_review_id=v.latest_review_id,
            decision=decision,goal_quote="Balanced meals",task_quote="Text statistics",
            method_quote=changed.steps[0].instruction,
            reason="I explicitly reviewed the exact Task-bound method contribution.",
            obstacle_context_sha256=v.obstacle_context_sha256 if decision=="ACCEPT" else None)
        cmd=methods.approve(dsn,user,instance,cmd)
        result=call(dsn,review_task_method_contribution,actor(user),cmd)
        return result,cmd

    def states(run):
        with psycopg.connect(dsn,autocommit=True) as conn:
            with conn.transaction(),conn.cursor(row_factory=dict_row) as cur:
                return (task_method_state(cur,user,instance,run,goal)[0],
                    task_method_planning_state(cur,actor(user),instance,run,goal),
                    procedure_revision_issue(cur,user,instance,run,goal))

    run=start()
    accepted,review_cmd=review(run)
    assert states(run)[0]=="CURRENT" and states(run)[1][0]=="CURRENT"
    other=None
    if change=="OTHER_RUN":
        other=start()
        review(other)
        assert states(other)[0]=="CURRENT"
    grant=authorization(dsn,user,instance,conv,run)
    call(dsn,schedule_agent_step,actor(user),grant)
    lease=call(dsn,run_one_agent_step,worker_id="task-method-history")
    assert lease.operation_id==grant.operation_id
    assert call(dsn,reconcile_agent_step,platform(user),grant.operation_id).resolution=="VERIFIED"
    assert qualify(dsn,user,instance,task.task_id,grant.operation_id,criterion).disposition=="MATCHED"
    completed=accept_task(dsn,user,accept_command(instance,task.task_id,grant.operation_id,criterion))
    assert completed.version==2
    task_view=call(dsn,list_tasks,actor(user),instance,goal)[0]
    assert task_view.effective_completion and task_view.completion_id==completed.completion_id
    assert task_view.status=="AGENT_VERIFIED" and not task_view.actionable
    live,historical,issue=states(run)
    assert live=="REASSESSMENT_REQUIRED" and issue=="PROCEDURE_CONTRIBUTION_REVIEW"
    assert historical[0]=="HISTORICAL_CURRENT" and historical[1]["event_id"]==accepted.event_id
    assert historical[2]==completed.completion_id

    def advice():
        v=plan(dsn,user,instance,goal)
        assert v.snapshot.reviewable,v.snapshot.next_review
        with psycopg.connect(dsn,autocommit=True) as conn:
            gateway=ContextGateway(conn)
            result=assess_goal_plan(conn,actor(user),request(instance,v),gateway)
            assert gateway.calls==1 and result.reason_code=="MODEL_ADVICE"
            items=[i for i in gateway.data["items"] if i["kind"]=="PROCEDURE_STEP"]
            return result,items,v.snapshot.procedure_work_sha256

    result,items,before_pin=advice()
    exact=next(i for i in items if i["method"]["run_id"]==str(run))
    assert exact["method"]["contribution_state"]=="HISTORICAL_CURRENT"
    assert exact["method"]["contribution_review_id"]==str(accepted.event_id)
    assert exact["method"]["contribution_completion_id"]==str(completed.completion_id)
    assert exact["status"]=="VERIFIED" and exact["effective_completion"]
    assert not exact["blockers"] and not exact["actionable"]
    assert not result.dispatch_authorized and result.approval_required
    assert call(dsn,list_goals,actor(user),instance)[0].status=="ACTIVE"
    assert plan(dsn,user,instance,goal).latest_review_id is None

    if change=="OTHER_RUN":
        assert states(other)[1][0]=="REASSESSMENT_REQUIRED" and states(other)[1][2] is None
        unrelated=next(i for i in items if i["method"]["run_id"]==str(other))
        assert "METHOD_CONTRIBUTION_REVIEW" in unrelated["blockers"]
        assert unrelated["method"]["contribution_completion_id"] is None
        assert result.recommendation=="NEEDS_CLARIFICATION"
        return
    assert result.recommendation=="SUFFICIENT_FOR_NOW"
    if change=="FINISH":
        state=call(dsn,read_procedure_run,actor(user),instance,run)
        run_status(dsn,user,instance,conv,run,state.version,"FINISH")
        assert states(run)[1][2]==completed.completion_id
        after,finished,_=advice()
        assert after.recommendation=="SUFFICIENT_FOR_NOW"
        assert finished[0]["method"]["run_status"]=="USER_CONFIRMED"
        assert not finished[0]["blockers"]
        return
    if change=="REVIEW_WITHDRAWAL":
        saved=link_memory(dsn,user,instance,conv,review_cmd.approval_turn_id)
        invalidate(dsn,user,instance,saved,"EXPIRE")
    elif change=="COMPLETION_WITHDRAWAL":
        saved=link_memory(dsn,user,instance,conv,grant.evidence_turn_id)
        invalidate(dsn,user,instance,saved,"EXPIRE")
    elif change=="RETIRE":
        retired,retire_cmd=review(run,"RETIRE")
        saved=link_memory(dsn,user,instance,conv,retire_cmd.approval_turn_id)
        invalidate(dsn,user,instance,saved,"EXPIRE")
        assert states(run)[1][1]["event_id"]==retired.event_id
    else:
        text="The result needs a fresh verified execution."
        src=turn(dsn,user,instance,conv,text)
        cmd=ReopenVerifiedAgentTaskCommand(instance_id=instance,expected_generation=1,
            idempotency_key=uuid4().hex,conversation_id=conv,evidence_turn_id=src.turn_id,
            evidence_quote=text,task_id=task.task_id,expected_task_version=completed.version,
            completion_id=completed.completion_id,reason=text)
        call(dsn,reopen_verified_agent_task,actor(user),approve_task(dsn,user,instance,cmd))
    live,historical,issue=states(run)
    assert live=="REASSESSMENT_REQUIRED" and issue=="PROCEDURE_CONTRIBUTION_REVIEW"
    assert historical[0]=="REASSESSMENT_REQUIRED" and historical[2] is None
    v=plan(dsn,user,instance,goal)
    assert v.snapshot.procedure_work_sha256!=before_pin
    with psycopg.connect(dsn,autocommit=True) as conn:
        result=assess_goal_plan(conn,actor(user),request(instance,v),ContextGateway(conn))
        assert result.recommendation=="NEEDS_CLARIFICATION"
        assert not result.dispatch_authorized
        assert conn.execute("SELECT count(*) FROM operations WHERE user_id=%s",(user,)).fetchone()==(1,)
