"""F7c3d17f: exact derived reviews and shared publisher provenance."""
from types import SimpleNamespace
from uuid import uuid4

import pytest
psycopg=pytest.importorskip("psycopg")
from psycopg.rows import dict_row

from persona_agent.runtime import PermissionDenied,VersionConflict
from persona_agent.memory_owner_remediation_restore import remediation_schema_evidence
from test_p35_f7c3d4_memory_erasure_preparation import fixture
from test_p35_f7c3d17c_dialogue_tool_remediation import prepare_target
from test_p35_f7c3d17d_workflow_remediation import exclude,marker
from test_p35_f7c3d17e_workflow_authority_remediation import dependency,rows


def source(conv,turn_id):
    return SimpleNamespace(conversation_id=conv,turn_id=turn_id)


def test_strategy_and_learning_exclusions_preserve_selected_strategy(dsn,monkeypatch):
    from test_goal_learning import setup_review,read,command,accept
    from test_strategy_effectiveness import _read
    uid,iid,conv,goal,first,second,selection,window,outcome,feedback,review=setup_review(dsn)
    _,_,auth,_,saved,change=fixture(dsn,uid,iid)
    initial=read(dsn,uid,iid,goal)
    learning=accept(dsn,uid,iid,command(dsn,uid,iid,conv,goal,initial))
    assert read(dsn,uid,iid,goal).review_state=="ACCEPTED"
    with psycopg.connect(dsn,autocommit=True) as conn:
        before=(
            rows(conn,"goal_records","goal_id",goal),
            rows(conn,"goal_strategy_selections","selection_id",selection),
            rows(conn,"goal_outcome_assessments","assessment_id",outcome.entity_id),
            rows(conn,"goal_strategy_effectiveness_reviews","review_id",review.entity_id),
            rows(conn,"goal_learning_reviews","learning_id",learning.entity_id),
        )
    target=prepare_target(dsn,uid,iid,auth,saved,change,source(conv,feedback.evidence_turn_id))
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert dependency(conn,uid,iid,learning.entity_id,saved.memory_id,"goal_learning")
        assert not dependency(conn,uid,iid,outcome.entity_id,saved.memory_id,"goal_assessment")
    target=exclude(dsn,auth,target,"GOAL","strategy_effectiveness",review.entity_id,
        "STRATEGY_EFFECTIVENESS_EXCLUDED",monkeypatch=monkeypatch)
    target=exclude(dsn,auth,target,"GOAL","goal_learning",learning.entity_id,"GOAL_LEARNING_EXCLUDED")
    strategy=_read(dsn,uid,iid,goal)
    assert strategy.selected_strategy_id==first and strategy.reviews[0].state=="REQUIRES_REASSESSMENT"
    stale=read(dsn,uid,iid,goal)
    assert stale.latest_learning_id==learning.entity_id
    assert stale.review_state=="REASSESSMENT_REQUIRED" and stale.accepted_recommendation is None
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert before==(
            rows(conn,"goal_records","goal_id",goal),
            rows(conn,"goal_strategy_selections","selection_id",selection),
            rows(conn,"goal_outcome_assessments","assessment_id",outcome.entity_id),
            rows(conn,"goal_strategy_effectiveness_reviews","review_id",review.entity_id),
            rows(conn,"goal_learning_reviews","learning_id",learning.entity_id),
        )


