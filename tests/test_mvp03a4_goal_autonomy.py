"""MVP-03A.4: real PostgreSQL P2 READY epoch and Goal-owner admissions."""
import json
from uuid import uuid4
import pytest
psycopg=pytest.importorskip("psycopg")

import test_phase3_goals as goals
from test_phase4_autonomy import ready
from test_phase4_preparation import (
    call,FastResponse,user_actor,configure_resource_pool,
)
from persona_agent.conversation import (
    respond_to_text,acknowledge_text_delivery,
)
from persona_agent.conversation_contracts import ModelReply
from persona_agent.goal_autonomy import (
    schedule_goal_evaluation,run_goal_evaluation_scan,
    run_one_goal_evaluation,
)
from persona_agent.goal_autonomy_contracts import (
    GOAL_EVALUATION_OPERATION,GOAL_EVALUATION_CAPABILITY,
)
from persona_agent.goal_decomposition import propose_derived_subgoal
from persona_agent.goal_decomposition_contracts import ProposeDerivedSubgoalCommand
from persona_agent.lifecycle import TrustedPlatformActor
from persona_agent.operation_contracts import (
    EffectClass,EnqueueOperation,Origin,Policy,Priority,
)
from persona_agent.operation_scheduler import (
    enqueue_operation,claim_operation,
)
from persona_agent.runtime import PermissionDenied,StaleSelection


def stage_actor(user):
    return TrustedPlatformActor(user_id=user,source_id="goal.autonomy.scheduler")


def closed_goal(dsn,monkeypatch):
    # Actually deliver the approved user's goal turn, so the P4 preparation
    # barrier can process a truthful source rather than bypassing watermarks.
    old=goals.turn
    def close(*args,**kwargs):
        source=old(*args,**kwargs)
        result=call(
            dsn,respond_to_text,user_actor(args[1]),source.turn_id,
            FastResponse(),
        )
        call(dsn,acknowledge_text_delivery,user_actor(args[1]),
             result.response_id)
        return source
    monkeypatch.setattr(goals,"turn",close)
    call(dsn,configure_resource_pool,"cognition.llm",
         capacity_units=3,p0_reserved_units=1)
    user,instance,_,root=goals.approved_book_goal(dsn)
    return user,instance,root


class OpportunityModel:
    def __init__(self,candidate=None,callback=None):
        self.candidate=candidate
        self.callback=callback
        self.calls=0

    def generate(self,messages):
        self.calls+=1
        assert len(messages)==2
        assert messages[0].role=="system"
        data=json.loads(messages[1].content)
        assert data["approved_goal"]["desired_outcome"]=="Read 3 books per month"
        if self.callback:
            self.callback()
        return ModelReply(model_id="goal-opportunity-fake",
                          text=json.dumps({"candidate":self.candidate}))


def outcome(*,title="Read regularly",desired="Read 1 book per month",
            criterion="Read at least 1 book per month"):
    return dict(
        title=title,desired_outcome=desired,
        success_criterion=criterion,horizon="SHORT",
        contribution_note="Lower count supports the approved monthly target",
    )


def test_goal_autonomy_requires_ready_background_epoch(dsn,monkeypatch):
    user,instance,root=closed_goal(dsn,monkeypatch)
    with pytest.raises(StaleSelection):
        call(dsn,schedule_goal_evaluation,
             stage_actor(user),instance,1)
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute(
            "SELECT count(*) FROM goal_autonomy_jobs WHERE user_id=%s",
            (user,),
        ).fetchone()[0]==0


def test_ready_epoch_stages_and_executes_one_p0_goal_operation(dsn,monkeypatch):
    user,instance,root=closed_goal(dsn,monkeypatch)
    ready(dsn,user,instance)
    staged=call(dsn,schedule_goal_evaluation,
                stage_actor(user),instance,1)
    assert staged.goal_id==root
    again=call(dsn,schedule_goal_evaluation,
               stage_actor(user),instance,1)
    assert again.operation_id==staged.operation_id and again.replayed
    with psycopg.connect(dsn,autocommit=True) as conn:
        op=conn.execute(
            """SELECT operation_type,origin,priority_class,execution_policy,
                      effect_class,task_id,background_epoch
               FROM operations WHERE operation_id=%s""",
            (staged.operation_id,),
        ).fetchone()
        assert op==(GOAL_EVALUATION_OPERATION,"GOAL","P2",
                    "BACKGROUND_RESUMABLE","NONE",None,1)
    model=OpportunityModel(outcome())
    assert call(dsn,run_one_goal_evaluation,model,
                worker_id="mvp03a4")== "PROPOSED"
    assert model.calls==1
    created=call(dsn,goals.list_goals,goals.actor(user),instance)
    assert len(created)==2
    child=next(g for g in created if g.goal_id!=root)
    assert child.creation_authority=="DELEGATED_VERIFIED"
    assert child.parent_goal_id==root
    assert child.success_criterion=="Read at least 1 book per month"
    assert next(g for g in created if g.goal_id==root).desired_outcome=="Read 3 books per month"
    assert call(dsn,run_one_goal_evaluation,model,worker_id="mvp03a4") is None
    assert call(dsn,schedule_goal_evaluation,
                stage_actor(user),instance,1) is None
    with psycopg.connect(dsn,autocommit=True) as conn:
        row=conn.execute(
            """SELECT status,proposal_id,proposed_goal_id,model_id
               FROM goal_autonomy_jobs WHERE operation_id=%s""",
            (staged.operation_id,),
        ).fetchone()
        assert row[0]=="PROPOSED"
        assert row[1] is not None and row[2]==child.goal_id
        assert row[3]=="goal-opportunity-fake"
        assert conn.execute(
            "SELECT status FROM operations WHERE operation_id=%s",
            (staged.operation_id,),
        ).fetchone()[0]=="COMPLETED"


