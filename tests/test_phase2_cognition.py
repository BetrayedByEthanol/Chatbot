"""P2-06 real PostgreSQL and P0 leased-operation integration tests."""

import json
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from time import monotonic, sleep
from uuid import uuid4

import pytest
psycopg=pytest.importorskip("psycopg")

from persona_agent.automatic_cognition import (
    CognitivePolicy,register_cognitive_consumer,run_cognitive_scheduling_tick,
)
from persona_agent.cognitive_contracts import (
    COGNITIVE_OPERATION,COGNITIVE_CAPABILITY,COGNITIVE_RESOURCE,
    CognitiveDraft,CognitiveProposal,InvalidCognitiveProposal,
)
from persona_agent.cognitive_engine import (
    schedule_cognition,prepare_cognition,commit_cognition,run_cognition,
    list_cognitive_proposals,
)
from persona_agent.contracts import TrustedActor
from persona_agent.conversation import ingest_text
from persona_agent.conversation_contracts import TextInputCommand,ModelReply
from persona_agent.lifecycle import (
    TrustedPlatformActor,SwitchPersonaCommand,switch_persona,
)
from persona_agent.operation_contracts import (
    EnqueueOperation,Origin,Policy,Priority,EffectClass,StaleOperation,
)
from persona_agent.operation_scheduler import (
    claim_operation,configure_resource_pool,enqueue_operation,
)
from persona_agent.operation_control import (
    reap_stale_operations,fail_operation,cancel_operation,CancelOperationCommand,
)
from persona_agent.runtime import PermissionDenied
import persona_agent.cognitive_engine as engine_module
import persona_agent.automatic_cognition as auto_module


@pytest.fixture(scope="module")
def dsn(isolated_module_dsn):
    # These real workers claim globally from shared resource pools. In parallel
    # CI, keep module-local history but exclude unrelated suite reservations
    # and queued work; serial/local fixture semantics remain unchanged.
    return isolated_module_dsn


def call(dsn,fn,*args,**kwargs):
    with psycopg.connect(dsn,autocommit=True) as conn:
        return fn(conn,*args,**kwargs)


def seed(dsn,*,other=False):
    user,persona,instance=uuid4(),uuid4(),uuid4()
    another=None
    with psycopg.connect(dsn,autocommit=True) as conn:
        with conn.transaction():
            conn.execute("INSERT INTO users(id) VALUES (%s)",(user,))
            conn.execute(
                "INSERT INTO persona_definitions(id,stable_key) VALUES (%s,%s)",
                (persona,f"p206-{persona}"),
            )
            conn.execute(
                """INSERT INTO persona_instances(id,user_id,persona_id,label)
                   VALUES (%s,%s,%s,'Reflective')""",(instance,user,persona),
            )
            if other:
                second,another=uuid4(),uuid4()
                conn.execute(
                    "INSERT INTO persona_definitions(id,stable_key) VALUES (%s,%s)",
                    (second,f"p206-{second}"),
                )
                conn.execute(
                    """INSERT INTO persona_instances(id,user_id,persona_id,label)
                       VALUES (%s,%s,%s,'Other')""",(another,user,second),
                )
            conn.execute(
                """INSERT INTO persona_selection(user_id,instance_id,generation,mode)
                   VALUES (%s,%s,1,'FOREGROUND')""",(user,instance),
            )
    call(dsn,configure_resource_pool,COGNITIVE_RESOURCE,
         capacity_units=3,p0_reserved_units=1)
    return user,instance,another


def actor(user):
    return TrustedActor(user_id=user,source_id="p206-user")


def platform(user):
    return TrustedPlatformActor(user_id=user,source_id="cognition.auto_reflection.v1")


def turns(dsn,user,instance,conversation,n=4):
    rows=[]
    for index in range(n):
        rows.append(call(dsn,ingest_text,actor(user),TextInputCommand(
            conversation_id=conversation,instance_id=instance,
            expected_generation=1,idempotency_key=str(uuid4()),
            text=f"Garden progress discussion number {index}.",
        )))
    return rows


def claim(dsn):
    result=call(dsn,claim_operation,worker_id="cognition-acceptance",
                capabilities=(COGNITIVE_CAPABILITY,),
                operation_types=(COGNITIVE_OPERATION,),lease_seconds=120)
    assert result is not None
    return result


def cancel_pending(dsn,user,op_id):
    """Cancel unclaimed P0 test work without altering scheduler internals."""
    with psycopg.connect(dsn,autocommit=True) as conn:
        version,status=conn.execute(
            "SELECT version,status FROM operations WHERE operation_id=%s",
            (op_id,),
        ).fetchone()
    if status not in ("COMPLETED","FAILED","CANCELLED"):
        call(dsn,cancel_operation,actor(user),CancelOperationCommand(
            operation_id=op_id,expected_version=version,
            idempotency_key=str(uuid4()),
        ))


class FixedCognition:
    def __init__(self,*,intention=True,bad_quote=False):
        self.calls=0
        self.intention=intention
        self.bad_quote=bad_quote

    def generate(self,messages):
        self.calls+=1
        items=json.loads(messages[-1].content)
        source=items[0]
        quote="invented evidence" if self.bad_quote else "Garden progress"
        proposals=[{
            "kind":"HYPOTHESIS","subject":"USER",
            "content":"A timing obstacle may be worth asking about.",
            "source_turn_id":source["turn_id"],
            "evidence_quote":quote,"confidence":0.61,
            "trigger_text":None,"expiry_days":None,
        }]
        if self.intention:
            proposals.append({
                "kind":"INTENTION","subject":"CONVERSATION",
                "content":"Ask whether a different garden schedule would help.",
                "source_turn_id":source["turn_id"],
                "evidence_quote":"Garden progress","confidence":0.7,
                "trigger_text":"when garden scheduling is relevant",
                "expiry_days":7,
            })
        return ModelReply(
            model_id="fake-cognitive-model",
            text=json.dumps({"proposals":proposals}),
        )


def test_cognitive_range_commits_evidence_linked_proposals_only(dsn):
    user,instance,_=seed(dsn)
    conversation=uuid4()
    history=turns(dsn,user,instance,conversation,4)
    scheduled=call(dsn,schedule_cognition,platform(user),conversation,instance,1)
    assert (scheduled.start_sequence,scheduled.end_sequence)==(1,3)
    lease=claim(dsn)
    gateway=FixedCognition()
    result=call(dsn,run_cognition,lease,gateway)
    assert (result.reflection_count,result.intention_count)==(2,1)
    assert gateway.calls==1
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute(
            "SELECT cognitive_watermark FROM conversations WHERE conversation_id=%s",
            (conversation,),
        ).fetchone()[0]==3
        assert conn.execute(
            """SELECT kind,evidence_turn_id,epistemic_status,review_status
               FROM cognitive_reflections WHERE operation_id=%s ORDER BY kind""",
            (lease.operation_id,),
        ).fetchall()==[
            ("HYPOTHESIS",history[0].turn_id,"MODEL_INTERPRETED","PROPOSED"),
            ("INTENTION",history[0].turn_id,"MODEL_INTERPRETED","PROPOSED"),
        ]
        intention=conn.execute(
            """SELECT status,already_asked,delivery_constraints->>
                      'requires_attention_approval',expires_at>clock_timestamp()
               FROM cognitive_intentions WHERE user_id=%s AND instance_id=%s""",
            (user,instance),
        ).fetchone()
        assert intention==("PROPOSED",False,"true",True)
        assert conn.execute(
            """SELECT count(*) FROM cognitive_reflections
               WHERE user_id=%s AND instance_id=%s
                 AND privacy_class='INTERNAL' AND temporal_scope='CURRENT'""",
            (user,instance),
        ).fetchone()[0]==2
        assert conn.execute(
            "SELECT count(*) FROM memory_records WHERE user_id=%s",(user,),
        ).fetchone()[0]==0
        assert conn.execute(
            """SELECT count(*) FROM events WHERE user_id=%s
               AND event_type='cognition.range.reflected.v1'""",
            (user,),
        ).fetchone()[0]==1
        assert conn.execute(
            "SELECT status FROM operations WHERE operation_id=%s",
            (lease.operation_id,),
        ).fetchone()[0]=="COMPLETED"
    exposed=call(dsn,list_cognitive_proposals,actor(user),instance)
    assert len(exposed)==2
    assert all(x["epistemic_status"]=="MODEL_INTERPRETED" for x in exposed)