def test_reviewed_plan_inherits_exact_contribution_and_allows_fresh_review(dsn):
    from test_goal_planning import setup,create_planning_goal,contribution_command,accept_contribution
    from test_goal_planning import plan,plan_command,accept_plan
    uid,iid,conv,(parent,)=setup(dsn,1)
    _,_,auth,_,saved,change=fixture(dsn,uid,iid)
    child=create_planning_goal(dsn,uid,iid,conv,"inspect damaged part",parent=parent)
    cmd=contribution_command(dsn,uid,iid,conv,parent,child)
    contribution=accept_contribution(dsn,uid,iid,cmd)
    reviewed=accept_plan(dsn,uid,iid,plan_command(dsn,uid,iid,conv,plan(dsn,uid,iid,parent),
        "ADDITIONAL_BRANCH_NEEDED"))
    assert plan(dsn,uid,iid,parent).review_state=="CURRENT"
    with psycopg.connect(dsn,autocommit=True) as conn:
        before=(rows(conn,"goal_records","goal_id",parent),rows(conn,"goal_records","goal_id",child),
            rows(conn,"goal_contribution_reviews","review_id",contribution.entity_id),
            rows(conn,"goal_plan_reviews","review_id",reviewed.entity_id))
    target=prepare_target(dsn,uid,iid,auth,saved,change,source(conv,cmd.evidence_turn_id))
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert dependency(conn,uid,iid,reviewed.entity_id,saved.memory_id,"goal_plan")
    target=exclude(dsn,auth,target,"GOAL","goal_contribution",contribution.entity_id,
        "GOAL_CONTRIBUTION_EXCLUDED")
    target=exclude(dsn,auth,target,"GOAL","goal_plan",reviewed.entity_id,"GOAL_PLAN_EXCLUDED")
    stale=plan(dsn,uid,iid,parent)
    assert stale.review_state=="REASSESSMENT_REQUIRED" and stale.accepted_coverage_decision is None
    assert stale.snapshot.branches[0].contribution_state=="REASSESSMENT_REQUIRED"
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert before==(rows(conn,"goal_records","goal_id",parent),rows(conn,"goal_records","goal_id",child),
            rows(conn,"goal_contribution_reviews","review_id",contribution.entity_id),
            rows(conn,"goal_plan_reviews","review_id",reviewed.entity_id))
    # A new exact approval is independent of the old review's source.
    new=accept_contribution(dsn,uid,iid,contribution_command(dsn,uid,iid,conv,parent,child,
        previous=contribution.entity_id))
    assert new.entity_id!=contribution.entity_id
    assert plan(dsn,uid,iid,parent).snapshot.branches[0].contribution_state=="CURRENT"