def test_unprovable_model_candidate_is_only_pending_review(dsn,monkeypatch):
    user,instance,root=closed_goal(dsn,monkeypatch)
    ready(dsn,user,instance)
    assert len(call(dsn,run_goal_evaluation_scan,limit=32))>=1
    model=OpportunityModel(outcome(
        title="Daily reading",
        desired="Read 15 pages per day",
        criterion="Read at least 15 pages per day",
    ))
    from persona_agent.diagnostics import DiagnosticBuffer,Severity
    from persona_agent.diagnostic_collection import collect_diagnostics
    from persona_agent.inspection_views import trace_operation
    from test_p35_f2a_developer_cli import credential
    from test_p35_f1_inspection import operator
    buffer=DiagnosticBuffer(minimum_level=Severity.DEBUG)
    assert call(dsn,run_one_goal_evaluation,model,worker_id="mvp03a4-pending",diagnostics=buffer)=="PROPOSED"
    with psycopg.connect(dsn,autocommit=True) as conn:
        operation=conn.execute("SELECT operation_id FROM goal_autonomy_jobs WHERE goal_id=%s",(root,)).fetchone()[0]
    call(dsn,collect_diagnostics,operator(user),instance,buffer,limit=200)
    token=credential(dsn,user,instance)
    diagnostic=call(dsn,trace_operation,token.token,instance,operation)
    records=diagnostic["diagnostics"]["records"]
    assert any(r["code"]=="GOAL_EVALUATION_RESULT" and r["processing_decision"]=="PROPOSAL_PENDING_REVIEW" for r in records)
    assert any(r["code"]=="OPERATION_FINISHED" for r in records)
    assert diagnostic["goal_evaluation_job"]["proposal_status"]=="PENDING_REVIEW"
    assert "Read 15 pages" not in repr(diagnostic)
    assert len(call(dsn,goals.list_goals,goals.actor(user),instance))==1
    pending=call(dsn,goals.list_goals,goals.actor(user),instance)
    assert pending[0].goal_id==root
    with psycopg.connect(dsn,autocommit=True) as conn:
        proposal=conn.execute(
            """SELECT p.status,p.decision_method FROM goal_subgoal_proposals p
               JOIN goal_autonomy_jobs j ON j.proposal_id=p.proposal_id
               WHERE j.user_id=%s AND j.instance_id=%s""",
            (user,instance),
        ).fetchone()
        assert proposal==("PENDING_REVIEW","REVIEW_REQUIRED")


def test_no_opportunity_marks_job_complete_without_subgoal(dsn,monkeypatch):
    user,instance,root=closed_goal(dsn,monkeypatch)
    ready(dsn,user,instance)
    call(dsn,schedule_goal_evaluation,stage_actor(user),instance,1)
    model=OpportunityModel(None)
    assert call(dsn,run_one_goal_evaluation,model,worker_id="mvp03a4-none")=="NO_PROPOSAL"
    assert len(call(dsn,goals.list_goals,goals.actor(user),instance))==1
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute(
            "SELECT status FROM goal_autonomy_jobs WHERE goal_id=%s",
            (root,),
        ).fetchone()[0]=="NO_PROPOSAL"


def test_unstaged_goal_p2_cannot_be_enqueued(dsn,monkeypatch):
    user,instance,root=closed_goal(dsn,monkeypatch)
    ready(dsn,user,instance)
    from persona_agent.goal_autonomy_contracts import GOAL_EVALUATION_RESOURCE
    command=EnqueueOperation(
        operation_id=uuid4(),instance_id=instance,expected_generation=1,
        idempotency_key="forged-goal-stage",
        operation_type=GOAL_EVALUATION_OPERATION,origin=Origin.GOAL,
        execution_policy=Policy.BACKGROUND_RESUMABLE,
        priority_class=Priority.P2,effect_class=EffectClass.NONE,
        resources={GOAL_EVALUATION_RESOURCE:1},
        capabilities=(GOAL_EVALUATION_CAPABILITY,),
        concurrency_group=f"goal.evaluation:{instance}",
    )
    with pytest.raises(PermissionDenied):
        call(dsn,enqueue_operation,stage_actor(user),command)
    assert len(call(dsn,goals.list_goals,goals.actor(user),instance))==1


def test_foreground_return_during_goal_model_aborts_unapproved_write(dsn,monkeypatch):
    from persona_agent.lifecycle import (
        record_primary_activity,PrimaryActivityCommand,
    )
    from persona_agent.operation_contracts import StaleOperation
    user,instance,root=closed_goal(dsn,monkeypatch)
    ready(dsn,user,instance)
    call(dsn,schedule_goal_evaluation,stage_actor(user),instance,1)
    def user_return():
        call(dsn,record_primary_activity,user_actor(user),
             PrimaryActivityCommand(
                 instance_id=instance,expected_generation=1,
                 idempotency_key=str(uuid4()),
             ))
    model=OpportunityModel(outcome(),callback=user_return)
    with pytest.raises((StaleOperation,StaleSelection,PermissionDenied)):
        call(dsn,run_one_goal_evaluation,model,worker_id="mvp03a4-return")
    assert model.calls==1
    assert len(call(dsn,goals.list_goals,goals.actor(user),instance))==1
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute(
            "SELECT count(*) FROM goal_subgoal_proposals WHERE parent_goal_id=%s",
            (root,),
        ).fetchone()[0]==0


def prioritize_goal_operation(dsn,operation_id):
    """Put this fixture's P2 job ahead of unrelated shared-DB jobs."""
    with psycopg.connect(dsn,autocommit=True) as conn:
        conn.execute(
            "UPDATE operations SET eligible_at='1970-01-01T00:00:00+00'::timestamptz "
            "WHERE operation_id=%s AND status IN ('QUEUED','RETRY_WAIT')",
            (operation_id,),
        )


