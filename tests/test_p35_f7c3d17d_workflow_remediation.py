"""F7c3d17d: real reviewed workflow evidence, without workflow mutation."""
from dataclasses import replace
from types import SimpleNamespace
from uuid import uuid4

import pytest
psycopg=pytest.importorskip("psycopg")
from psycopg.rows import dict_row

from persona_agent.goal_contracts import ReadGoalOutcome
from persona_agent.goal_outcome import read_goal_outcome,review_goal_outcome
from persona_agent.goal_state import list_goal_evidence
from persona_agent.memory_owner_remediation import (
    preview_owner_remediation,apply_owner_remediation,read_owner_remediation_receipt,
)
from persona_agent.memory_owner_remediation_restore import capture_remediation_checkpoint,remediation_schema_evidence
from persona_agent.procedure_learning_state import (
    evaluate_procedure_run,propose_procedure_adaptation,read_procedure_evaluations,read_procedure_adaptation,
)
from persona_agent.runtime import PermissionDenied,VersionConflict
from persona_agent.task_state import list_tasks
from test_phase1_conversation import seed,call,actor
from test_phase2_memory import turn
from test_phase3_goals import outcome_report,outcome_review,outcome_window,authorize
from test_phase3_tasks import make_goal,make_task,report_done,confirm_done,edge
from test_phase3_learning import prepared_variant_run,evaluation_command,proposal_command
from test_phase3_runs import record as record_step
from test_p35_f7c3d3_source_withdrawal import revision
from test_p35_f7c3d4_memory_erasure_preparation import fixture
from test_p35_f7c3d17b_conversation_remediation import review_exclusion
from test_p35_f7c3d17c_dialogue_tool_remediation import prepare_target


def updated_target(dsn,auth,target):
    return target.model_copy(update={
        "expected_historical_revision":revision(dsn,auth.user_id,auth.instance_id)})


def marker(conn,uid,iid,oid,surface):
    return conn.execute("SELECT workflow_retention_excluded(%s,%s,%s,%s)",
        (uid,iid,oid,surface)).fetchone()[0]


def exclude(dsn,auth,target,owner,surface,oid,outcome,*,monkeypatch=None):
    target=updated_target(dsn,auth,target)
    request=review_exclusion(dsn,auth,target,owner,surface,oid)
    p=call(dsn,preview_owner_remediation,auth,request)
    assert p["remediation_allowed"],p
    assert p["plan"]["outcome"]==outcome
    with pytest.raises(PermissionDenied):
        call(dsn,apply_owner_remediation,replace(auth,principal_id=uuid4()),request,
            confirmed_sha256=p["approval_sha256"])
    if monkeypatch is not None:
        import persona_agent.memory_owner_remediation as remediation
        def fail_receipt(*args,**kwargs):
            raise VersionConflict("forced workflow receipt rollback")
        with monkeypatch.context() as patch:
            patch.setattr(remediation,"_receipt",fail_receipt)
            with pytest.raises(VersionConflict,match="forced workflow receipt rollback"):
                call(dsn,apply_owner_remediation,auth,request,confirmed_sha256=p["approval_sha256"])
        assert revision(dsn,auth.user_id,auth.instance_id)==target.expected_historical_revision
        assert call(dsn,preview_owner_remediation,auth,request)["approval_sha256"]==p["approval_sha256"]
    result=call(dsn,apply_owner_remediation,auth,request,confirmed_sha256=p["approval_sha256"])
    assert result["remediation_committed"] and result["outcome"]==outcome
    assert not result["execution_authorized"] and not result["erasure_confirmed"]
    assert not result["dependency_closure_complete"] and not result["propagation_complete"]
    assert revision(dsn,auth.user_id,auth.instance_id)==target.expected_historical_revision+1
    assert call(dsn,apply_owner_remediation,auth,request,confirmed_sha256=p["approval_sha256"])["replayed"]
    assert call(dsn,read_owner_remediation_receipt,auth,request.request_id)["historical_only"]
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert marker(conn,auth.user_id,auth.instance_id,oid,surface)
    return updated_target(dsn,auth,target)


