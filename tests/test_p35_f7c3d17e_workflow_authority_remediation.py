"""F7c3d17e: real owner-reviewed completion and execution evidence reconciliation."""
from types import SimpleNamespace
from uuid import uuid4

import pytest
psycopg=pytest.importorskip("psycopg")
from psycopg.rows import dict_row

from persona_agent.goal_contracts import GoalAgentCompletionPin,ReadGoalOutcome
from persona_agent.goal_outcome import read_goal_outcome,review_goal_outcome
from persona_agent.goal_state import list_goals
from persona_agent.memory_owner_remediation import preview_owner_remediation
from persona_agent.memory_owner_remediation_restore import remediation_schema_evidence
from persona_agent.procedure_agent_state import schedule_agent_step,run_one_agent_step,reconcile_agent_step
from persona_agent.runtime import PermissionDenied,VersionConflict
from persona_agent.task_state import list_tasks
from test_phase1_conversation import actor,call
from test_phase3_goals import outcome_review,outcome_window,authorize
from test_phase3_agent_operations import qualified_staged,authorization,platform,accept_task,accept_command
from test_p3_f75a_goal_research_task import _fixture,_isolate
from test_p3_f75b_research_task_completion import _lookup,_command,_accept,_dependent,_views
from test_research_synthesis import model_pool,postgres
from test_p35_f7c3d4_memory_erasure_preparation import fixture
from test_p35_f7c3d17b_conversation_remediation import review_exclusion
from test_p35_f7c3d17c_dialogue_tool_remediation import prepare_target
from test_p35_f7c3d17d_workflow_remediation import exclude,marker


def source(conv,turn_id):
    return SimpleNamespace(conversation_id=conv,turn_id=turn_id)


def dependency(conn,uid,iid,oid,mid,surface):
    return conn.execute("SELECT workflow_retention_dependency(%s,%s,%s,%s,%s)",
        (uid,iid,oid,mid,surface)).fetchone()[0]


def rows(conn,table,key,oid):
    # Fixed test-owned identifiers; used for exact historical preservation.
    return sorted(conn.execute(f"SELECT * FROM {table} WHERE {key}=%s",(oid,)).fetchall(),key=repr)