def test_capacity_pressure_does_not_abort_other_ready_epochs(dsn,monkeypatch):
    import persona_agent.goal_autonomy as autonomy
    from persona_agent.operation_contracts import ResourceUnavailable
    first_user,first_instance,first_root=closed_goal(dsn,monkeypatch)
    ready(dsn,first_user,first_instance)
    monkeypatch.undo()
    second_user,second_instance,second_root=closed_goal(dsn,monkeypatch)
    ready(dsn,second_user,second_instance)
    original=autonomy.schedule_goal_evaluation
    visited=[]
    def admission(connection,actor,instance_id,epoch):
        visited.append(actor.user_id)
        if actor.user_id==first_user:
            raise ResourceUnavailable("P2 capacity currently full")
        # Other tests share this PostgreSQL database: don't add unrelated
        # operations merely by scanning existing READY epochs.
        if actor.user_id!=second_user:
            return None
        return original(connection,actor,instance_id,epoch)
    monkeypatch.setattr(autonomy,"schedule_goal_evaluation",admission)
    scheduled=call(dsn,autonomy.run_goal_evaluation_scan,limit=24)
    assert first_user in visited and second_user in visited
    assert any(item.goal_id==second_root for item in scheduled)
    assert not any(item.goal_id==first_root for item in scheduled)
    ours=next(item for item in scheduled if item.goal_id==second_root)
    prioritize_goal_operation(dsn,ours.operation_id)
    assert call(dsn,run_one_goal_evaluation,OpportunityModel(None),
                worker_id="capacity-cleanup")=="NO_PROPOSAL"
    # Retire the intentionally capacity-rejected READY epoch from this test:
    # its user returned before any Goal operation was admitted.
    from persona_agent.lifecycle import record_primary_activity,PrimaryActivityCommand
    call(dsn,record_primary_activity,user_actor(first_user),
         PrimaryActivityCommand(
             instance_id=first_instance,expected_generation=1,
             idempotency_key=str(uuid4()),
         ))


def test_model_transport_failure_retries_and_releases_resources(dsn,monkeypatch):
    from persona_agent.conversation_contracts import ModelUnavailable
    from persona_agent.goal_autonomy_worker import run_goal_evaluation_tick
    user,instance,root=closed_goal(dsn,monkeypatch)
    ready(dsn,user,instance)
    class UnavailableModel:
        def generate(self,messages):
            raise ModelUnavailable("local provider unavailable")
    staged=call(dsn,schedule_goal_evaluation,stage_actor(user),instance,1)
    prioritize_goal_operation(dsn,staged.operation_id)
    # Only expose this test's stage to the tick; capacity and fairness are
    # exercised separately, with no accidental global scan side effects.
    import persona_agent.goal_autonomy_worker as worker
    monkeypatch.setattr(worker,"run_goal_evaluation_scan",
                        lambda connection,limit: (staged,))
    seen,executed=call(dsn,run_goal_evaluation_tick,UnavailableModel())
    assert seen==(staged,) and executed is None
    op_id=staged.operation_id
    with psycopg.connect(dsn,autocommit=True) as conn:
        op=conn.execute(
            "SELECT status,attempt_count FROM operations WHERE operation_id=%s",
            (op_id,),
        ).fetchone()
        assert op==("RETRY_WAIT",1)
        assert conn.execute(
            "SELECT count(*) FROM operation_resource_reservations WHERE operation_id=%s",
            (op_id,),
        ).fetchone()[0]==0
        conn.execute(
            "UPDATE operations SET eligible_at='1970-01-01T00:00:00+00'::timestamptz WHERE operation_id=%s",
            (op_id,),
        )
    model=OpportunityModel(outcome())
    assert call(dsn,run_goal_evaluation_tick,model,worker_id="retry-worker")[1]=="PROPOSED"
    assert len(call(dsn,goals.list_goals,goals.actor(user),instance))==2


def test_candidate_finalization_rolls_back_atomically(dsn,monkeypatch):
    import persona_agent.goal_autonomy as autonomy
    user,instance,root=closed_goal(dsn,monkeypatch)
    ready(dsn,user,instance)
    staged=call(dsn,schedule_goal_evaluation,stage_actor(user),instance,1)
    prioritize_goal_operation(dsn,staged.operation_id)
    original=autonomy._finalize_goal_evaluation_locked
    def crash_before_finalization(*args,**kwargs):
        raise RuntimeError("simulated crash after Goal mutation")
    monkeypatch.setattr(autonomy,"_finalize_goal_evaluation_locked",crash_before_finalization)
    with pytest.raises(RuntimeError):
        call(dsn,run_one_goal_evaluation,OpportunityModel(outcome()),
             worker_id="rollback-worker")
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute(
            "SELECT count(*) FROM goal_subgoal_proposals WHERE parent_goal_id=%s",
            (root,),
        ).fetchone()[0]==0
        assert conn.execute(
            "SELECT status FROM goal_autonomy_jobs WHERE operation_id=%s",
            (staged.operation_id,),
        ).fetchone()[0]=="STAGED"
        assert conn.execute(
            "SELECT status FROM operations WHERE operation_id=%s",
            (staged.operation_id,),
        ).fetchone()[0]=="RETRY_WAIT"
        conn.execute(
            "UPDATE operations SET eligible_at='1970-01-01T00:00:00+00'::timestamptz WHERE operation_id=%s",
            (staged.operation_id,),
        )
    monkeypatch.setattr(autonomy,"_finalize_goal_evaluation_locked",original)
    assert call(dsn,run_one_goal_evaluation,OpportunityModel(outcome()),
                worker_id="after-rollback")=="PROPOSED"
    assert len(call(dsn,goals.list_goals,goals.actor(user),instance))==2