def test_goal_report_and_inherited_assessment_exclusion_preserve_objective(dsn,monkeypatch):
    uid,iid,sibling=seed(dsn,two=True)
    _,_,auth,_,saved,change=fixture(dsn,uid,iid)
    conv=uuid4()
    goal=make_goal(dsn,uid,iid,conv)
    first,progress=outcome_report(dsn,uid,iid,conv,goal,1,
        "I met my meal target this week.","SUCCESS_REPORTED")
    contrary,progress=outcome_report(dsn,uid,iid,conv,goal,progress.goal_version,
        "Actually I missed the agreed target.","OBSTACLE")
    window=outcome_window(dsn,goal)
    review=outcome_review(dsn,uid,iid,conv,goal,progress.goal_version,window,
        disposition="NOT_MET",report_ids=(first.evidence_id,contrary.evidence_id))
    result=call(dsn,review_goal_outcome,actor(uid),authorize(dsn,uid,iid,review))
    assessment=result.entity_id
    read=ReadGoalOutcome(instance_id=iid,goal_id=goal,window=window)
    assert call(dsn,read_goal_outcome,actor(uid),read).disposition=="NOT_MET"
    source=SimpleNamespace(conversation_id=conv,turn_id=contrary.evidence_turn_id)
    target=prepare_target(dsn,uid,iid,auth,saved,change,source)
    with psycopg.connect(dsn,autocommit=True) as conn:
        before=(
            conn.execute("SELECT * FROM goal_records WHERE goal_id=%s",(goal,)).fetchone(),
            conn.execute("SELECT * FROM goal_evidence WHERE evidence_id=%s",(contrary.evidence_id,)).fetchone(),
            conn.execute("SELECT * FROM goal_outcome_assessments WHERE assessment_id=%s",(assessment,)).fetchone(),
        )
        assert conn.execute("SELECT workflow_retention_dependency(%s,%s,%s,%s,'goal_assessment')",
            (uid,iid,assessment,saved.memory_id)).fetchone()==(True,)
        assert conn.execute("SELECT workflow_retention_dependency(%s,%s,%s,%s,'goal_evidence')",
            (uid,iid,first.evidence_id,saved.memory_id)).fetchone()==(False,)
    # Association with the same goal is not exact withdrawal proof.
    rejected=review_exclusion(dsn,auth,target,"GOAL","goal_evidence",first.evidence_id)
    assert "OWNER_REMEDIATION_NOT_ELIGIBLE" in call(dsn,preview_owner_remediation,auth,rejected)["blockers"]
    checkpoint=call(dsn,capture_remediation_checkpoint,auth)
    target=exclude(dsn,auth,target,"GOAL","goal_evidence",contrary.evidence_id,"GOAL_EVIDENCE_EXCLUDED",
        monkeypatch=monkeypatch)
    target=exclude(dsn,auth,target,"GOAL","goal_assessment",assessment,"GOAL_ASSESSMENT_EXCLUDED")
    assert [r.evidence_id for r in call(dsn,list_goal_evidence,actor(uid),iid,goal)]==[first.evidence_id]
    view=call(dsn,read_goal_outcome,actor(uid),read)
    assert view.state=="REQUIRES_REASSESSMENT" and view.disposition=="UNKNOWN"
    assert view.recorded_disposition=="NOT_MET" and view.goal_status=="ACTIVE"
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert before==(
            conn.execute("SELECT * FROM goal_records WHERE goal_id=%s",(goal,)).fetchone(),
            conn.execute("SELECT * FROM goal_evidence WHERE evidence_id=%s",(contrary.evidence_id,)).fetchone(),
            conn.execute("SELECT * FROM goal_outcome_assessments WHERE assessment_id=%s",(assessment,)).fetchone(),
        )
        assert not marker(conn,uid,sibling,assessment,"goal_assessment")
        assert not marker(conn,uid,iid,first.evidence_id,"goal_evidence")
    duplicate=review_exclusion(dsn,auth,target,"GOAL","goal_assessment",assessment)
    assert "OWNER_REMEDIATION_NOT_ELIGIBLE" in call(dsn,preview_owner_remediation,auth,duplicate)["blockers"]
    now=call(dsn,capture_remediation_checkpoint,auth)
    assert now["owner_remediation_count"]==2 and now["checkpoint_sha256"]!=checkpoint["checkpoint_sha256"]
    # A new assessment with clean own sources may not acquire a late pin
    # to withdrawn evidence. Check actual transaction rollback.
    new_source=turn(dsn,uid,iid,conv,"Review a fresh observation.")
    approval=turn(dsn,uid,iid,conv,"I confirm the fresh observation.")
    late=uuid4()
    with psycopg.connect(dsn,autocommit=True) as conn:
        with pytest.raises(psycopg.Error) as error,conn.transaction():
            conn.execute("""INSERT INTO goal_outcome_assessments(assessment_id,goal_id,user_id,instance_id,
                goal_version,window_start_at,window_end_at,disposition,basis,objective_sha256,criterion_sha256,
                source_conversation_id,source_turn_id,approval_turn_id,event_id)
                SELECT %s,goal_id,user_id,instance_id,goal_version+1,window_start_at+interval '1 microsecond',
                    window_end_at,disposition,basis,objective_sha256,criterion_sha256,%s,%s,%s,%s
                FROM goal_outcome_assessments WHERE assessment_id=%s""",
                (late,conv,new_source.turn_id,approval.turn_id,new_source.event_id,assessment))
            conn.execute("""INSERT INTO goal_outcome_report_pins(assessment_id,goal_id,user_id,instance_id,evidence_id)
                VALUES(%s,%s,%s,%s,%s)""",(late,goal,uid,iid,contrary.evidence_id))
        assert error.value.sqlstate=="P7501"
        assert conn.execute("SELECT count(*) FROM goal_outcome_assessments WHERE assessment_id=%s",(late,)).fetchone()==(0,)