def test_agent_completion_and_goal_assessment_inherit_exact_approval_evidence(dsn,monkeypatch):
    uid,iid,conv,goal,task,run,criterion=qualified_staged(dsn,exact_goal=True)
    _,_,auth,_,saved,change=fixture(dsn,uid,iid)
    cmd=authorization(dsn,uid,iid,conv,run)
    with monkeypatch.context() as patch:
        _isolate(patch,cmd.operation_id)
        call(dsn,schedule_agent_step,actor(uid),cmd)
        lease=call(dsn,run_one_agent_step,worker_id="retention-agent-result")
    assert lease.operation_id==cmd.operation_id
    assert call(dsn,reconcile_agent_step,platform(uid),cmd.operation_id).resolution=="VERIFIED"
    completed=accept_task(dsn,uid,accept_command(iid,task,cmd.operation_id,criterion))
    version=call(dsn,list_goals,actor(uid),iid)[0].version
    window=outcome_window(dsn,goal)
    pin=GoalAgentCompletionPin(task_id=task,completion_id=completed.completion_id)
    review=outcome_review(dsn,uid,iid,conv,goal,version,window,
        basis="VERIFIED_AGENT_TASK",agent_completion=pin,report_ids=())
    accepted=call(dsn,review_goal_outcome,actor(uid),authorize(dsn,uid,iid,review))
    read=ReadGoalOutcome(instance_id=iid,goal_id=goal,window=window)
    assert call(dsn,read_goal_outcome,actor(uid),read).disposition=="MET"
    assert call(dsn,list_tasks,actor(uid),iid,goal)[0].effective_completion
    # Withdraw the independent Task plan approval, NOT the operation's
    # direct authorization turns. The result guard must follow ancestry.
    with psycopg.connect(dsn,autocommit=True) as conn:
        plan_approval=conn.execute("SELECT approval_turn_id FROM goal_tasks WHERE task_id=%s",
            (task,)).fetchone()[0]
        before=(
            rows(conn,"operations","operation_id",cmd.operation_id),
            rows(conn,"procedure_agent_operation_results","operation_id",cmd.operation_id),
            rows(conn,"procedure_agent_operation_authorizations","operation_id",cmd.operation_id),
            rows(conn,"task_agent_completions","completion_id",completed.completion_id),
            rows(conn,"goal_tasks","task_id",task),
            rows(conn,"goal_outcome_assessments","assessment_id",accepted.entity_id),
            rows(conn,"goal_records","goal_id",goal),
        )
    target=prepare_target(dsn,uid,iid,auth,saved,change,source(conv,plan_approval))
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert dependency(conn,uid,iid,cmd.operation_id,saved.memory_id,"agent_authorization")
        assert dependency(conn,uid,iid,completed.completion_id,saved.memory_id,"task_agent_completion")
        assert dependency(conn,uid,iid,accepted.entity_id,saved.memory_id,"goal_assessment")
        assert not conn.execute("SELECT conversation_withdrawn_turns(%s,%s,%s,%s::uuid[])",
            (uid,iid,saved.memory_id,[cmd.evidence_turn_id,cmd.approval_turn_id])).fetchone()[0]
    target=exclude(dsn,auth,target,"PROCEDURE","agent_authorization",cmd.operation_id,
        "AGENT_AUTHORIZATION_EXCLUDED",monkeypatch=monkeypatch)
    target=exclude(dsn,auth,target,"TASK","task_agent_completion",completed.completion_id,
        "AGENT_COMPLETION_EXCLUDED")
    target=exclude(dsn,auth,target,"GOAL","goal_assessment",accepted.entity_id,
        "GOAL_ASSESSMENT_EXCLUDED")
    view=call(dsn,list_tasks,actor(uid),iid,goal)[0]
    assert view.status=="AGENT_VERIFIED" and view.completion_id==completed.completion_id
    assert view.needs_reassessment and not view.effective_completion and not view.dispatch_authorized
    stale=call(dsn,read_goal_outcome,actor(uid),read)
    assert stale.state=="REQUIRES_REASSESSMENT" and stale.disposition=="UNKNOWN"
    assert stale.recorded_disposition=="MET" and stale.goal_status=="ACTIVE"
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert before==(
            rows(conn,"operations","operation_id",cmd.operation_id),
            rows(conn,"procedure_agent_operation_results","operation_id",cmd.operation_id),
            rows(conn,"procedure_agent_operation_authorizations","operation_id",cmd.operation_id),
            rows(conn,"task_agent_completions","completion_id",completed.completion_id),
            rows(conn,"goal_tasks","task_id",task),
            rows(conn,"goal_outcome_assessments","assessment_id",accepted.entity_id),
            rows(conn,"goal_records","goal_id",goal),
        )
        assert conn.execute("SELECT workflow_agent_grant_current(%s,%s,%s)",
            (uid,iid,cmd.operation_id)).fetchone()==(False,)
        assert conn.execute("SELECT workflow_agent_task_completion_current(%s,%s,%s)",
            (uid,iid,completed.completion_id)).fetchone()==(False,)
        # An inherited withdrawn plan is not a direct stage turn. The
        # new late guard must reject a fresh result insert independently
        # of the old source-only 0152 result guard.
        with pytest.raises(psycopg.Error) as error:
            conn.execute("""INSERT INTO procedure_agent_operation_results(operation_id,claim_generation,result_text)
                VALUES(%s,%s,'A late unapproved result')""",(cmd.operation_id,lease.claim_generation+1))
        assert error.value.sqlstate=="P7501"
        assert rows(conn,"procedure_agent_operation_results","operation_id",cmd.operation_id)==before[1]