def test_shared_publication_withdrawal_denies_cross_scope_use_and_keeps_version_pins(dsn):
    from test_phase3_procedures import seed,publication,definition,variant_command,actor,call
    from test_phase3_runs import start_command,record
    from persona_agent.procedure_contracts import ProcedureComponent
    from persona_agent.procedure_state import (publish_shared_procedure,read_shared_procedure,
        list_shared_procedures,create_personalized_approach,read_personalized_approach)
    from persona_agent.procedure_run_state import start_procedure_run,read_procedure_run
    pub,persona,pid=seed(dsn,grant=True)
    pc=uuid4()
    _,_,auth,_,saved,change=fixture(dsn,pub,pid)
    template=uuid4()
    v1=publication(dsn,pub,persona,pid,pc,template,0,definition())
    first=call(dsn,publish_shared_procedure,actor(pub),v1)
    v2=publication(dsn,pub,persona,pid,pc,template,1,definition(suffix=" v2"))
    second=call(dsn,publish_shared_procedure,actor(pub),v2)
    parent=uuid4()
    composed=definition(suffix=" parent").model_copy(update={"components":(
        ProcedureComponent(alias="leaf",after_step_id="generate",template_id=template,template_version=1),)})
    call(dsn,publish_shared_procedure,actor(pub),publication(dsn,pub,persona,pid,pc,parent,0,composed))
    uid,_,iid=seed(dsn,persona_id=persona)
    conv=uuid4()
    variant=variant_command(dsn,uid,iid,conv,template,1)
    call(dsn,create_personalized_approach,actor(uid),variant)
    run=start_command(dsn,uid,iid,conv,template,variant=variant.variant_id,revision=1)
    call(dsn,start_procedure_run,actor(uid),run)
    nested=start_command(dsn,uid,iid,conv,parent)
    call(dsn,start_procedure_run,actor(uid),nested)
    assert call(dsn,read_procedure_run,actor(uid),iid,nested.run_id).evidence_current
    # The publisher historical fence is shared by the final consumer gate.
    # A conflicting publisher writer causes a bounded denial, not waiting.
    with psycopg.connect(dsn,autocommit=True) as writer,psycopg.connect(dsn,autocommit=True) as reader:
        with writer.transaction():
            writer.execute("SELECT revision FROM historical_recall_revisions WHERE user_id=%s AND instance_id=%s FOR UPDATE",
                (pub,pid))
            assert reader.execute("SELECT lock_shared_template_evidence(%s,1)",(parent,)).fetchone()==(False,)
        assert reader.execute("SELECT lock_shared_template_evidence(%s,1)",(parent,)).fetchone()==(True,)
        before=(rows(reader,"procedure_templates","template_id",template),
            rows(reader,"procedure_template_versions","template_id",template),
            rows(reader,"personalized_procedure_revisions","variant_id",variant.variant_id),
            rows(reader,"procedure_runs","run_id",run.run_id),
            rows(reader,"procedure_runs","run_id",nested.run_id))
    target=prepare_target(dsn,pub,pid,auth,saved,change,source(pc,v1.evidence_turn_id))
    target=exclude(dsn,auth,target,"PROCEDURE","template_publication",first.event_id,
        "TEMPLATE_PUBLICATION_EXCLUDED")
    with pytest.raises(PermissionDenied,match="evidence unavailable"):
        call(dsn,read_shared_procedure,actor(uid),iid,template,1)
    with pytest.raises(PermissionDenied,match="evidence unavailable"):
        call(dsn,read_shared_procedure,actor(uid),iid,parent,1)
    assert call(dsn,read_shared_procedure,actor(uid),iid,template,2).version==2
    assert {x.template_id for x in call(dsn,list_shared_procedures,actor(uid),iid)}=={template}
    assert not call(dsn,read_personalized_approach,actor(uid),iid,variant.variant_id).evidence_current
    assert not call(dsn,read_procedure_run,actor(uid),iid,run.run_id).evidence_current
    assert not call(dsn,read_procedure_run,actor(uid),iid,nested.run_id).evidence_current
    with pytest.raises(VersionConflict,match="source evidence"):
        record(dsn,uid,iid,conv,run.run_id,1,"generate",1,"ATTEMPTED")
    denied=start_command(dsn,uid,iid,conv,parent)
    with pytest.raises(VersionConflict):
        call(dsn,start_procedure_run,actor(uid),denied)
    clean=start_command(dsn,uid,iid,conv,template,version=2)
    call(dsn,start_procedure_run,actor(uid),clean)
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert before==(rows(conn,"procedure_templates","template_id",template),
            rows(conn,"procedure_template_versions","template_id",template),
            rows(conn,"personalized_procedure_revisions","variant_id",variant.variant_id),
            rows(conn,"procedure_runs","run_id",run.run_id),
            rows(conn,"procedure_runs","run_id",nested.run_id))
        assert not marker(conn,uid,iid,first.event_id,"template_publication")
        assert not marker(conn,pub,pid,second.event_id,"template_publication")
        assert rows(conn,"procedure_runs","run_id",denied.run_id)==[]
    with psycopg.connect(dsn,autocommit=True,row_factory=dict_row) as conn:
        with conn.transaction(force_rollback=True):
            conn.execute("ALTER TABLE procedure_runs DISABLE TRIGGER zz_shared_template_use_run")
            with conn.cursor() as cur,pytest.raises(VersionConflict,match="trigger"):
                remediation_schema_evidence(cur)


def test_runtime_branch_inherits_prefix_but_does_not_rewrite_skipped_step(dsn):
    from test_procedure_runtime_branch import setup,confirm_prefix,command,decide,read
    uid,iid,conv,run,goal,task=setup(dsn)
    _,_,auth,_,saved,change=fixture(dsn,uid,iid)
    confirmed=confirm_prefix(dsn,uid,iid,conv,run)
    decide(dsn,uid,iid,command(dsn,uid,iid,conv,run,"SKIP"))
    assert read(dsn,uid,iid,run).steps[-1].status=="SKIPPED"
    with psycopg.connect(dsn,autocommit=True) as conn:
        oid=conn.execute("SELECT decision_id FROM procedure_runtime_branch_decisions WHERE run_id=%s",(run,)).fetchone()[0]
        approval=conn.execute("SELECT approval_turn_id FROM procedure_run_step_events WHERE step_event_id=%s",
            (confirmed.step_event_id,)).fetchone()[0]
        before=(rows(conn,"procedure_runtime_branch_decisions","decision_id",oid),
            rows(conn,"procedure_runs","run_id",run),rows(conn,"procedure_run_steps","run_id",run))
    target=prepare_target(dsn,uid,iid,auth,saved,change,source(conv,approval))
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert dependency(conn,uid,iid,oid,saved.memory_id,"runtime_branch")
    target=exclude(dsn,auth,target,"PROCEDURE","runtime_branch",oid,"RUNTIME_BRANCH_EXCLUDED")
    assert not read(dsn,uid,iid,run).evidence_current
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT workflow_runtime_branch_state(%s,%s,%s)",(uid,iid,run)).fetchone()==("REASSESSMENT_REQUIRED",)
        assert before==(rows(conn,"procedure_runtime_branch_decisions","decision_id",oid),
            rows(conn,"procedure_runs","run_id",run),rows(conn,"procedure_run_steps","run_id",run))