def test_invalid_model_evidence_never_commits_or_advances_watermark(dsn):
    user,instance,_=seed(dsn)
    conversation=uuid4()
    turns(dsn,user,instance,conversation)
    call(dsn,schedule_cognition,platform(user),conversation,instance,1)
    lease=claim(dsn)
    with pytest.raises(InvalidCognitiveProposal,match="evidence"):
        call(dsn,run_cognition,lease,FixedCognition(bad_quote=True))
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute(
            "SELECT cognitive_watermark FROM conversations WHERE conversation_id=%s",
            (conversation,),
        ).fetchone()[0]==0
        assert conn.execute(
            "SELECT count(*) FROM cognitive_reflections WHERE user_id=%s",(user,),
        ).fetchone()[0]==0
        assert conn.execute(
            "SELECT count(*) FROM cognitive_intentions WHERE user_id=%s",(user,),
        ).fetchone()[0]==0
    cancel_pending(dsn,user,lease.operation_id)


def test_inference_lease_expiry_rolls_back_all_proposals(dsn):
    user,instance,_=seed(dsn)
    conversation=uuid4()
    turns(dsn,user,instance,conversation)
    call(dsn,schedule_cognition,platform(user),conversation,instance,1)
    lease=claim(dsn)
    work=call(dsn,prepare_cognition,lease)
    draft=CognitiveDraft(proposals=(CognitiveProposal(
        kind="OBSERVATION",subject="USER",content="Garden work was mentioned.",
        source_turn_id=work.turns[0]["turn_id"],evidence_quote="Garden",
        confidence=0.7,
    ),))
    with psycopg.connect(dsn,autocommit=True) as conn:
        conn.execute(
            """UPDATE operations SET lease_until=clock_timestamp()-interval '1 second'
               WHERE operation_id=%s""",(lease.operation_id,),
        )
    with pytest.raises(StaleOperation):
        call(dsn,commit_cognition,lease,work,draft,"fixed-model")
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute(
            "SELECT count(*) FROM cognitive_reflections WHERE user_id=%s",(user,),
        ).fetchone()[0]==0
        assert conn.execute(
            "SELECT cognitive_watermark FROM conversations WHERE conversation_id=%s",
            (conversation,),
        ).fetchone()[0]==0
    # Resource claims are global across real PostgreSQL test cases: reaping
    # an intentionally expired lease avoids starving independent P1 suites.
    assert call(dsn,reap_stale_operations,limit=100)>=1
    cancel_pending(dsn,user,lease.operation_id)


def test_persona_switch_revokes_commit_without_relabeling_as_user_facts(dsn):
    user,instance,other=seed(dsn,other=True)
    conversation=uuid4()
    turns(dsn,user,instance,conversation)
    call(dsn,schedule_cognition,platform(user),conversation,instance,1)
    lease=claim(dsn)
    work=call(dsn,prepare_cognition,lease)
    call(dsn,switch_persona,actor(user),SwitchPersonaCommand(
        expected_instance_id=instance,target_instance_id=other,
        expected_generation=1,idempotency_key=str(uuid4()),
    ))
    draft=CognitiveDraft(proposals=(CognitiveProposal(
        kind="CONCLUSION",subject="USER",content="Garden effort may be ongoing.",
        source_turn_id=work.turns[0]["turn_id"],evidence_quote="Garden",
        confidence=0.51,
    ),))
    with pytest.raises(StaleOperation):
        call(dsn,commit_cognition,lease,work,draft,"fake-model")
    assert call(dsn,list_cognitive_proposals,actor(user),instance)==()
    with psycopg.connect(dsn,autocommit=True) as conn:
        conn.execute(
            """UPDATE operations SET lease_until=clock_timestamp()-interval '1 second'
               WHERE operation_id=%s""",(lease.operation_id,),
        )
    assert call(dsn,reap_stale_operations,limit=100)>=1
    cancel_pending(dsn,user,lease.operation_id)


def test_staging_failure_replay_and_duplicate_commit_recovery(dsn,monkeypatch):
    user,instance,_=seed(dsn)
    conversation=uuid4()
    turns(dsn,user,instance,conversation)
    original=engine_module.enqueue_operation

    def fail_between_transactions(*args,**kwargs):
        raise RuntimeError("simulated crash after job stage")

    monkeypatch.setattr(engine_module,"enqueue_operation",fail_between_transactions)
    with pytest.raises(RuntimeError,match="simulated crash"):
        call(dsn,schedule_cognition,platform(user),conversation,instance,1)
    monkeypatch.setattr(engine_module,"enqueue_operation",original)
    staged=call(dsn,schedule_cognition,platform(user),conversation,instance,1)
    assert staged.start_sequence==1 and staged.end_sequence==3
    assert call(dsn,schedule_cognition,platform(user),conversation,instance,1) is None
    lease=claim(dsn)
    work=call(dsn,prepare_cognition,lease)
    valid=CognitiveDraft(proposals=(CognitiveProposal(
        kind="HYPOTHESIS",subject="USER",content="Garden timing may matter.",
        source_turn_id=work.turns[0]["turn_id"],
        evidence_quote="Garden progress",confidence=0.5,
    ),))
    first=call(dsn,commit_cognition,lease,work,valid,"fake-model")
    assert first.reflection_count==1 and not first.replayed
    replay_gateway=FixedCognition()

    # Crash after cognitive commit but before P0 operation completion:
    # rerunning with the same valid lease completes without another model call.
    completed=call(dsn,run_cognition,lease,replay_gateway)
    assert completed.replayed
    assert replay_gateway.calls==0
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute(
            "SELECT count(*) FROM cognitive_reflections WHERE user_id=%s",(user,),
        ).fetchone()[0]==1
        assert conn.execute(
            "SELECT count(*) FROM cognitive_jobs WHERE conversation_id=%s",
            (conversation,),
        ).fetchone()[0]==1


def test_auto_scheduler_event_and_reconciliation_without_foreground_inference(dsn):
    user,instance,_=seed(dsn)
    consumer="p206-"+uuid4().hex
    with psycopg.connect(dsn,autocommit=True) as conn:
        register_cognitive_consumer(conn,consumer)
    conversation=uuid4()
    turns(dsn,user,instance,conversation)
    tick=call(
        dsn,run_cognitive_scheduling_tick,worker_id="p206-scheduler",
        consumer_id=consumer,reconcile_user_id=user,
    )
    assert tick.admitted==1
    assert tick.processed>=1
    assert call(
        dsn,run_cognitive_scheduling_tick,worker_id="p206-scheduler",
        consumer_id=consumer,reconcile_user_id=user,
    ).admitted==0
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute(
            """SELECT count(*) FROM cognitive_jobs WHERE conversation_id=%s""",
            (conversation,),
        ).fetchone()[0]==1
    result=call(dsn,run_cognition,claim(dsn),FixedCognition(intention=False))
    assert result.reflection_count==1