def test_no_proposal_result_is_atomic_with_p0_completion(dsn,monkeypatch):
    import persona_agent.goal_autonomy as autonomy
    user,instance,root=closed_goal(dsn,monkeypatch)
    ready(dsn,user,instance)
    staged=call(dsn,schedule_goal_evaluation,stage_actor(user),instance,1)
    prioritize_goal_operation(dsn,staged.operation_id)
    original=autonomy.event_for
    def fail_event(*args,**kwargs):
        raise RuntimeError("simulated completion interruption")
    monkeypatch.setattr(autonomy,"event_for",fail_event)
    with pytest.raises(RuntimeError):
        call(dsn,run_one_goal_evaluation,OpportunityModel(None),
             worker_id="none-rollback")
    monkeypatch.setattr(autonomy,"event_for",original)
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute(
            "SELECT status FROM goal_autonomy_jobs WHERE operation_id=%s",
            (staged.operation_id,),
        ).fetchone()[0]=="STAGED"
        assert conn.execute(
            "SELECT status FROM operations WHERE operation_id=%s",
            (staged.operation_id,),
        ).fetchone()[0]=="RETRY_WAIT"
        conn.execute(
            "UPDATE operations SET eligible_at='1970-01-01T00:00:00+00'::timestamptz WHERE operation_id=%s",
            (staged.operation_id,),
        )
    assert call(dsn,run_one_goal_evaluation,OpportunityModel(None),
                worker_id="none-cleanup")=="NO_PROPOSAL"


def test_expired_lease_after_ancestry_lock_cannot_commit(dsn,monkeypatch):
    import persona_agent.goal_planning as planning
    user,instance,root=closed_goal(dsn,monkeypatch)
    ready(dsn,user,instance)
    staged=call(dsn,schedule_goal_evaluation,stage_actor(user),instance,1)
    prioritize_goal_operation(dsn,staged.operation_id)
    original=planning.prepare_legacy_admission
    def expire_after_lock(cur,actor,instance_id,parent_id,*,write):
        prepared=original(cur,actor,instance_id,parent_id,write=write)
        if write:
            cur.execute(
                "UPDATE operations SET lease_until=clock_timestamp()-interval '1 second' WHERE operation_id=%s",
                (staged.operation_id,),
            )
        return prepared
    monkeypatch.setattr(planning,"prepare_legacy_admission",expire_after_lock)
    from persona_agent.operation_contracts import StaleOperation
    with pytest.raises(StaleOperation):
        call(dsn,run_one_goal_evaluation,OpportunityModel(outcome()),
             worker_id="expired-lock")
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute(
            "SELECT count(*) FROM goal_subgoal_proposals WHERE parent_goal_id=%s",
            (root,),
        ).fetchone()[0]==0
        assert conn.execute(
            "SELECT status FROM goal_autonomy_jobs WHERE operation_id=%s",
            (staged.operation_id,),
        ).fetchone()[0]=="STAGED"
    # Do not strand the retry in the shared integration database.
    monkeypatch.setattr(planning,"prepare_legacy_admission",original)
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute(
            "SELECT status FROM operations WHERE operation_id=%s",
            (staged.operation_id,),
        ).fetchone()[0]=="RETRY_WAIT"
        conn.execute(
            "UPDATE operations SET eligible_at='1970-01-01T00:00:00+00'::timestamptz WHERE operation_id=%s",
            (staged.operation_id,),
        )
    assert call(dsn,run_one_goal_evaluation,OpportunityModel(None),
                worker_id="expiry-cleanup")=="NO_PROPOSAL"


def test_goal_evaluation_stops_at_existing_user_task(dsn,monkeypatch):
    from persona_agent.goal_cycle import read_recurring_goal
    from persona_agent.task_contracts import CreateRecurringTaskCommand,task_approval_phrase
    from persona_agent.task_state import create_task
    user,instance,root=closed_goal(dsn,monkeypatch)
    with psycopg.connect(dsn,autocommit=True) as conn:
        draft=read_recurring_goal(conn,user_actor(user),instance,root).next_task
        conversation=conn.execute(
            "SELECT source_conversation_id FROM goal_records WHERE goal_id=%s",(root,)
        ).fetchone()[0]
    message="Please create this reading occurrence task."
    source=goals.turn(dsn,user,instance,conversation,message)
    command=CreateRecurringTaskCommand(
        instance_id=instance,expected_generation=1,idempotency_key=str(uuid4()),
        conversation_id=conversation,evidence_turn_id=source.turn_id,evidence_quote=message,
        task_id=uuid4(),**draft.model_dump(),
    )
    approval=goals.turn(dsn,user,instance,conversation,task_approval_phrase(command))
    call(dsn,create_task,user_actor(user),command.model_copy(update={"approval_turn_id":approval.turn_id}))
    ready(dsn,user,instance)
    assert call(dsn,schedule_goal_evaluation,stage_actor(user),instance,1) is None
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute(
            "SELECT count(*) FROM goal_autonomy_jobs WHERE user_id=%s AND instance_id=%s",
            (user,instance),
        ).fetchone()==(0,)