def test_research_suitability_exclusion_preserves_selection(dsn,monkeypatch):
    from test_p3_f75c_goal_research_suitability import _candidate_fixture,approve_suitability,_suitability
    from test_mvp06d_strategy_research import select_command
    from test_phase3_procedures import actor,call
    from persona_agent.goal_state import select_goal_strategy
    with monkeypatch.context() as patch:
        uid,iid,conv,goal,plan,cmd,strategy=_candidate_fixture(dsn,patch)
    _,_,auth,_,saved,change=fixture(dsn,uid,iid)
    approval,review=approve_suitability(dsn,uid,iid,conv,goal,strategy)
    selected=call(dsn,select_goal_strategy,actor(uid),select_command(dsn,uid,iid,conv,goal,strategy,2))
    assert _suitability(dsn,uid,iid,goal,strategy).selected_review_current
    with psycopg.connect(dsn,autocommit=True) as conn:
        before=(rows(conn,"goal_records","goal_id",goal),
            rows(conn,"goal_strategy_selections","goal_id",goal),
            rows(conn,"goal_research_suitability_reviews","review_id",review.entity_id))
    target=prepare_target(dsn,uid,iid,auth,saved,change,source(conv,approval.evidence_turn_id))
    target=exclude(dsn,auth,target,"GOAL","research_suitability",review.entity_id,"RESEARCH_SUITABILITY_EXCLUDED")
    assert not _suitability(dsn,uid,iid,goal,strategy).selected_review_current
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert before==(rows(conn,"goal_records","goal_id",goal),
            rows(conn,"goal_strategy_selections","goal_id",goal),
            rows(conn,"goal_research_suitability_reviews","review_id",review.entity_id))


def test_method_contribution_inherits_exact_report(dsn):
    from test_p3_f87_procedure_semantic_advice import linked,revise,report,begin,approve_contribution,issue
    from test_phase3_procedures import actor,call
    from persona_agent.procedure_contribution import review_procedure_contribution,read_procedure_contribution
    uid,iid,conv,goal,template,variant,strategy=linked(dsn)
    _,_,auth,_,saved,change=fixture(dsn,uid,iid)
    revise(dsn,uid,iid,conv,variant)
    observed=report(dsn,uid,iid,conv,goal,"I have vegetables and rice.","PROGRESS")
    run=begin(dsn,uid,iid,conv,template,variant,revision=2)
    approved=approve_contribution(dsn,uid,iid,conv,variant)
    review=call(dsn,review_procedure_contribution,actor(uid),approved)
    assert issue(dsn,uid,iid,goal,run.run_id) is None
    with psycopg.connect(dsn,autocommit=True) as conn:
        before=(rows(conn,"goal_records","goal_id",goal),
            rows(conn,"personalized_procedure_revisions","variant_id",variant),
            rows(conn,"procedure_runs","run_id",run.run_id),
            rows(conn,"procedure_contribution_reviews","review_id",review.entity_id))
    target=prepare_target(dsn,uid,iid,auth,saved,change,source(conv,observed.evidence_turn_id))
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert dependency(conn,uid,iid,review.entity_id,saved.memory_id,"procedure_contribution")
    target=exclude(dsn,auth,target,"PROCEDURE","procedure_contribution",review.entity_id,
        "PROCEDURE_CONTRIBUTION_EXCLUDED")
    assert issue(dsn,uid,iid,goal,run.run_id)=="PROCEDURE_CONTRIBUTION_REVIEW"
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert before==(rows(conn,"goal_records","goal_id",goal),
            rows(conn,"personalized_procedure_revisions","variant_id",variant),
            rows(conn,"procedure_runs","run_id",run.run_id),
            rows(conn,"procedure_contribution_reviews","review_id",review.entity_id))