def test_platform_forgery_and_cross_user_review_denied(dsn):
    user,instance,_=seed(dsn)
    foreign,foreign_instance,_=seed(dsn)
    conversation=uuid4()
    turns(dsn,user,instance,conversation)
    with pytest.raises(PermissionDenied):
        call(dsn,schedule_cognition,actor(user),conversation,instance,1)
    with pytest.raises(PermissionDenied):
        call(dsn,enqueue_operation,platform(user),EnqueueOperation(
            operation_id=uuid4(),instance_id=instance,
            expected_generation=1,idempotency_key="cognition:forged",
            operation_type=COGNITIVE_OPERATION,origin=Origin.COGNITIVE,
            effect_class=EffectClass.NONE,
            execution_policy=Policy.FOREGROUND_ASYNC,
            priority_class=Priority.P1,
            resources={COGNITIVE_RESOURCE:1},
            capabilities=(COGNITIVE_CAPABILITY,),
            concurrency_group=f"cognition:{conversation}",
        ))
    with pytest.raises(PermissionDenied):
        call(dsn,enqueue_operation,actor(user),EnqueueOperation(
            operation_id=uuid4(),instance_id=instance,
            expected_generation=1,idempotency_key="user-forged",
            operation_type=COGNITIVE_OPERATION,origin=Origin.COGNITIVE,
            resources={COGNITIVE_RESOURCE:1},
        ))
    call(dsn,schedule_cognition,platform(user),conversation,instance,1)
    call(dsn,run_cognition,claim(dsn),FixedCognition(intention=False))
    assert call(dsn,list_cognitive_proposals,actor(foreign),instance)==()
    assert call(dsn,list_cognitive_proposals,actor(user),foreign_instance)==()


def test_concurrent_admission_has_exactly_one_staged_operation(dsn):
    user,instance,_=seed(dsn)
    conversation=uuid4()
    turns(dsn,user,instance,conversation)
    def admit():
        return call(dsn,schedule_cognition,platform(user),conversation,instance,1)
    with ThreadPoolExecutor(max_workers=2) as pool:
        one=pool.submit(admit)
        two=pool.submit(admit)
        outcomes=[one.result(),two.result()]
    assert sum(x is not None for x in outcomes)>=1
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute(
            "SELECT count(*) FROM cognitive_jobs WHERE conversation_id=%s",
            (conversation,),
        ).fetchone()[0]==1
        assert conn.execute(
            """SELECT count(*) FROM operations
               WHERE operation_type=%s AND user_id=%s""",
            (COGNITIVE_OPERATION,user),
        ).fetchone()[0]==1
        current_op=conn.execute(
            "SELECT operation_id FROM cognitive_jobs WHERE conversation_id=%s",
            (conversation,),
        ).fetchone()[0]
    cancel_pending(dsn,user,current_op)



def test_terminal_failure_requires_explicit_operator_retry(dsn,monkeypatch):
    """P0 final failure is terminal until a separately authorized fresh attempt."""
    user,instance,_=seed(dsn)
    conversation=uuid4()
    turns(dsn,user,instance,conversation)
    first=call(dsn,schedule_cognition,platform(user),conversation,instance,1)
    assert first.admission_attempt==1

    from persona_agent.background_inference import FailedInferenceRetry, retry_failed_inference, stored_failure_category
    from persona_agent.model_gateway import OllamaChatGateway
    from persona_agent.conversation_contracts import ModelUnavailable
    from persona_agent.runtime import VersionConflict
    def timeout(*args, **kwargs):
        raise TimeoutError("private provider timeout detail")
    monkeypatch.setattr(engine_module,"fail_operation",
        lambda conn,lease,*,reason,delay_seconds:fail_operation(conn,lease,reason=reason,delay_seconds=0))
    gateway=OllamaChatGateway("fixture",request_opener=timeout)
    for attempt in range(3):
        with pytest.raises(ModelUnavailable):
            call(dsn,engine_module.run_one_cognitive_operation,gateway,worker_id="c4-r8-cognition")
        with psycopg.connect(dsn,autocommit=True) as conn:
            status,version,reason=conn.execute("SELECT status,version,last_error FROM operations WHERE operation_id=%s",(first.operation_id,)).fetchone()
            assert status==("FAILED" if attempt==2 else "RETRY_WAIT")
            assert stored_failure_category(COGNITIVE_OPERATION,reason)=="TRANSPORT_TIMEOUT"
            assert "private" not in reason
            assert conn.execute("SELECT cognitive_watermark FROM conversations WHERE conversation_id=%s",(conversation,)).fetchone()[0]==0
    assert call(dsn,schedule_cognition,platform(user),conversation,instance,1) is None
    with pytest.raises(PermissionDenied,match="operator authority"):
        call(dsn,schedule_cognition,platform(user),conversation,instance,1,
             retry_failed=True)
    operator=TrustedPlatformActor(user_id=user,source_id="cognition.operator")
    local_operator=TrustedPlatformActor(user_id=user,source_id="background-inference.operator")
    target=FailedInferenceRetry(first.operation_id,version)
    with pytest.raises(VersionConflict):
        call(dsn,retry_failed_inference,local_operator,instance,FailedInferenceRetry(first.operation_id,version-1))
    retried=call(dsn,retry_failed_inference,local_operator,instance,target)
    with pytest.raises(VersionConflict):
        call(dsn,retry_failed_inference,local_operator,instance,target)
    assert retried.admission_attempt==2
    assert retried.operation_id!=first.operation_id
    assert (retried.start_sequence,retried.end_sequence)==(
        first.start_sequence,first.end_sequence,
    )
    assert call(dsn,schedule_cognition,operator,conversation,instance,1,
                retry_failed=True) is None
    restored=call(dsn,run_cognition,claim(dsn),FixedCognition(intention=False))
    assert restored.end_sequence==first.end_sequence
    with psycopg.connect(dsn,autocommit=True) as conn:
        rows=conn.execute(
            """SELECT j.admission_attempt,o.status
               FROM cognitive_jobs j JOIN operations o
                 ON o.operation_id=j.operation_id
               WHERE j.conversation_id=%s
               ORDER BY j.admission_attempt""",(conversation,),
        ).fetchall()
        assert rows==[(1,"FAILED"),(2,"COMPLETED")]
        assert conn.execute("SELECT status,version,last_error FROM operations WHERE operation_id=%s",(first.operation_id,)).fetchone()==("FAILED",version,reason)
        assert conn.execute("SELECT cognitive_watermark FROM conversations WHERE conversation_id=%s",(conversation,)).fetchone()[0]==first.end_sequence
    with pytest.raises(VersionConflict):
        call(dsn,retry_failed_inference,local_operator,instance,target)


def test_repeated_interpretation_links_independent_user_evidence(dsn):
    """A model repeating itself does not count as its own corroboration."""
    user,instance,_=seed(dsn)
    conversation=uuid4()
    turns(dsn,user,instance,conversation,n=4)
    call(dsn,schedule_cognition,platform(user),conversation,instance,1)
    call(dsn,run_cognition,claim(dsn),FixedCognition(intention=False))
    turns(dsn,user,instance,conversation,n=4)
    new=call(dsn,schedule_cognition,platform(user),conversation,instance,1)
    assert new.start_sequence==4
    call(dsn,run_cognition,claim(dsn),FixedCognition(intention=False))
    with psycopg.connect(dsn,autocommit=True) as conn:
        reflections=conn.execute(
            """SELECT reflection_id,related_reflection_id,evidence_turn_id,
                      epistemic_status
               FROM cognitive_reflections
               WHERE user_id=%s AND instance_id=%s ORDER BY created_at""",
            (user,instance),
        ).fetchall()
        assert len(reflections)==2
        assert reflections[0][1] is None
        assert reflections[1][1]==reflections[0][0]
        assert reflections[0][2]!=reflections[1][2]
        assert all(row[3]=="MODEL_INTERPRETED" for row in reflections)