def test_task_report_and_confirmation_exclusions_do_not_rewrite_completion(dsn):
    uid,iid,sibling=seed(dsn,two=True)
    _,_,auth,_,saved,change=fixture(dsn,uid,iid)
    conv=uuid4()
    goal=make_goal(dsn,uid,iid,conv)
    first,_,_=make_task(dsn,uid,iid,conv,goal,1)
    second,_,_=make_task(dsn,uid,iid,conv,goal,2,title="Second action")
    edge(dsn,uid,iid,conv,second,first,3)
    reported=report_done(dsn,uid,iid,conv,first,1)
    confirm_done(dsn,uid,iid,conv,first,2,reported.report_id)
    assert next(t for t in call(dsn,list_tasks,actor(uid),iid,goal) if t.task_id==second).actionable
    with psycopg.connect(dsn,autocommit=True) as conn:
        source_id=conn.execute("SELECT source_turn_id FROM task_outcome_reports WHERE report_id=%s",
            (reported.report_id,)).fetchone()[0]
        confirmation=conn.execute("SELECT confirmation_id FROM task_user_confirmations WHERE task_id=%s",
            (first,)).fetchone()[0]
    target=prepare_target(dsn,uid,iid,auth,saved,change,SimpleNamespace(conversation_id=conv,turn_id=source_id))
    with psycopg.connect(dsn,autocommit=True) as conn:
        before=(
            conn.execute("SELECT * FROM goal_tasks WHERE task_id=%s",(first,)).fetchone(),
            conn.execute("SELECT * FROM task_outcome_reports WHERE report_id=%s",(reported.report_id,)).fetchone(),
            conn.execute("SELECT * FROM task_user_confirmations WHERE confirmation_id=%s",(confirmation,)).fetchone(),
        )
    target=exclude(dsn,auth,target,"TASK","task_outcome",reported.report_id,"TASK_OUTCOME_EXCLUDED")
    target=exclude(dsn,auth,target,"TASK","task_confirmation",confirmation,"TASK_CONFIRMATION_EXCLUDED")
    items={t.task_id:t for t in call(dsn,list_tasks,actor(uid),iid,goal)}
    assert items[first].status=="USER_CONFIRMED" and not items[second].actionable
    assert not items[second].dispatch_authorized
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert before==(
            conn.execute("SELECT * FROM goal_tasks WHERE task_id=%s",(first,)).fetchone(),
            conn.execute("SELECT * FROM task_outcome_reports WHERE report_id=%s",(reported.report_id,)).fetchone(),
            conn.execute("SELECT * FROM task_user_confirmations WHERE confirmation_id=%s",(confirmation,)).fetchone(),
        )
        assert conn.execute("SELECT workflow_task_report_current(%s,%s,%s)",(uid,iid,reported.report_id)).fetchone()==(False,)
        assert conn.execute("SELECT workflow_task_confirmation_current(%s,%s,%s)",(uid,iid,confirmation)).fetchone()==(False,)
        assert not marker(conn,uid,sibling,confirmation,"task_confirmation")