@pytest.mark.parametrize("candidate", [None,outcome()])
def test_goal_worker_withdrawal_during_inference_rolls_back_result(dsn,monkeypatch,candidate):
    from persona_agent.goal_contracts import RecordGoalEvidenceCommand
    from persona_agent.goal_state import record_goal_evidence
    from persona_agent.runtime import VersionConflict
    from workflow_evidence_helpers import link_memory,invalidate
    user,instance,root=closed_goal(dsn,monkeypatch)
    conv=uuid4()
    source=goals.turn(dsn,user,instance,conv,"I finished reading a chapter today.")
    call(dsn,record_goal_evidence,goals.actor(user),RecordGoalEvidenceCommand(
        instance_id=instance,expected_generation=1,idempotency_key=uuid4().hex,
        conversation_id=conv,evidence_turn_id=source.turn_id,
        evidence_quote="I finished reading a chapter today.",
        goal_id=root,expected_goal_version=1,evidence_kind="SUCCESS_REPORTED",evidence_id=uuid4(),
    ))
    saved=link_memory(dsn,user,instance,conv,source.turn_id)
    ready(dsn,user,instance)
    staged=call(dsn,schedule_goal_evaluation,stage_actor(user),instance,1)
    prioritize_goal_operation(dsn,staged.operation_id)
    model=OpportunityModel(candidate,callback=lambda:invalidate(dsn,user,instance,saved,"EXPIRE"))
    with pytest.raises(VersionConflict,match="evidence invalidated"):
        call(dsn,run_one_goal_evaluation,model,worker_id="withdrawn-goal-evidence")
    assert model.calls==1
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT status FROM goal_autonomy_jobs WHERE operation_id=%s",
                            (staged.operation_id,)).fetchone()==("STAGED",)
        assert conn.execute("SELECT count(*) FROM goal_subgoal_proposals WHERE parent_goal_id=%s",
                            (root,)).fetchone()==(0,)
        assert conn.execute("SELECT count(*) FROM goal_records WHERE parent_goal_id=%s",
                            (root,)).fetchone()==(0,)


def test_goal_proposal_retains_exact_input_pins_after_worker_completion(dsn,monkeypatch):
    from persona_agent.goal_contracts import RecordGoalEvidenceCommand
    from persona_agent.goal_state import record_goal_evidence
    from persona_agent.goal_semantic_review import review_pending_subgoal
    from persona_agent.lifecycle import record_primary_activity,PrimaryActivityCommand
    from workflow_evidence_helpers import link_memory,invalidate
    user,instance,root=closed_goal(dsn,monkeypatch)
    conv=uuid4()
    source=goals.turn(dsn,user,instance,conv,"I finished reading a chapter today.")
    evidence_id=uuid4()
    call(dsn,record_goal_evidence,goals.actor(user),RecordGoalEvidenceCommand(
        instance_id=instance,expected_generation=1,idempotency_key=uuid4().hex,
        conversation_id=conv,evidence_turn_id=source.turn_id,
        evidence_quote="I finished reading a chapter today.",
        goal_id=root,expected_goal_version=1,evidence_kind="SUCCESS_REPORTED",evidence_id=evidence_id,
    ))
    saved=link_memory(dsn,user,instance,conv,source.turn_id)
    ready(dsn,user,instance)
    staged=call(dsn,schedule_goal_evaluation,stage_actor(user),instance,1)
    prioritize_goal_operation(dsn,staged.operation_id)
    model=OpportunityModel(outcome(title="Daily reading",
        desired="Read 15 pages per day",criterion="Read at least 15 pages per day"))
    assert call(dsn,run_one_goal_evaluation,model,worker_id="goal-source-pins")=="PROPOSED"
    with psycopg.connect(dsn,autocommit=True) as conn:
        proposal,pins,current=conn.execute(
            """SELECT p.proposal_id,p.input_evidence_ids,
                      goal_proposal_evidence_current(p.user_id,p.instance_id,p.proposal_id)
               FROM goal_subgoal_proposals p JOIN goal_autonomy_jobs j
                 ON j.proposal_id=p.proposal_id
               WHERE j.operation_id=%s""",(staged.operation_id,),
        ).fetchone()
        assert pins==[evidence_id] and current
    invalidate(dsn,user,instance,saved,"EXPIRE")
    call(dsn,record_primary_activity,user_actor(user),PrimaryActivityCommand(
        instance_id=instance,expected_generation=1,idempotency_key=uuid4().hex,
    ))
    class NeverReview:
        def generate(self,messages):
            raise AssertionError("invalid input must be retired before inference")
    result=call(dsn,review_pending_subgoal,goals.semantic_reviewer(user),
                goals.semantic_command(instance,proposal),NeverReview())
    assert result.decision=="SUPERSEDED" and result.alignment is None

def test_accepted_background_contribution_retains_current_input_pins(dsn,monkeypatch):
    from persona_agent.goal_contracts import RecordGoalEvidenceCommand
    from persona_agent.goal_state import record_goal_evidence
    from workflow_evidence_helpers import link_memory,invalidate
    user,instance,root=closed_goal(dsn,monkeypatch)
    conv=uuid4()
    source=goals.turn(dsn,user,instance,conv,"I finished reading a chapter today.")
    evidence=uuid4()
    call(dsn,record_goal_evidence,goals.actor(user),RecordGoalEvidenceCommand(
        instance_id=instance,expected_generation=1,idempotency_key=uuid4().hex,
        conversation_id=conv,evidence_turn_id=source.turn_id,
        evidence_quote="I finished reading a chapter today.",
        goal_id=root,expected_goal_version=1,evidence_kind="SUCCESS_REPORTED",evidence_id=evidence))
    saved=link_memory(dsn,user,instance,conv,source.turn_id)
    ready(dsn,user,instance)
    staged=call(dsn,schedule_goal_evaluation,stage_actor(user),instance,1)
    prioritize_goal_operation(dsn,staged.operation_id)
    assert call(dsn,run_one_goal_evaluation,OpportunityModel(outcome()),
                worker_id="accepted-contribution-pins")=="PROPOSED"
    with psycopg.connect(dsn,autocommit=True) as conn:
        child,pins=conn.execute(
            """SELECT p.proposed_goal_id,p.input_evidence_ids
               FROM goal_subgoal_proposals p JOIN goal_autonomy_jobs j
                 ON j.proposal_id=p.proposal_id
               WHERE j.operation_id=%s AND p.status='ACCEPTED'""",
            (staged.operation_id,)).fetchone()
    assert pins==[evidence]
    decision,reason,versions=goals.alignment_projection(dsn,user,instance,child)
    assert (decision,reason)==("ELIGIBLE","VALIDATED")
    invalidate(dsn,user,instance,saved,"EXPIRE")
    decision,reason,unchanged=goals.alignment_projection(dsn,user,instance,child)
    assert (decision,reason)==("REVIEW","SOURCE_UNVERIFIED")
    assert unchanged==versions