@pytest.mark.parametrize("already_committed",[False,True])
def test_standalone_worker_reaps_expired_operation_claims(dsn,monkeypatch,already_committed):
    """A restarted standalone worker must not strand a P0 resource/group lock.

    Cover both crash during model inference and crash AFTER cognitive commit
    but BEFORE P0 operation completion. In the latter case retry must not
    repeat model inference or append a duplicate reflection.
    """
    user,instance,_=seed(dsn)
    conversation=uuid4()
    turns(dsn,user,instance,conversation)
    scheduled=call(dsn,schedule_cognition,platform(user),conversation,instance,1)
    original_lease=claim(dsn)
    assert original_lease.operation_id==scheduled.operation_id

    if already_committed:
        work=call(dsn,prepare_cognition,original_lease)
        draft=CognitiveDraft(proposals=(CognitiveProposal(
            kind="OBSERVATION",subject="USER",
            content="Garden progress was reported.",
            source_turn_id=work.turns[0]["turn_id"],
            evidence_quote="Garden progress",confidence=0.75,
        ),))
        assert call(
            dsn,commit_cognition,original_lease,work,draft,"fake-model",
        ).reflection_count==1

    with psycopg.connect(dsn,autocommit=True) as conn:
        conn.execute(
            """UPDATE operations SET lease_until=clock_timestamp()-interval '1 second'
               WHERE operation_id=%s""",(scheduled.operation_id,),
        )
        assert conn.execute(
            """SELECT count(*) FROM operation_resource_reservations
               WHERE operation_id=%s""",(scheduled.operation_id,),
        ).fetchone()[0]==1
        assert conn.execute(
            """SELECT count(*) FROM operation_concurrency_locks
               WHERE operation_id=%s""",(scheduled.operation_id,),
        ).fetchone()[0]==1

    stopping=Event()
    observed=[]

    def observe_recovery(connection,gateway,*,worker_id):
        # This runs in the restarted worker after its reaper and scheduling
        # tick. Observe the database effects without doing live inference.
        with connection.cursor() as cur:
            cur.execute(
                "SELECT status FROM operations WHERE operation_id=%s",
                (scheduled.operation_id,),
            )
            observed.append(cur.fetchone()[0])
        stopping.set()
        return None

    monkeypatch.setattr(auto_module,"run_one_cognitive_operation",observe_recovery)
    # This regression targets the standalone worker's P0 *operation* reaper.
    # Global reconciliation would admit unrelated conversations from earlier
    # integration cases, creating unclaimed P1 work and leaking resources into
    # subsequent tests. Keep scheduling out of this isolated reaper check.
    monkeypatch.setattr(
        auto_module,"run_cognitive_scheduling_tick",
        lambda *args,**kwargs: auto_module.CognitiveTick(0,0,0,0,0,0),
    )
    call_count=[]
    # Patch the transport at its current construction boundary, leaving the
    # actual workload-specific gateway factory and settings path exercised.
    monkeypatch.setenv("PERSONA_MODEL_ROUTING","legacy")
    monkeypatch.setenv("PERSONA_COGNITION_TIMEOUT_SECONDS","75")
    monkeypatch.setenv("PERSONA_COGNITION_THINKING","off")
    monkeypatch.setattr(
        "persona_agent.model_gateway.OllamaChatGateway",
        lambda **kw: call_count.append(kw) or object(),
    )
    auto_module.run_cognitive_worker(
        dsn,model="fake-recovery",worker_id="p206-restart",
        stop=stopping,poll_seconds=0.1,
    )
    assert observed==["RETRY_WAIT"]
    assert call_count==[{"model":"fake-recovery","timeout_seconds":75,"thinking":False}]
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute(
            """SELECT count(*) FROM operation_resource_reservations
               WHERE operation_id=%s""",(scheduled.operation_id,),
        ).fetchone()[0]==0
        assert conn.execute(
            """SELECT count(*) FROM operation_concurrency_locks
               WHERE operation_id=%s""",(scheduled.operation_id,),
        ).fetchone()[0]==0
        # Advance P0's test retry clock, not the production backoff policy.
        conn.execute(
            """UPDATE operations SET eligible_at=clock_timestamp()-interval '1 second'
               WHERE operation_id=%s""",(scheduled.operation_id,),
        )

    recovered_lease=claim(dsn)
    assert recovered_lease.operation_id==scheduled.operation_id
    assert recovered_lease.claim_generation>original_lease.claim_generation

    class NoRepeatInference:
        def generate(self,messages):
            raise AssertionError("already-committed pass must not infer again")

    if already_committed:
        result=call(dsn,run_cognition,recovered_lease,NoRepeatInference())
        assert result.replayed and result.reflection_count==1
    else:
        gateway=FixedCognition(intention=False)
        result=call(dsn,run_cognition,recovered_lease,gateway)
        assert not result.replayed and gateway.calls==1
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute(
            "SELECT status FROM operations WHERE operation_id=%s",
            (scheduled.operation_id,),
        ).fetchone()[0]=="COMPLETED"
        assert conn.execute(
            "SELECT count(*) FROM cognitive_reflections WHERE operation_id=%s",
            (scheduled.operation_id,),
        ).fetchone()[0]==1


def test_cognitive_commit_locks_conversation_before_job(dsn):
    """Regression for scheduler/commit AB-BA deadlock under real row locking.

    Hold Conversation externally, start a fenced commit and await PostgreSQL
    reporting a blocked conversation lock. The existing cognitive job must
    still be NOWAIT-lockable, proving commit did not lock it first.
    Concurrent admission must finish after the shared Conversation lock
    is released, without a deadlock or duplicate job.
    """
    user,instance,_=seed(dsn)
    conversation=uuid4()
    turns(dsn,user,instance,conversation)
    scheduled=call(dsn,schedule_cognition,platform(user),conversation,instance,1)
    lease=claim(dsn)
    assert lease.operation_id==scheduled.operation_id
    work=call(dsn,prepare_cognition,lease)
    draft=CognitiveDraft(proposals=(CognitiveProposal(
        kind="HYPOTHESIS",subject="USER",
        content="Garden timing may matter.",
        source_turn_id=work.turns[0]["turn_id"],
        evidence_quote="Garden progress",confidence=0.62,
    ),))
    worker_ready=Event()
    worker_pid=[]

    def commit_in_second_connection():
        with psycopg.connect(dsn,autocommit=True) as conn:
            conn.execute("SET lock_timeout='8s'")
            worker_pid.append(conn.info.backend_pid)
            worker_ready.set()
            return commit_cognition(conn,lease,work,draft,"fake-model")

    with ThreadPoolExecutor(max_workers=2) as pool:
        with psycopg.connect(dsn,autocommit=True) as blocker:
            with blocker.transaction():
                blocker.execute(
                    """SELECT cognitive_watermark FROM conversations
                       WHERE conversation_id=%s FOR UPDATE""",
                    (conversation,),
                ).fetchone()
                committed=pool.submit(commit_in_second_connection)
                assert worker_ready.wait(3)
                with psycopg.connect(dsn,autocommit=True) as observer:
                    deadline=monotonic()+5
                    blocked=False
                    while monotonic()<deadline:
                        row=observer.execute(
                            """SELECT wait_event_type,query FROM pg_stat_activity
                               WHERE pid=%s""",(worker_pid[0],),
                        ).fetchone()
                        if row and row[0]=="Lock" and (
                            "cognitive_watermark FROM conversations" in row[1]
                        ):
                            blocked=True
                            break
                        sleep(0.025)
                    assert blocked,"cognitive commit never waited on conversation row"
                    # Prior code locked cognitive_jobs FOR UPDATE first, then
                    # waited for Conversation: this NOWAIT probe would fail.
                    with observer.transaction():
                        observer.execute(
                            """SELECT operation_id FROM cognitive_jobs
                               WHERE operation_id=%s FOR UPDATE NOWAIT""",
                            (scheduled.operation_id,),
                        ).fetchone()
                admitted=pool.submit(
                    call,dsn,schedule_cognition,platform(user),
                    conversation,instance,1,
                )
            # The explicit conversation lock has been released before
            # awaiting either concurrent transaction.
            result=committed.result(timeout=8)
            assert result.reflection_count==1
            assert admitted.result(timeout=8) is None

    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute(
            "SELECT cognitive_watermark FROM conversations WHERE conversation_id=%s",
            (conversation,),
        ).fetchone()[0]==scheduled.end_sequence
    # The P0 lease remains valid after the tested commit; complete it.
    from persona_agent.operation_control import complete_operation
    call(dsn,complete_operation,lease,result_ref=f"cognition:{lease.operation_id}")