def test_procedure_step_evaluation_and_proposal_exclusions_preserve_method(dsn):
    uid,iid,conv,template,variant,run=prepared_variant_run(dsn,"PARAMETERIZED")
    _,_,auth,_,saved,change=fixture(dsn,uid,iid)
    step=record_step(dsn,uid,iid,conv,run,1,"generate",1,"FAILED",
        detail="The initial hostname did not resolve in the test environment")
    assessed=evaluation_command(dsn,uid,iid,conv,run,2,outcome="USER_REPORTED_FAILURE",
        cause="ENVIRONMENT",step_events=(step.step_event_id,))
    call(dsn,evaluate_procedure_run,actor(uid),assessed)
    proposed=proposal_command(dsn,uid,iid,conv,assessed.evaluation_id,variant,1,
        params={"hostname":"localhost","days":60})
    call(dsn,propose_procedure_adaptation,actor(uid),proposed)
    assert call(dsn,read_procedure_adaptation,actor(uid),iid,proposed.proposal_id).status=="PROPOSED"
    with psycopg.connect(dsn,autocommit=True) as conn:
        source_id=conn.execute("SELECT source_turn_id FROM procedure_run_step_events WHERE step_event_id=%s",
            (step.step_event_id,)).fetchone()[0]
    target=prepare_target(dsn,uid,iid,auth,saved,change,SimpleNamespace(conversation_id=conv,turn_id=source_id))
    with psycopg.connect(dsn,autocommit=True) as conn:
        before=(
            conn.execute("SELECT * FROM procedure_runs WHERE run_id=%s",(run,)).fetchone(),
            conn.execute("SELECT * FROM personalized_procedures WHERE variant_id=%s",(variant,)).fetchone(),
            conn.execute("SELECT * FROM procedure_run_step_events WHERE step_event_id=%s",(step.step_event_id,)).fetchone(),
            conn.execute("SELECT * FROM procedure_run_evaluations WHERE evaluation_id=%s",(assessed.evaluation_id,)).fetchone(),
            conn.execute("SELECT * FROM procedure_adaptation_proposals WHERE proposal_id=%s",(proposed.proposal_id,)).fetchone(),
        )
    for surface,oid,outcome in (
        ("run_step_event",step.step_event_id,"STEP_EVENT_EXCLUDED"),
        ("procedure_evaluation",assessed.evaluation_id,"PROCEDURE_EVALUATION_EXCLUDED"),
        ("procedure_proposal",proposed.proposal_id,"PROCEDURE_PROPOSAL_EXCLUDED"),
    ):
        target=exclude(dsn,auth,target,"PROCEDURE",surface,oid,outcome)
    evaluation=call(dsn,read_procedure_evaluations,actor(uid),iid,run)[0]
    assert evaluation.outcome=="USER_REPORTED_FAILURE" and not evaluation.evidence_current
    assert call(dsn,read_procedure_adaptation,actor(uid),iid,proposed.proposal_id).status=="STALE"
    fresh=turn(dsn,uid,iid,conv,"Please assess a new method.")
    late=uuid4()
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert before==(
            conn.execute("SELECT * FROM procedure_runs WHERE run_id=%s",(run,)).fetchone(),
            conn.execute("SELECT * FROM personalized_procedures WHERE variant_id=%s",(variant,)).fetchone(),
            conn.execute("SELECT * FROM procedure_run_step_events WHERE step_event_id=%s",(step.step_event_id,)).fetchone(),
            conn.execute("SELECT * FROM procedure_run_evaluations WHERE evaluation_id=%s",(assessed.evaluation_id,)).fetchone(),
            conn.execute("SELECT * FROM procedure_adaptation_proposals WHERE proposal_id=%s",(proposed.proposal_id,)).fetchone(),
        )
        with pytest.raises(psycopg.Error) as error:
            conn.execute("""INSERT INTO procedure_adaptation_proposals(proposal_id,evaluation_id,run_id,variant_id,
                user_id,instance_id,expected_revision,template_version,policy,parameters,step_text_overrides,reason,
                source_conversation_id,source_turn_id,source_quote,event_id)
                SELECT %s,evaluation_id,run_id,variant_id,user_id,instance_id,expected_revision,template_version,
                    policy,parameters,step_text_overrides,reason,%s,%s,'Please assess a new method.',%s
                FROM procedure_adaptation_proposals WHERE proposal_id=%s""",
                (late,conv,fresh.turn_id,fresh.event_id,proposed.proposal_id))
        assert error.value.sqlstate=="P7501"
        assert conn.execute("SELECT count(*) FROM procedure_adaptation_proposals WHERE proposal_id=%s",(late,)).fetchone()==(0,)
    with psycopg.connect(dsn,autocommit=True,row_factory=dict_row) as conn:
        with conn.transaction(force_rollback=True):
            conn.execute("ALTER TABLE procedure_run_evaluations DISABLE TRIGGER zz_workflow_retention_procedure_evaluation")
            with conn.cursor() as cur,pytest.raises(VersionConflict,match="trigger"):
                remediation_schema_evidence(cur)