def test_research_completion_and_downstream_confirmation_preserve_history(dsn,monkeypatch):
    from test_external_strategy_research import read
    f=_fixture(dsn)
    uid,iid,conv,goal,plan,cmd=f
    _,_,auth,_,saved,change=fixture(dsn,uid,iid)
    with monkeypatch.context() as patch:
        _lookup(dsn,patch,f)
    completed=_accept(dsn,uid,_command(cmd))
    downstream,confirmed=_dependent(dsn,uid,iid,conv,goal,plan.task_id)
    assert _views(dsn,uid,iid,goal)[downstream].effective_completion
    assert read(dsn,uid,iid,cmd.research_id).status=="REFERENCES_AVAILABLE"
    target=prepare_target(dsn,uid,iid,auth,saved,change,source(conv,cmd.approval_turn_id))
    with psycopg.connect(dsn,autocommit=True) as conn:
        before=(
            rows(conn,"operations","operation_id",cmd.research_id),
            rows(conn,"external_strategy_research_results","research_id",cmd.research_id),
            rows(conn,"external_strategy_research","research_id",cmd.research_id),
            rows(conn,"task_research_completions","completion_id",completed.completion_id),
            rows(conn,"task_user_confirmations","confirmation_id",confirmed.confirmation_id),
            rows(conn,"goal_tasks","task_id",plan.task_id),
            rows(conn,"goal_tasks","task_id",downstream),
        )
        assert dependency(conn,uid,iid,confirmed.confirmation_id,saved.memory_id,"task_confirmation")
    target=exclude(dsn,auth,target,"GOAL","research_authorization",cmd.research_id,
        "RESEARCH_AUTHORIZATION_EXCLUDED")
    target=exclude(dsn,auth,target,"TASK","task_research_completion",completed.completion_id,
        "RESEARCH_COMPLETION_EXCLUDED")
    target=exclude(dsn,auth,target,"TASK","task_confirmation",confirmed.confirmation_id,
        "TASK_CONFIRMATION_EXCLUDED")
    views=_views(dsn,uid,iid,goal)
    assert views[plan.task_id].status=="AGENT_VERIFIED" and not views[plan.task_id].effective_completion
    assert views[downstream].status=="USER_CONFIRMED" and not views[downstream].effective_completion
    assert read(dsn,uid,iid,cmd.research_id).status=="SOURCE_UNAVAILABLE"
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert before==(
            rows(conn,"operations","operation_id",cmd.research_id),
            rows(conn,"external_strategy_research_results","research_id",cmd.research_id),
            rows(conn,"external_strategy_research","research_id",cmd.research_id),
            rows(conn,"task_research_completions","completion_id",completed.completion_id),
            rows(conn,"task_user_confirmations","confirmation_id",confirmed.confirmation_id),
            rows(conn,"goal_tasks","task_id",plan.task_id),
            rows(conn,"goal_tasks","task_id",downstream),
        )
        assert conn.execute("SELECT workflow_research_task_completion_current(%s,%s,%s)",
            (uid,iid,completed.completion_id)).fetchone()==(False,)
        with pytest.raises(psycopg.Error) as error:
            conn.execute("""INSERT INTO external_strategy_research_results(research_id,claim_generation,user_id,
                instance_id,payload,content_sha256,retrieved_at,expires_at)
                SELECT research_id,claim_generation+1,user_id,instance_id,payload,content_sha256,
                    retrieved_at,expires_at FROM external_strategy_research_results WHERE research_id=%s""",
                (cmd.research_id,))
        assert error.value.sqlstate=="P7501"
        assert rows(conn,"external_strategy_research_results","research_id",cmd.research_id)==before[1]


def test_synthesis_authority_inherits_exact_reference_but_independent_stage_survives(dsn,monkeypatch,model_pool):
    from test_external_strategy_research import setup,request,read,REFERENCE
    from test_research_synthesis import request as synthesis_request
    from persona_agent.external_research import (
        request_external_research,run_one_external_research,stage_external_research,
    )
    from persona_agent.research_synthesis import stage_research_synthesis,request_research_synthesis
    uid,iid,conv,goal=setup(dsn)
    _,_,auth,_,saved,change=fixture(dsn,uid,iid)
    parent=request(dsn,uid,iid,conv,goal)
    with monkeypatch.context() as patch:
        _isolate(patch,parent.research_id)
        call(dsn,request_external_research,actor(uid),parent)
        lease=call(dsn,run_one_external_research,worker_id="retention-synthesis-parent",
            provider=lambda _: (REFERENCE,))
    assert lease.operation_id==parent.research_id
    pin=read(dsn,uid,iid,parent.research_id).pins[0]
    synthesis=synthesis_request(dsn,uid,iid,conv,goal,pin)
    call(dsn,stage_research_synthesis,actor(uid),synthesis)
    independent=request(dsn,uid,iid,conv,goal)
    call(dsn,stage_external_research,actor(uid),independent)
    target=prepare_target(dsn,uid,iid,auth,saved,change,source(conv,parent.evidence_turn_id))
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert dependency(conn,uid,iid,synthesis.synthesis_id,saved.memory_id,"synthesis_authorization")
        assert not dependency(conn,uid,iid,independent.research_id,saved.memory_id,"research_authorization")
        before=rows(conn,"research_synthesis_jobs","synthesis_id",synthesis.synthesis_id)
    rejected=review_exclusion(dsn,auth,target,"GOAL","research_authorization",independent.research_id)
    assert "OWNER_REMEDIATION_NOT_ELIGIBLE" in call(dsn,preview_owner_remediation,auth,rejected)["blockers"]
    target=exclude(dsn,auth,target,"GOAL","research_authorization",parent.research_id,
        "RESEARCH_AUTHORIZATION_EXCLUDED")
    target=exclude(dsn,auth,target,"GOAL","synthesis_authorization",synthesis.synthesis_id,
        "SYNTHESIS_AUTHORIZATION_EXCLUDED")
    # Staged consent cannot be replayed as current execution authority.
    with pytest.raises(VersionConflict,match="synthesis source or approval"):
        call(dsn,request_research_synthesis,actor(uid),synthesis)
    # The previously committed enqueue receipt is historical and can
    # replay. It cannot authorize another dispatch or reuse of its result.
    assert call(dsn,request_external_research,actor(uid),parent).replayed
    assert read(dsn,uid,iid,parent.research_id).status=="SOURCE_UNAVAILABLE"
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert rows(conn,"research_synthesis_jobs","synthesis_id",synthesis.synthesis_id)==before
        assert rows(conn,"operations","operation_id",synthesis.synthesis_id)==[]
        assert not marker(conn,uid,iid,independent.research_id,"research_authorization")
        assert conn.execute("SELECT research_synthesis_input_current(%s,%s,%s)",
            (uid,iid,synthesis.synthesis_id)).fetchone()==(False,)
    # A separate, clean stage in the same Goal can still execute.
    with monkeypatch.context() as patch:
        _isolate(patch,independent.research_id)
        call(dsn,request_external_research,actor(uid),independent)
        lease=call(dsn,run_one_external_research,worker_id="retention-independent-research",
            provider=lambda _: (REFERENCE,))
    assert lease.operation_id==independent.research_id
    assert read(dsn,uid,iid,independent.research_id).status=="REFERENCES_AVAILABLE"