@pytest.mark.parametrize("change",["CORRECT","EXPIRE"])
def test_cognitive_whole_range_lineage_rejects_late_work_and_preserves_history(dsn,change):
    from datetime import datetime,timedelta,timezone
    from persona_agent.cognitive_contracts import StaleCognition
    from persona_agent.cognitive_engine import list_eligible_cognitive_intentions
    from persona_agent.memory import admit_memory,amend_memory
    from test_phase2_memory import turn,candidate,correction

    user,instance,_=seed(dsn)
    conv=uuid4()
    source=turn(dsn,user,instance,conv,"My favorite drink is tea.")
    saved=call(dsn,admit_memory,actor(user),candidate(instance,conv,source))
    neutral=turn(dsn,user,instance,conv,"Garden progress was reported.")
    turns(dsn,user,instance,conv,n=2)
    scheduled=call(dsn,schedule_cognition,platform(user),conv,instance,1)
    lease=claim(dsn)
    assert lease.operation_id==scheduled.operation_id
    work=call(dsn,prepare_cognition,lease)
    assert work.turns[0]["input_text"]=="My favorite drink is tea."
    draft=CognitiveDraft(proposals=(
        CognitiveProposal(kind="HYPOTHESIS",subject="USER",
            content="The user discussed gardening.",source_turn_id=neutral.turn_id,
            evidence_quote="Garden progress",confidence=0.85),
        CognitiveProposal(kind="INTENTION",subject="CONVERSATION",
            content="Ask about garden progress.",source_turn_id=neutral.turn_id,
            evidence_quote="Garden progress",confidence=0.8,
            trigger_text="garden discussion",expiry_days=7),
    ))
    if change=="CORRECT":
        other_conv=uuid4()
        newer=turn(dsn,user,instance,other_conv,"Actually my favorite drink is coffee.")
        call(dsn,amend_memory,actor(user),correction(instance,other_conv,newer,saved.memory_id))
    else:
        with psycopg.connect(dsn,autocommit=True) as conn:
            conn.execute("UPDATE memory_records SET expires_at=%s WHERE memory_id=%s",
                         (datetime.now(timezone.utc)-timedelta(seconds=1),saved.memory_id))
    with pytest.raises(StaleCognition):
        call(dsn,commit_cognition,lease,work,draft,"stale")
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT cognitive_watermark FROM conversations WHERE conversation_id=%s",
                            (conv,)).fetchone()==(0,)
        assert conn.execute("SELECT count(*) FROM cognitive_reflections WHERE operation_id=%s",
                            (lease.operation_id,)).fetchone()==(0,)
        assert conn.execute("SELECT source_turn_ids FROM cognitive_jobs WHERE operation_id=%s",
                            (lease.operation_id,)).fetchone()==(None,)
    fresh=call(dsn,prepare_cognition,lease)
    projection=json.loads(engine_module._messages(fresh)[-1].content)
    assert projection[0]["source_omitted"] is True and projection[0]["user"]==""
    assert projection[0]["assistant"] is None
    invalid=CognitiveDraft(proposals=(CognitiveProposal(
        kind="OBSERVATION",subject="USER",content="Old evidence",
        source_turn_id=source.turn_id,evidence_quote="My favorite drink is tea",
        confidence=0.8),))
    with pytest.raises(InvalidCognitiveProposal):
        call(dsn,commit_cognition,lease,fresh,invalid,"bad-citation")
    result=call(dsn,commit_cognition,lease,fresh,draft,"fresh")
    assert result.reflection_count==2 and result.intention_count==1
    call(dsn,run_cognition,lease,FixedCognition())
    assert len(call(dsn,list_cognitive_proposals,actor(user),instance))==2
    assert len(call(dsn,list_eligible_cognitive_intentions,actor(user),instance))==1
    with psycopg.connect(dsn,autocommit=True) as conn:
        ids,digest=conn.execute(
            "SELECT source_turn_ids,source_digest FROM cognitive_jobs WHERE operation_id=%s",
            (lease.operation_id,),
        ).fetchone()
        assert source.turn_id not in ids and neutral.turn_id in ids and len(digest)==64


def test_cognitive_reflection_and_intention_invalidation_after_commit(dsn):
    from persona_agent.cognitive_engine import list_eligible_cognitive_intentions
    from persona_agent.memory import admit_memory,amend_memory
    from test_phase2_memory import turn,candidate,correction

    user,instance,alternate=seed(dsn,other=True)
    conv=uuid4()
    source=turn(dsn,user,instance,conv,"My favorite drink is tea.")
    saved=call(dsn,admit_memory,actor(user),candidate(instance,conv,source))
    neutral=turn(dsn,user,instance,conv,"Garden progress was reported.")
    turns(dsn,user,instance,conv,n=2)
    scheduled=call(dsn,schedule_cognition,platform(user),conv,instance,1)
    lease=claim(dsn)
    assert lease.operation_id==scheduled.operation_id
    work=call(dsn,prepare_cognition,lease)
    draft=CognitiveDraft(proposals=(
        CognitiveProposal(kind="HYPOTHESIS",subject="USER",
            content="The user discussed gardening and tea.",source_turn_id=neutral.turn_id,
            evidence_quote="Garden progress",confidence=0.85),
        CognitiveProposal(kind="INTENTION",subject="CONVERSATION",
            content="Ask about garden progress.",source_turn_id=neutral.turn_id,
            evidence_quote="Garden progress",confidence=0.8,
            trigger_text="garden discussion",expiry_days=7),
    ))
    call(dsn,commit_cognition,lease,work,draft,"fresh")
    call(dsn,run_cognition,lease,FixedCognition())
    assert len(call(dsn,list_cognitive_proposals,actor(user),instance))==2
    intentions=call(dsn,list_eligible_cognitive_intentions,actor(user),instance)
    assert len(intentions)==1
    intention_id=intentions[0]["intention_id"]
    # Status, expiry and review checks are independent of source lineage.
    with psycopg.connect(dsn,autocommit=True) as conn:
        conn.execute("UPDATE cognitive_intentions SET already_asked=true WHERE intention_id=%s",
                     (intention_id,))
    assert call(dsn,list_eligible_cognitive_intentions,actor(user),instance)==()
    with psycopg.connect(dsn,autocommit=True) as conn:
        conn.execute("UPDATE cognitive_intentions SET already_asked=false,expires_at=clock_timestamp()-interval '1 second' WHERE intention_id=%s",
                     (intention_id,))
    assert call(dsn,list_eligible_cognitive_intentions,actor(user),instance)==()
    with psycopg.connect(dsn,autocommit=True) as conn:
        conn.execute("UPDATE cognitive_intentions SET expires_at=clock_timestamp()+interval '7 days' WHERE intention_id=%s",
                     (intention_id,))
    assert len(call(dsn,list_eligible_cognitive_intentions,actor(user),instance))==1
    assert call(dsn,list_eligible_cognitive_intentions,actor(user),alternate)==()
    stranger,_,_=seed(dsn)
    assert call(dsn,list_eligible_cognitive_intentions,actor(stranger),instance)==()

    other_conv=uuid4()
    unrelated=turn(dsn,user,instance,other_conv,"I drive a Toyota Camry.")
    call(dsn,admit_memory,actor(user),candidate(instance,other_conv,unrelated,
        kind="FACT",predicate="car",value="Toyota Camry",quote="I drive a Toyota Camry."))
    assert len(call(dsn,list_cognitive_proposals,actor(user),instance))==2
    newer=turn(dsn,user,instance,uuid4(),"Actually my favorite drink is coffee.")
    call(dsn,amend_memory,actor(user),correction(instance,newer.conversation_id,newer,saved.memory_id))
    assert call(dsn,list_cognitive_proposals,actor(user),instance)==()
    assert call(dsn,list_eligible_cognitive_intentions,actor(user),instance)==()
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT count(*) FROM cognitive_reflections WHERE operation_id=%s",
                            (lease.operation_id,)).fetchone()==(2,)
        assert conn.execute("SELECT status FROM cognitive_intentions WHERE user_id=%s AND instance_id=%s",
                            (user,instance)).fetchone()==("PROPOSED",)
        assert conn.execute("SELECT cognitive_watermark FROM conversations WHERE conversation_id=%s",
                            (conv,)).fetchone()==(scheduled.end_sequence,)