# P3-F7.3b: actual reviewed-gap P2 scheduling and one-candidate consumption.
def reviewed_gap_fixture(dsn,monkeypatch,*,decision="ADDITIONAL_BRANCH_NEEDED"):
    from test_goal_planning import plan,plan_command
    from persona_agent.goal_planning import review_goal_plan
    user,instance,root=closed_goal(dsn,monkeypatch)
    with psycopg.connect(dsn,autocommit=True) as conn:
        conv=conn.execute("SELECT source_conversation_id FROM goal_records WHERE goal_id=%s",
                          (root,)).fetchone()[0]
    existing=goals.generalized_command(dsn,instance,root,count=1)
    assert call(dsn,propose_derived_subgoal,goals.goal_evaluator(user),existing).status=="ACCEPTED"
    # The existing leaf has an explicit sufficient plan too: the scheduler
    # cannot silently fall back to another unreviewed leaf in these cases.
    child_plan=plan(dsn,user,instance,existing.proposed_goal_id)
    child_review=goals.authorize(dsn,user,instance,plan_command(
        dsn,user,instance,conv,child_plan,"SUFFICIENT_FOR_NOW"))
    call(dsn,review_goal_plan,goals.actor(user),child_review)
    view=plan(dsn,user,instance,root)
    assert view.snapshot.next_review=="REVIEW_REMAINING_OBJECTIVE"
    review=goals.authorize(dsn,user,instance,plan_command(dsn,user,instance,conv,view,decision))
    result=call(dsn,review_goal_plan,goals.actor(user),review)
    return user,instance,conv,root,existing.proposed_goal_id,review,result


class GapModel(OpportunityModel):
    def generate(self,messages):
        data=json.loads(messages[1].content)
        assert data["reviewed_gap"]["reason"]
        branch,=data["reviewed_gap"]["branches"]
        assert branch["desired_outcome"]=="Read 1 book per month"
        assert branch["contribution_state"]=="DELEGATED_CURRENT"
        return super().generate(messages)


def test_reviewed_gap_can_propose_one_distinct_branch_and_revalidate_adoption(dsn,monkeypatch):
    from persona_agent.lifecycle import record_primary_activity,PrimaryActivityCommand
    from persona_agent.goal_semantic_review import review_pending_subgoal
    from workflow_evidence_helpers import link_memory,invalidate
    from test_goal_planning import plan
    user,instance,conv,root,existing,review,result=reviewed_gap_fixture(dsn,monkeypatch)
    saved=link_memory(dsn,user,instance,conv,review.approval_turn_id)
    ready(dsn,user,instance)
    staged=call(dsn,schedule_goal_evaluation,stage_actor(user),instance,1)
    assert staged.goal_id==root
    assert call(dsn,schedule_goal_evaluation,stage_actor(user),instance,1).replayed
    prioritize_goal_operation(dsn,staged.operation_id)
    model=GapModel(outcome(title="Daily reading",desired="Read 15 pages per day",
                           criterion="Read 15 pages per day"))
    assert call(dsn,run_one_goal_evaluation,model,worker_id="reviewed-gap")== "PROPOSED"
    assert model.calls==1
    with psycopg.connect(dsn,autocommit=True) as conn:
        pin,proposal,child,status=conn.execute(
            """SELECT j.plan_review_id,p.proposal_id,p.proposed_goal_id,p.status
               FROM goal_autonomy_jobs j JOIN goal_subgoal_proposals p ON p.proposal_id=j.proposal_id
               WHERE j.operation_id=%s""",(staged.operation_id,)).fetchone()
        assert pin==result.entity_id and status=="PENDING_REVIEW"
        assert conn.execute("SELECT count(*) FROM goal_records WHERE parent_goal_id=%s",(root,)).fetchone()==(1,)
    assert call(dsn,schedule_goal_evaluation,stage_actor(user),instance,1) is None
    call(dsn,record_primary_activity,user_actor(user),PrimaryActivityCommand(
        instance_id=instance,expected_generation=1,idempotency_key=uuid4().hex))
    class GapReviewer(goals.FakeSemanticGateway):
        def generate(self,messages):
            assert len(json.loads(messages[1].content)["reviewed_gap"]["branches"])==1
            return super().generate(messages)
    admitted=call(dsn,review_pending_subgoal,goals.semantic_reviewer(user),
        goals.semantic_command(instance,proposal),GapReviewer(goals.semantic_finding()))
    assert admitted.decision=="ACCEPTED"
    view=plan(dsn,user,instance,root)
    assert {branch.goal_id for branch in view.snapshot.branches}=={existing,child}
    assert view.review_state=="REASSESSMENT_REQUIRED"
    assert view.snapshot.desired_outcome=="Read 3 books per month"
    assert view.snapshot.success_criterion=="Read at least 3 books per month"
    assert not view.snapshot.parent_outcome_assessed
    assert goals.alignment_projection(dsn,user,instance,child)[:2]==("ELIGIBLE","VALIDATED")
    invalidate(dsn,user,instance,saved,"EXPIRE")
    assert goals.alignment_projection(dsn,user,instance,child)[:2]==("REVIEW","SOURCE_UNVERIFIED")
    assert goals.alignment_projection(dsn,user,instance,existing)[:2]==("ELIGIBLE","VALIDATED")
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT count(*) FROM goal_tasks WHERE user_id=%s",(user,)).fetchone()==(0,)