def test_adaptation_decision_exclusion_does_not_rewrite_approved_revision(dsn):
    from test_phase3_learning import prepared_variant_run,evaluation_command,proposal_command,decide_command
    from persona_agent.procedure_learning_state import (
        evaluate_procedure_run,propose_procedure_adaptation,decide_procedure_adaptation,
    )
    from persona_agent.procedure_state import read_personalized_approach
    uid,iid,conv,template,variant,run=prepared_variant_run(dsn,"PARAMETERIZED")
    _,_,auth,_,saved,change=fixture(dsn,uid,iid)
    evaluation=evaluation_command(dsn,uid,iid,conv,run,1,
        outcome="USER_REPORTED_FAILURE",cause="ENVIRONMENT")
    call(dsn,evaluate_procedure_run,actor(uid),evaluation)
    proposal=proposal_command(dsn,uid,iid,conv,evaluation.evaluation_id,variant,1,
        params={"hostname":"localhost","days":60})
    call(dsn,propose_procedure_adaptation,actor(uid),proposal)
    decision=decide_command(dsn,uid,iid,conv,proposal.proposal_id,1,"APPLY")
    call(dsn,decide_procedure_adaptation,actor(uid),decision)
    assert call(dsn,read_personalized_approach,actor(uid),iid,variant).revision==2
    target=prepare_target(dsn,uid,iid,auth,saved,change,source(conv,decision.approval_turn_id))
    with psycopg.connect(dsn,autocommit=True) as conn:
        before=(
            rows(conn,"personalized_procedures","variant_id",variant),
            rows(conn,"personalized_procedure_revisions","variant_id",variant),
            rows(conn,"procedure_adaptation_decisions","proposal_id",proposal.proposal_id),
            rows(conn,"procedure_runs","run_id",run),
        )
        assert dependency(conn,uid,iid,proposal.proposal_id,saved.memory_id,"adaptation_decision")
        assert not dependency(conn,uid,iid,proposal.proposal_id,saved.memory_id,"procedure_proposal")
    target=exclude(dsn,auth,target,"PROCEDURE","adaptation_decision",proposal.proposal_id,
        "ADAPTATION_DECISION_EXCLUDED")
    current=call(dsn,read_personalized_approach,actor(uid),iid,variant)
    assert current.revision==2 and not current.evidence_current
    assert call(dsn,read_personalized_approach,actor(uid),iid,variant,1).evidence_current
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert before==(
            rows(conn,"personalized_procedures","variant_id",variant),
            rows(conn,"personalized_procedure_revisions","variant_id",variant),
            rows(conn,"procedure_adaptation_decisions","proposal_id",proposal.proposal_id),
            rows(conn,"procedure_runs","run_id",run),
        )
        assert not marker(conn,uid,iid,proposal.proposal_id,"procedure_proposal")
    with psycopg.connect(dsn,autocommit=True,row_factory=dict_row) as conn:
        with conn.transaction(force_rollback=True):
            conn.execute("ALTER TABLE task_research_completions DISABLE TRIGGER zz_workflow_retention_task_research_completion")
            with conn.cursor() as cur,pytest.raises(VersionConflict,match="trigger"):
                remediation_schema_evidence(cur)