# P3-F2.2b.3a: invited discovery consumes real committed cognition, never
# fixture-invented reflection rows or an additional ordinary-response pass.
DISCOVERY_REQUEST="Suggest a goal based on our conversation."
DISCOVERY_REPORT="I missed several study sessions because I forgot when I planned them."
DISCOVERY_OUTCOME="Keep a consistent study routine"


class DiscoveryObservationModel:
    def __init__(self,source,kind="OBSERVATION"):
        self.source=source
        self.kind=kind

    def generate(self,messages):
        return ModelReply("cognitive-discovery-observation-test",json.dumps({
            "proposals":[{
                "kind":self.kind,"subject":"USER","temporal_scope":"CURRENT",
                "content":"The user reported missed study sessions due to forgotten planned times.",
                "source_turn_id":str(self.source),"evidence_quote":DISCOVERY_REPORT,
                "confidence":0.86,"trigger_text":None,"expiry_days":None,
            }]
        }))


class DiscoveryGoalModel:
    def __init__(self,payload=None,during=None):
        self.payload=payload if payload is not None else {
            "outcome":DISCOVERY_OUTCOME,"evidence_quote":DISCOVERY_REPORT}
        self.during=during
        self.calls=0

    def generate_structured(self,messages,*,schema,max_tokens):
        self.calls+=1
        data=json.loads(messages[-1].content)
        assert data["observation_evidence_quote"]==DISCOVERY_REPORT
        assert DISCOVERY_REPORT in data["user_context"]
        assert data["request"]==DISCOVERY_REQUEST
        assert set(schema["properties"])=={"outcome","evidence_quote"}
        assert max_tokens==256
        if self.during:
            self.during()
        return ModelReply("cognitive-goal-discovery-test",json.dumps(self.payload))

    def generate(self,messages):
        raise AssertionError("discovery should use its bounded structured wire")


def discovery_discussion(dsn,*,tail="Thanks.",kind="OBSERVATION",history_model=None):
    from test_mvp06a_goal_conversation import answer,OrdinaryDiscussionModel
    user,instance,_=seed(dsn)
    conv=uuid4()
    history=[]
    for message in (
        DISCOVERY_REPORT,"My study notes are already organized.",
        "I forgot the planned times twice this week.",tail,
    ):
        request,_=answer(dsn,user,instance,conv,message,
                         model=history_model or OrdinaryDiscussionModel())
        history.append(request)
    scheduled=call(dsn,schedule_cognition,platform(user),conv,instance,1)
    assert (scheduled.start_sequence,scheduled.end_sequence)==(1,3)
    lease=claim(dsn)
    assert lease.operation_id==scheduled.operation_id
    result=call(dsn,run_cognition,lease,DiscoveryObservationModel(history[0].turn_id,kind))
    assert result.reflection_count==1 and result.intention_count==0
    reflection,=call(dsn,list_cognitive_proposals,actor(user),instance)
    return user,instance,conv,history,reflection["reflection_id"]


def test_cognitive_goal_discovery_reuses_owner_approval_and_exact_lineage(dsn):
    from test_mvp06a_goal_conversation import answer,candidates,goals,NoModel
    from persona_agent.goal_conversation_contracts import APPROVE
    from persona_agent.response_orchestrator import respond_to_user_text
    user,instance,conv,history,reflection=discovery_discussion(dsn)
    model=DiscoveryGoalModel()
    request,reply=answer(dsn,user,instance,conv,DISCOVERY_REQUEST,model=model)
    assert model.calls==1 and reply.text.startswith("Suggested goal: "+DISCOVERY_OUTCOME)
    first,=candidates(dsn,user,instance)
    assert first.cognitive_reflection_id==reflection
    assert first.cognitive_request_turn_id==request.turn_id
    assert first.source_turn_id==history[0].turn_id
    assert first.success_criterion is None and not first.approval_available
    assert goals(dsn,user,instance)==()
    with psycopg.connect(dsn,autocommit=True) as conn:
        event=conn.execute(
            """SELECT e.trust_level,e.source_id,e.payload
               FROM goal_conversation_candidates p JOIN events e ON e.event_id=p.created_event_id
               WHERE p.goal_id=%s AND p.version=1""",(first.goal_id,)).fetchone()
        assert event[:2]==("TRUSTED_PLATFORM","goal.cognitive_discovery.v1")
        assert event[2]["authorizes_execution"] is False
        ids,reusable=conn.execute(
            """SELECT source_turn_ids,reusable FROM conversation_response_raw_lineage
               WHERE response_id=%s""",(reply.response_id,)).fetchone()
        assert set(ids)=={request.turn_id,*(t.turn_id for t in history)}
        assert reusable is False
    replay=call(dsn,respond_to_user_text,actor(user),request.turn_id,NoModel())
    assert replay.replayed and replay.response_id==reply.response_id
    _,proposed=answer(dsn,user,instance,conv,"Success means finish three study sessions each week.")
    assert APPROVE in proposed.text and goals(dsn,user,instance)==()
    latest,old=candidates(dsn,user,instance)
    assert latest.cognitive_reflection_id==old.cognitive_reflection_id==reflection
    assert latest.cognitive_request_turn_id==request.turn_id and latest.approval_available
    approval,approved=answer(dsn,user,instance,conv,APPROVE)
    only,=goals(dsn,user,instance)
    assert only.goal_id==first.goal_id and only.creation_authority=="USER_APPROVED"
    assert only.desired_outcome==DISCOVERY_OUTCOME
    assert only.success_criterion=="finish three study sessions each week"
    assert call(dsn,respond_to_user_text,actor(user),approval.turn_id,NoModel()).response_id==approved.response_id
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT count(*) FROM goal_tasks WHERE user_id=%s AND instance_id=%s",
                            (user,instance)).fetchone()==(0,)
        assert conn.execute("SELECT status FROM operations WHERE user_id=%s AND instance_id=%s",
                            (user,instance)).fetchall()==[("COMPLETED",)]
        assert conn.execute("SELECT review_status FROM cognitive_reflections WHERE reflection_id=%s",
                            (reflection,)).fetchone()==("PROPOSED",)


@pytest.mark.parametrize("case",["no_range","unprocessed_correction","hypothesis","cross_conversation"])
def test_cognitive_discovery_without_eligible_observation_does_not_infer(dsn,case):
    from test_mvp06a_goal_conversation import answer,candidates,goals,NoModel
    if case=="no_range":
        user,instance,_=seed(dsn)
        conv=uuid4()
    else:
        user,instance,conv,_,_=discovery_discussion(dsn,
            tail="Actually, I no longer study." if case=="unprocessed_correction" else "Thanks.",
            kind="HYPOTHESIS" if case=="hypothesis" else "OBSERVATION")
        if case=="cross_conversation":
            conv=uuid4()
    _,reply=answer(dsn,user,instance,conv,DISCOVERY_REQUEST,model=NoModel())
    assert "don't have" in reply.text
    assert candidates(dsn,user,instance)==() and goals(dsn,user,instance)==()


@pytest.mark.parametrize("payload",[
    {"outcome":None,"evidence_quote":None},
    {"outcome":DISCOVERY_OUTCOME,"evidence_quote":"invented source"},
    {"outcome":DISCOVERY_OUTCOME,"evidence_quote":DISCOVERY_REPORT,"approved":True},
])
def test_invalid_or_abstaining_discovery_metadata_creates_no_candidate(dsn,payload):
    from test_mvp06a_goal_conversation import answer,candidates,goals
    user,instance,conv,_,_=discovery_discussion(dsn)
    model=DiscoveryGoalModel(payload)
    _,reply=answer(dsn,user,instance,conv,DISCOVERY_REQUEST,model=model)
    assert model.calls==1 and "don't have" in reply.text
    assert candidates(dsn,user,instance)==() and goals(dsn,user,instance)==()