@pytest.mark.parametrize("mode",["sufficient","withdrawn","before_worker","during_candidate","during_abstention",
                                "before_semantic","branch_changed","during_semantic"])
def test_reviewed_gap_stops_without_current_coverage_and_never_falls_back(dsn,monkeypatch,mode):
    from persona_agent.lifecycle import record_primary_activity,PrimaryActivityCommand
    from persona_agent.runtime import VersionConflict
    from persona_agent.goal_semantic_review import review_pending_subgoal
    from workflow_evidence_helpers import link_memory,invalidate
    from test_goal_dependency_readiness import version
    user,instance,conv,root,existing,review,result=reviewed_gap_fixture(dsn,monkeypatch,
        decision="SUFFICIENT_FOR_NOW" if mode=="sufficient" else "ADDITIONAL_BRANCH_NEEDED")
    saved=link_memory(dsn,user,instance,conv,review.approval_turn_id)
    ready(dsn,user,instance)
    if mode=="withdrawn":
        invalidate(dsn,user,instance,saved,"EXPIRE")
    if mode in ("sufficient","withdrawn"):
        assert call(dsn,schedule_goal_evaluation,stage_actor(user),instance,1) is None
        return
    staged=call(dsn,schedule_goal_evaluation,stage_actor(user),instance,1)
    assert staged.goal_id==root
    prioritize_goal_operation(dsn,staged.operation_id)
    draft=outcome(title="Daily reading",desired="Read 15 pages per day",criterion="Read 15 pages per day")
    if mode in ("before_worker","during_candidate","during_abstention"):
        if mode=="before_worker":
            invalidate(dsn,user,instance,saved,"EXPIRE")
        model=GapModel(None if mode=="during_abstention" else draft,
                       callback=lambda:invalidate(dsn,user,instance,saved,"EXPIRE"))
        with pytest.raises(VersionConflict,match="reviewed Goal gap"):
            call(dsn,run_one_goal_evaluation,model,worker_id="withdraw-reviewed-gap")
        assert model.calls==(0 if mode=="before_worker" else 1)
        with psycopg.connect(dsn,autocommit=True) as conn:
            assert conn.execute("SELECT status,proposal_id FROM goal_autonomy_jobs WHERE operation_id=%s",
                                (staged.operation_id,)).fetchone()==("STAGED",None)
            assert conn.execute("SELECT count(*) FROM goal_records WHERE parent_goal_id=%s",(root,)).fetchone()==(1,)
        call(dsn,record_primary_activity,user_actor(user),PrimaryActivityCommand(
            instance_id=instance,expected_generation=1,idempotency_key=uuid4().hex))
        return
    assert call(dsn,run_one_goal_evaluation,GapModel(draft),worker_id="stale-gap-candidate")=="PROPOSED"
    with psycopg.connect(dsn,autocommit=True) as conn:
        proposal=conn.execute("SELECT proposal_id FROM goal_autonomy_jobs WHERE operation_id=%s",
                              (staged.operation_id,)).fetchone()[0]
    call(dsn,record_primary_activity,user_actor(user),PrimaryActivityCommand(
        instance_id=instance,expected_generation=1,idempotency_key=uuid4().hex))
    if mode=="before_semantic":
        invalidate(dsn,user,instance,saved,"EXPIRE")
    elif mode=="branch_changed":
        parent_before=version(dsn,user,instance,root)
        goals.outcome_report(dsn,user,instance,conv,existing,version(dsn,user,instance,existing),
                             "An obstacle changed the existing branch.","OBSTACLE")
        assert version(dsn,user,instance,root)==parent_before
    class NeverReview:
        def generate(self,messages):
            raise AssertionError("a stale reviewed gap must retire before inference")
    gateway=(goals.FakeSemanticGateway(goals.semantic_finding(),
              callback=lambda:invalidate(dsn,user,instance,saved,"EXPIRE"))
              if mode=="during_semantic" else NeverReview())
    reviewed=call(dsn,review_pending_subgoal,goals.semantic_reviewer(user),
                  goals.semantic_command(instance,proposal),gateway)
    assert reviewed.decision=="SUPERSEDED"
    assert reviewed.alignment==("ALIGNED" if mode=="during_semantic" else None)
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT count(*) FROM goal_records WHERE parent_goal_id=%s",(root,)).fetchone()==(1,)


def test_reviewed_gap_is_not_reused_after_completed_abstention(dsn,monkeypatch):
    from persona_agent.lifecycle import record_primary_activity,PrimaryActivityCommand,enter_background,EnterBackgroundCommand,BackgroundReason
    from test_phase4_preparation import drive_to_critical,drive_critical,advance_to_readiness
    from test_goal_planning import plan,plan_command
    from persona_agent.goal_planning import review_goal_plan
    user,instance,conv,root,existing,review,result=reviewed_gap_fixture(dsn,monkeypatch)
    ready(dsn,user,instance)
    staged=call(dsn,schedule_goal_evaluation,stage_actor(user),instance,1)
    prioritize_goal_operation(dsn,staged.operation_id)
    assert call(dsn,run_one_goal_evaluation,GapModel(None),worker_id="gap-abstention")=="NO_PROPOSAL"
    returned=call(dsn,record_primary_activity,user_actor(user),PrimaryActivityCommand(
        instance_id=instance,expected_generation=1,idempotency_key=uuid4().hex))
    # A new epoch without a new review must not repeat the completed gap.
    entered=call(dsn,enter_background,user_actor(user),EnterBackgroundCommand(
        instance_id=instance,expected_generation=1,expected_presence_revision=returned.presence_revision,
        reason=BackgroundReason.EXPLICIT_DEPARTURE,idempotency_key=uuid4().hex))
    drive_to_critical(dsn,user,instance,epoch=entered.background_epoch,limit=96)
    assert drive_critical(dsn,user,instance,epoch=entered.background_epoch,limit=48).stage=="ALIGNMENT_PENDING"
    assert advance_to_readiness(dsn,user,instance,epoch=entered.background_epoch).stage=="READY"
    assert call(dsn,schedule_goal_evaluation,stage_actor(user),instance,entered.background_epoch) is None