def test_excluded_queued_agent_grant_never_dispatches(dsn,monkeypatch):
    from test_phase3_agent_operations import staged
    from persona_agent.operation_control import CancelOperationCommand,cancel_operation
    uid,iid,conv,goal,task,run=staged(dsn)
    _,_,auth,_,saved,change=fixture(dsn,uid,iid)
    cmd=authorization(dsn,uid,iid,conv,run)
    call(dsn,schedule_agent_step,actor(uid),cmd)
    target=prepare_target(dsn,uid,iid,auth,saved,change,source(conv,cmd.evidence_turn_id))
    target=exclude(dsn,auth,target,"PROCEDURE","agent_authorization",cmd.operation_id,
        "AGENT_AUTHORIZATION_EXCLUDED")
    invoked=[]
    with monkeypatch.context() as patch:
        _isolate(patch,cmd.operation_id)
        assert call(dsn,run_one_agent_step,worker_id="retention-blocked-agent",
            executor=lambda *args:invoked.append(args)) is None
    assert invoked==[]
    with psycopg.connect(dsn,autocommit=True) as conn:
        status,version,claims=conn.execute("""SELECT status,version,claim_generation
            FROM operations WHERE operation_id=%s""",(cmd.operation_id,)).fetchone()
        assert status=="QUEUED" and claims==0
        assert rows(conn,"procedure_agent_operation_results","operation_id",cmd.operation_id)==[]
    # Explicit cleanup is a separate Runtime owner action, not an
    # implicit side effect of the evidence exclusion.
    call(dsn,cancel_operation,actor(uid),CancelOperationCommand(operation_id=cmd.operation_id,
        expected_version=version,idempotency_key=uuid4().hex))


def test_recurring_assessment_reconciliation_allows_fresh_unknown_without_old_credit(dsn,monkeypatch):
    from test_p3_f103_recurring_metric_assessment import past_cycle,candidate,review_command,accept,read
    uid,iid,conv,goal,request,slots=past_cycle(dsn,monkeypatch,"UTC")
    _,_,auth,_,saved,change=fixture(dsn,uid,iid)
    cand=candidate(dsn,uid,request)
    assert cand.snapshot.disposition=="MET"
    assessment=accept(dsn,uid,authorize(dsn,uid,iid,review_command(dsn,uid,iid,conv,cand)))
    _,report,confirmation=slots[0]
    with psycopg.connect(dsn,autocommit=True) as conn:
        approval=conn.execute("SELECT approval_turn_id FROM task_user_confirmations WHERE confirmation_id=%s",
            (confirmation.confirmation_id,)).fetchone()[0]
        before=rows(conn,"goal_outcome_assessments","assessment_id",assessment.entity_id)
    target=prepare_target(dsn,uid,iid,auth,saved,change,source(conv,approval))
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert dependency(conn,uid,iid,assessment.entity_id,saved.memory_id,"goal_assessment")
        assert not dependency(conn,uid,iid,report.report_id,saved.memory_id,"task_outcome")
    target=exclude(dsn,auth,target,"TASK","task_confirmation",confirmation.confirmation_id,
        "TASK_CONFIRMATION_EXCLUDED")
    target=exclude(dsn,auth,target,"GOAL","goal_assessment",assessment.entity_id,
        "GOAL_ASSESSMENT_EXCLUDED")
    stale=read(dsn,uid,request)
    assert stale.state=="REQUIRES_REASSESSMENT" and stale.recorded_disposition=="MET"
    refreshed=candidate(dsn,uid,request)
    assert refreshed.snapshot.disposition=="UNKNOWN" and refreshed.snapshot.confirmed_count==0
    replacement=accept(dsn,uid,authorize(dsn,uid,iid,review_command(dsn,uid,iid,conv,refreshed)))
    current=read(dsn,uid,request)
    assert current.state=="CURRENT" and current.disposition=="UNKNOWN"
    assert current.assessment_id==replacement.entity_id and current.goal_status=="ACTIVE"
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert rows(conn,"goal_outcome_assessments","assessment_id",assessment.entity_id)==before
        assert conn.execute("SELECT previous_assessment_id FROM goal_outcome_assessments WHERE assessment_id=%s",
            (replacement.entity_id,)).fetchone()==(assessment.entity_id,)