def test_reflection_rejection_during_discovery_cannot_commit_candidate(dsn):
    from test_mvp06a_goal_conversation import answer,candidates,goals
    user,instance,conv,_,reflection=discovery_discussion(dsn)
    def retract():
        with psycopg.connect(dsn,autocommit=True) as conn:
            conn.execute("UPDATE cognitive_reflections SET review_status='REJECTED' WHERE reflection_id=%s",
                         (reflection,))
    model=DiscoveryGoalModel(during=retract)
    _,reply=answer(dsn,user,instance,conv,DISCOVERY_REQUEST,model=model)
    assert model.calls==1 and "don't have" in reply.text
    assert candidates(dsn,user,instance)==() and goals(dsn,user,instance)==()


def test_cognitive_discovery_rejection_invalidates_undelivered_offer(dsn):
    from test_mvp06a_goal_conversation import answer,goals
    from persona_agent.conversation import acknowledge_text_delivery
    from persona_agent.conversation_contracts import InvalidatedResponse
    user,instance,conv,_,reflection=discovery_discussion(dsn)
    _,reply=answer(dsn,user,instance,conv,DISCOVERY_REQUEST,model=DiscoveryGoalModel(),deliver=False)
    assert reply.text.startswith("Suggested goal:")
    with psycopg.connect(dsn,autocommit=True) as conn:
        conn.execute("UPDATE cognitive_reflections SET review_status='REJECTED' WHERE reflection_id=%s",
                     (reflection,))
    with pytest.raises(InvalidatedResponse):
        call(dsn,acknowledge_text_delivery,actor(user),reply.response_id)
    assert goals(dsn,user,instance)==()


def test_cognitive_discovery_source_withdrawal_denies_later_approval(dsn):
    from test_mvp06a_goal_conversation import answer,candidates,goals
    from persona_agent.goal_conversation_contracts import APPROVE
    from workflow_evidence_helpers import link_memory,invalidate
    user,instance,conv,history,_=discovery_discussion(dsn)
    saved=link_memory(dsn,user,instance,conv,history[1].turn_id)
    _,reply=answer(dsn,user,instance,conv,DISCOVERY_REQUEST,model=DiscoveryGoalModel())
    assert reply.text.startswith("Suggested goal:")
    answer(dsn,user,instance,conv,"Success means finish three study sessions each week.")
    invalidate(dsn,user,instance,saved,"EXPIRE")
    latest,_=candidates(dsn,user,instance)
    assert not latest.approval_available
    _,reply=answer(dsn,user,instance,conv,APPROVE)
    assert "no current goal proposal" in reply.text and goals(dsn,user,instance)==()


def test_approved_cognitive_goal_reappraisal_after_reflection_rejection(dsn):
    from test_mvp06a_goal_conversation import answer,goals
    from persona_agent.goal_conversation_contracts import APPROVE
    from test_phase3_goals import alignment_projection
    user,instance,conv,_,reflection=discovery_discussion(dsn)
    answer(dsn,user,instance,conv,DISCOVERY_REQUEST,model=DiscoveryGoalModel())
    answer(dsn,user,instance,conv,"Success means finish three study sessions each week.")
    answer(dsn,user,instance,conv,APPROVE)
    goal,=goals(dsn,user,instance)
    assert alignment_projection(dsn,user,instance,goal.goal_id)[:2]==("ELIGIBLE","VALIDATED")
    with psycopg.connect(dsn,autocommit=True) as conn:
        conn.execute("UPDATE cognitive_reflections SET review_status='REJECTED' WHERE reflection_id=%s",
                     (reflection,))
    assert alignment_projection(dsn,user,instance,goal.goal_id)[:2]==("REVIEW","SOURCE_UNVERIFIED")
    assert goals(dsn,user,instance)[0].status=="ACTIVE"

# P3-F2.2b.3b: ordinary foreground response with an optional qualified
# cognitive offer. Reuse real leased cognition and existing Goal approval.
PROACTIVE_REPORT="I still miss study sessions."
PROACTIVE_REPLY="That sounds frustrating to keep dealing with."
PROACTIVE_USER_CONTEXT=[
    DISCOVERY_REPORT,
    "My study notes are already organized.",
    "I forgot the planned times twice this week.",
    "Thanks.",
]


class NeutralHistoryModel:
    def generate(self,messages):
        return ModelReply("neutral-history","I hear you.")


class ProactiveGoalModel:
    def __init__(self,*,quote=DISCOVERY_REPORT,reply=PROACTIVE_REPLY,during=None):
        self.quote=quote
        self.reply=reply
        self.during=during
        self.proactive_calls=0
        self.plain_calls=0
        self.proactive_messages=None

    def generate(self,messages):
        self.plain_calls+=1
        return ModelReply("ordinary-response-test",self.reply)

    def generate_with_cognitive_goal_suggestion(self,messages):
        from persona_agent.cognitive_goal_contracts import CognitiveGoalDraft
        self.proactive_calls+=1
        self.proactive_messages=messages
        assert messages[-1].content==PROACTIVE_REPORT
        assert "Optional cognitive Goal discovery evidence" in messages[0].content
        evidence=json.loads(messages[0].content.split(
            "constraints omitted from ordinary history): ",1)[1])
        assert evidence["user_context"]==PROACTIVE_USER_CONTEXT
        assert evidence["observation_evidence_quote"]==DISCOVERY_REPORT
        if self.during:
            self.during()
        draft=(CognitiveGoalDraft(outcome=DISCOVERY_OUTCOME,evidence_quote=self.quote)
               if self.quote is not None else None)
        return ModelReply("cognitive-proactive-test",self.reply,cognitive_goal_draft=draft)


def proactive_discussion(dsn,**kwargs):
    return discovery_discussion(dsn,history_model=NeutralHistoryModel(),**kwargs)


def test_proactive_cognitive_offer_preserves_ordinary_reply_and_requires_approval(dsn):
    from test_mvp06a_goal_conversation import answer,candidates,goals,NoModel
    from persona_agent.goal_conversation_contracts import APPROVE
    from persona_agent.response_orchestrator import respond_to_user_text
    user,instance,conv,history,reflection=proactive_discussion(dsn)
    model=ProactiveGoalModel()
    request,reply=answer(dsn,user,instance,conv,PROACTIVE_REPORT,model=model)
    assert (model.proactive_calls,model.plain_calls)==(1,0)
    assert reply.text.startswith(PROACTIVE_REPLY+"\n\nSuggested goal: "+DISCOVERY_OUTCOME)
    assert APPROVE not in reply.text
    first,=candidates(dsn,user,instance)
    assert first.cognitive_proactive and first.cognitive_reflection_id==reflection
    assert first.cognitive_request_turn_id==request.turn_id
    assert first.success_criterion is None and not first.approval_available
    assert goals(dsn,user,instance)==()
    with psycopg.connect(dsn,autocommit=True) as conn:
        prefix,origin,authority=conn.execute(
            """SELECT p.cognitive_offer_prefix,e.payload->>'origin_kind',
                      e.payload->>'authorizes_execution'
               FROM goal_conversation_candidates p JOIN events e ON e.event_id=p.created_event_id
               WHERE p.goal_id=%s AND p.version=1""",(first.goal_id,)).fetchone()
        assert (prefix,origin,authority)==(PROACTIVE_REPLY,"COGNITIVE_PROACTIVE","false")
        ids,reusable=conn.execute(
            "SELECT source_turn_ids,reusable FROM conversation_response_raw_lineage WHERE response_id=%s",
            (reply.response_id,)).fetchone()
        assert set(ids)=={request.turn_id,*(t.turn_id for t in history)}
        assert reusable is False
    replay=call(dsn,respond_to_user_text,actor(user),request.turn_id,NoModel())
    assert replay.replayed and replay.response_id==reply.response_id
    _,proposed=answer(dsn,user,instance,conv,"Success means finish three study sessions each week.")
    assert APPROVE in proposed.text and goals(dsn,user,instance)==()
    latest,old=candidates(dsn,user,instance)
    assert latest.cognitive_proactive and old.cognitive_proactive and latest.approval_available
    assert latest.cognitive_request_turn_id==request.turn_id
    answer(dsn,user,instance,conv,APPROVE)
    only,=goals(dsn,user,instance)
    assert only.goal_id==first.goal_id and only.creation_authority=="USER_APPROVED"
    assert only.desired_outcome==DISCOVERY_OUTCOME
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT count(*) FROM goal_tasks WHERE user_id=%s AND instance_id=%s",
                            (user,instance)).fetchone()==(0,)
        assert conn.execute("SELECT status FROM operations WHERE user_id=%s AND instance_id=%s",
                            (user,instance)).fetchall()==[("COMPLETED",)]