@pytest.mark.parametrize("mode",["local_only","reviewed_local_only","mixed"])
def test_explicit_local_calendar_is_not_admitted_to_background_decomposition(dsn,monkeypatch,mode):
    """Actual PostgreSQL scheduler, not a string or mock-query assertion."""
    from persona_agent.goal_contracts import CreateGoalCommand
    from persona_agent.goal_state import create_goal
    from persona_agent.goal_cycle import read_recurring_goal
    from persona_agent.goal_planning import review_goal_plan
    from persona_agent.lifecycle import record_primary_activity,PrimaryActivityCommand
    from test_goal_planning import plan,plan_command
    user,instance,book=closed_goal(dsn,monkeypatch)
    with psycopg.connect(dsn,autocommit=True) as conn:
        conv=conn.execute("SELECT source_conversation_id FROM goal_records WHERE goal_id=%s",
                          (book,)).fetchone()[0]
    message="Track two daily walks using the Europe/Berlin calendar."
    source=goals.turn(dsn,user,instance,conv,message)
    local=CreateGoalCommand(
        instance_id=instance,expected_generation=1,idempotency_key=uuid4().hex,
        conversation_id=conv,evidence_turn_id=source.turn_id,evidence_quote=message,
        goal_id=uuid4(),title="Daily walking",
        desired_outcome="Complete 2 walks per day [calendar: Europe/Berlin]",
        success_criterion="Complete at least 2 walks per day [calendar: Europe/Berlin]",
        horizon="LONG",
    )
    call(dsn,create_goal,goals.actor(user),goals.authorize(dsn,user,instance,local))
    recurring=call(dsn,read_recurring_goal,goals.actor(user),instance,local.goal_id)
    assert recurring.decision=="PROPOSE_ONE_TASK"
    assert recurring.calendar_timezone=="Europe/Berlin"
    # Mixed case: a LONG local goal would otherwise outrank the MEDIUM
    # legacy UTC book goal. Other cases leave only the local goal eligible
    # apart from the calendar ownership restriction.
    if mode!="mixed":
        command=plan_command(dsn,user,instance,conv,
                             plan(dsn,user,instance,book),"SUFFICIENT_FOR_NOW")
        call(dsn,review_goal_plan,goals.actor(user),goals.authorize(dsn,user,instance,command))
    if mode=="reviewed_local_only":
        command=plan_command(dsn,user,instance,conv,
                             plan(dsn,user,instance,local.goal_id),"ADDITIONAL_BRANCH_NEEDED")
        call(dsn,review_goal_plan,goals.actor(user),goals.authorize(dsn,user,instance,command))
    ready(dsn,user,instance)
    staged=call(dsn,schedule_goal_evaluation,stage_actor(user),instance,1)
    if mode=="mixed":
        assert staged is not None and staged.goal_id==book
        prioritize_goal_operation(dsn,staged.operation_id)
        assert call(dsn,run_one_goal_evaluation,OpportunityModel(None),
                    worker_id="calendar-ownership-regression")=="NO_PROPOSAL"
    else:
        assert staged is None
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT count(*) FROM goal_autonomy_jobs WHERE goal_id=%s",
                            (local.goal_id,)).fetchone()==(0,)
    call(dsn,record_primary_activity,user_actor(user),PrimaryActivityCommand(
        instance_id=instance,expected_generation=1,idempotency_key=uuid4().hex))


def test_legacy_leaf_goal_evaluation_rejects_materially_stale_delegated_ancestry(dsn,monkeypatch):
    from persona_agent.goal_semantic_review import review_pending_subgoal
    from persona_agent.lifecycle import record_primary_activity,PrimaryActivityCommand
    from test_goal_dependency_readiness import version
    user,instance,root=closed_goal(dsn,monkeypatch)
    proposal=goals.generalized_command(dsn,instance,root,outcome="Read 15 pages per day",
                                        criterion="Read 15 pages per day")
    assert call(dsn,propose_derived_subgoal,goals.goal_evaluator(user),proposal).status=="PENDING_REVIEW"
    assert call(dsn,review_pending_subgoal,goals.semantic_reviewer(user),
                goals.semantic_command(instance,proposal.proposal_id),
                goals.FakeSemanticGateway(goals.semantic_finding())).decision=="ACCEPTED"
    child=proposal.proposed_goal_id
    conv=uuid4()
    goals.outcome_report(dsn,user,instance,conv,root,version(dsn,user,instance,root),
                         "The original daily schedule no longer works.","OBSTACLE")
    assert goals.alignment_projection(dsn,user,instance,child)[0]=="REVIEW"
    ready(dsn,user,instance)
    # F8.6 now rejects already stale ancestry during candidate selection,
    # instead of allocating a P0 job solely for the worker to reject it.
    assert call(dsn,schedule_goal_evaluation,stage_actor(user),instance,1) is None
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT count(*) FROM goal_autonomy_jobs WHERE user_id=%s",
                            (user,)).fetchone()==(0,)
        assert conn.execute("SELECT count(*) FROM goal_records WHERE parent_goal_id=%s",
                            (child,)).fetchone()==(0,)
    call(dsn,record_primary_activity,user_actor(user),PrimaryActivityCommand(
        instance_id=instance,expected_generation=1,idempotency_key=uuid4().hex))