@pytest.mark.parametrize("quote,reply",[
    (None,PROACTIVE_REPLY),("invented evidence",PROACTIVE_REPLY),
    (DISCOVERY_REPORT,"What usually gets in the way?"),
])
def test_proactive_abstention_keeps_natural_response_without_candidate(dsn,quote,reply):
    from test_mvp06a_goal_conversation import answer,candidates,goals
    user,instance,conv,_,_=proactive_discussion(dsn)
    model=ProactiveGoalModel(quote=quote,reply=reply)
    _,result=answer(dsn,user,instance,conv,PROACTIVE_REPORT,model=model)
    assert (model.proactive_calls,model.plain_calls)==(1,0)
    assert result.text==reply
    assert candidates(dsn,user,instance)==() and goals(dsn,user,instance)==()


@pytest.mark.parametrize("case",["no_range","unrelated","unprocessed_correction","hypothesis","boundary"])
def test_proactive_timing_gate_keeps_ordinary_model_route(dsn,case):
    from test_mvp06a_goal_conversation import answer,candidates,goals
    message=PROACTIVE_REPORT
    if case=="no_range":
        user,instance,_=seed(dsn)
        conv=uuid4()
    else:
        user,instance,conv,_,_=proactive_discussion(dsn,
            tail="Actually, I no longer study." if case=="unprocessed_correction" else "Thanks.",
            kind="HYPOTHESIS" if case=="hypothesis" else "OBSERVATION")
        if case=="unrelated":
            message="I keep forgetting my grocery list."
        if case=="boundary":
            from test_phase2_affect import preference
            quote="Please don't send proactive messages."
            evidence=call(dsn,ingest_text,actor(user),TextInputCommand(
                conversation_id=uuid4(),instance_id=instance,expected_generation=1,
                idempotency_key=str(uuid4()),text=quote))
            preference(dsn,user,instance,evidence,quote,key="PROACTIVE_MESSAGES",value="DISALLOW")
    model=ProactiveGoalModel()
    _,result=answer(dsn,user,instance,conv,message,model=model)
    assert (model.proactive_calls,model.plain_calls)==(0,1)
    assert result.text==PROACTIVE_REPLY
    assert candidates(dsn,user,instance)==() and goals(dsn,user,instance)==()


def test_declined_proactive_offer_suppresses_later_opportunities(dsn):
    from test_mvp06a_goal_conversation import answer,candidates,goals
    from persona_agent.goal_conversation_contracts import REJECT
    from persona_agent.cognitive_goal_discovery import proactive_offer_allowed
    from psycopg.rows import dict_row
    user,instance,conv,_,_=proactive_discussion(dsn)
    def allowed():
        with psycopg.connect(dsn,autocommit=True,row_factory=dict_row) as conn:
            return proactive_offer_allowed(conn.cursor(),user,instance,conv,uuid4())
    assert allowed()
    _,reply=answer(dsn,user,instance,conv,PROACTIVE_REPORT,model=ProactiveGoalModel())
    assert "Suggested goal:" in reply.text
    answer(dsn,user,instance,conv,REJECT)
    assert candidates(dsn,user,instance)[0].status=="REJECTED"
    assert not allowed() and goals(dsn,user,instance)==()


def test_retracted_reflection_during_proactive_inference_retries_ordinary_response(dsn):
    from test_mvp06a_goal_conversation import answer,candidates,goals
    user,instance,conv,_,reflection=proactive_discussion(dsn)
    def retract():
        with psycopg.connect(dsn,autocommit=True) as conn:
            conn.execute("UPDATE cognitive_reflections SET review_status='REJECTED' WHERE reflection_id=%s",
                         (reflection,))
    model=ProactiveGoalModel(during=retract)
    _,reply=answer(dsn,user,instance,conv,PROACTIVE_REPORT,model=model)
    assert (model.proactive_calls,model.plain_calls)==(1,1)
    assert reply.text==PROACTIVE_REPLY
    assert candidates(dsn,user,instance)==() and goals(dsn,user,instance)==()

def test_proactive_discovery_includes_complete_source_with_one_turn_window(dsn):
    """The ordinary history window must not silently narrow discovery evidence."""
    from persona_agent.conversation import respond_to_text
    from test_mvp06a_goal_conversation import candidates,goals,helpers
    _,_,_,turn=helpers()
    user,instance,conv,history,reflection=proactive_discussion(dsn)
    request=turn(dsn,user,instance,conv,PROACTIVE_REPORT)
    model=ProactiveGoalModel()
    reply=call(dsn,respond_to_text,actor(user),request.turn_id,model,
               adaptive_goal_dialogue=True,max_turns=1,max_context_chars=12000)
    assert (model.proactive_calls,model.plain_calls)==(1,0)
    # None of the earlier statements are in ordinary user messages. The
    # model's assertion above verifies all four in the evidence block.
    assert [m.content for m in model.proactive_messages if m.role=="user"]==[PROACTIVE_REPORT]
    assert reply.text.startswith(PROACTIVE_REPLY+"\n\nSuggested goal:")
    first,=candidates(dsn,user,instance)
    assert first.cognitive_reflection_id==reflection
    assert goals(dsn,user,instance)==()
    with psycopg.connect(dsn,autocommit=True) as conn:
        ids,reusable=conn.execute(
            "SELECT source_turn_ids,reusable FROM conversation_response_raw_lineage WHERE response_id=%s",
            (reply.response_id,)).fetchone()
        assert set(ids)=={request.turn_id,*(t.turn_id for t in history)}
        assert reusable is False


def test_proactive_full_source_block_is_atomic_against_context_budget(dsn):
    """A budget fitting the quote alone is not sufficient for discovery."""
    from persona_agent.conversation import prepare_text_context
    from persona_agent.cognitive_goal_discovery import prepare_proactive_context
    from test_mvp06a_goal_conversation import candidates,goals,helpers
    _,_,_,turn=helpers()
    user,instance,conv,_,_=proactive_discussion(dsn)
    request=turn(dsn,user,instance,conv,PROACTIVE_REPORT)
    base=call(dsn,prepare_text_context,actor(user),request.turn_id,
              max_turns=1,max_context_chars=12000)
    enriched=call(dsn,prepare_proactive_context,actor(user),base,max_context_chars=12000)
    assert enriched.cognitive_goal_source is not None
    assert list(enriched.cognitive_goal_source.user_context)==PROACTIVE_USER_CONTEXT
    evidence=json.loads(enriched.messages[0].content.split(
        "constraints omitted from ordinary history): ",1)[1])
    assert evidence["user_context"]==PROACTIVE_USER_CONTEXT
    full_size=sum(len(m.content) for m in enriched.messages)
    # Precisely one character too small: no partial evidence, altered
    # messages, cognitive fence, or candidate may survive the rejection.
    rejected=call(dsn,prepare_proactive_context,actor(user),base,
                  max_context_chars=full_size-1)
    assert rejected is base
    assert rejected.cognitive_goal_source is None and rejected.cognitive_goal_fence is None
    assert rejected.messages==base.messages and rejected.raw_context_fence==base.raw_context_fence
    exact=call(dsn,prepare_proactive_context,actor(user),base,max_context_chars=full_size)
    assert exact.messages==enriched.messages
    assert exact.cognitive_goal_source==enriched.cognitive_goal_source
    assert candidates(dsn,user,instance)==() and goals(dsn,user,instance)==()
