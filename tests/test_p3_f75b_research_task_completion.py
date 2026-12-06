"""F7.5b: actual owner verification of bounded research metadata, not advice quality."""
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest

from persona_agent.task_outcome_contracts import (
    ResearchReferenceCriterion,TextStatisticsCriterion,ReadAgentTaskOutcome,
    AcceptAgentTaskOutcome,ResearchTaskEvidencePin,AgentTaskOutcomeAssessment,
)
from persona_agent.external_research_contracts import RESEARCH_TASK_CRITERION

QUERY="local TLS certificate"


def test_research_criterion_and_legacy_contract_roundtrip():
    args=dict(instance_id=uuid4(),task_id=uuid4(),operation_id=uuid4())
    for criterion in (ResearchReferenceCriterion(query=QUERY),
                      TextStatisticsCriterion(input_text="one two",max_words=2)):
        original=ReadAgentTaskOutcome(**args,criterion=criterion)
        assert ReadAgentTaskOutcome.model_validate_json(original.model_dump_json())==original
    assert ResearchReferenceCriterion(query=QUERY).render()==RESEARCH_TASK_CRITERION
    for query in (" ", " leading space","trailing space ","bad\nquery","a"*101):
        with pytest.raises(ValueError):
            ResearchReferenceCriterion(query=query)
    with pytest.raises(ValueError):
        ResearchReferenceCriterion(query=QUERY,verified=True)
    proof=ResearchTaskEvidencePin(goal_id=uuid4(),task_version=1,operation_version=2,
        claim_generation=1,selection_generation=1,memory_revision=0,criterion_sha256="a"*64,
        result_sha256="b"*64,query_sha256="c"*64,reference_count=0)
    with pytest.raises(ValueError):
        AgentTaskOutcomeAssessment(task_id=args["task_id"],operation_id=args["operation_id"],
            disposition="MATCHED",reason="CRITERION_MATCHED",proof=proof)


def _owner(user):
    from persona_agent.lifecycle import TrustedPlatformActor
    return TrustedPlatformActor(user_id=user,source_id="task.outcome_verification.v1")


def _command(cmd):
    return AcceptAgentTaskOutcome(instance_id=cmd.instance_id,task_id=cmd.task_id,
        operation_id=cmd.research_id,criterion=ResearchReferenceCriterion(query=cmd.query),
        expected_task_version=cmd.expected_task_version,expected_generation=cmd.expected_generation,
        idempotency_key=uuid4().hex)


def _read(dsn,user,command):
    from test_phase3_goals import call
    from persona_agent.task_outcome import read_agent_task_outcome
    return call(dsn,read_agent_task_outcome,_owner(user),
        ReadAgentTaskOutcome(instance_id=command.instance_id,task_id=command.task_id,
            operation_id=command.operation_id,criterion=command.criterion))


def _accept(dsn,user,command):
    from test_phase3_goals import call
    from persona_agent.task_completion import accept_agent_task_outcome
    return call(dsn,accept_agent_task_outcome,_owner(user),command)


def _lookup(dsn,monkeypatch,fixture,mode="success"):
    from test_external_strategy_research import REFERENCE
    from test_p3_f75a_goal_research_task import _isolate
    from test_phase3_goals import call,actor
    from persona_agent.goal_research_task import request_goal_research_task
    from persona_agent.external_research import run_one_external_research
    user,_,_,_,_,cmd=fixture
    _isolate(monkeypatch,cmd.research_id)
    call(dsn,request_goal_research_task,actor(user),cmd)
    if mode=="queued":
        return
    def provider(query):
        assert query==cmd.query
        if mode=="failed":
            raise OSError("fixture failure")
        return () if mode=="empty" else (REFERENCE,)
    lease=call(dsn,run_one_external_research,worker_id="research-completion",provider=provider)
    assert lease.operation_id==cmd.research_id


def _views(dsn,user,instance,goal):
    from test_phase3_goals import call,actor
    from persona_agent.task_state import list_tasks
    return {v.task_id:v for v in call(dsn,list_tasks,actor(user),instance,goal)}


def test_verified_research_completion_keeps_references_and_requires_separate_adoption(dsn,monkeypatch):
    import psycopg
    from test_p3_f75a_goal_research_task import _fixture
    from test_external_strategy_research import REFERENCE,read,candidate
    from test_mvp06d_strategy_research import select_command
    from test_phase3_goals import call,actor
    from persona_agent.goal_state import list_goals,propose_goal_strategy,select_goal_strategy
    from persona_agent.task_completion import accept_agent_task_outcome
    from persona_agent.runtime import PermissionDenied,VersionConflict,IdempotencyConflict
    f=_fixture(dsn)
    user,instance,conv,goal,plan,cmd=f
    _lookup(dsn,monkeypatch,f)
    command=_command(cmd)
    observed=_read(dsn,user,command)
    assert observed.disposition=="MATCHED" and observed.proof.reference_count==1
    assert not observed.task_completion_changed and not observed.dispatch_authorized
    assert _views(dsn,user,instance,goal)[plan.task_id].status=="PLANNED"
    with pytest.raises(PermissionDenied):
        call(dsn,accept_agent_task_outcome,actor(user),command)
    wrong=command.model_copy(update={"criterion":ResearchReferenceCriterion(query="different query")})
    assert _read(dsn,user,wrong).reason=="INPUT_NOT_APPROVED"
    with pytest.raises(VersionConflict):
        _accept(dsn,user,wrong)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(lambda _: _accept(dsn,user,command),range(2)))
    completed=results[0]
    assert completed.completion_id==results[1].completion_id
    assert sum(r.replayed for r in results)==1
    view=_views(dsn,user,instance,goal)[plan.task_id]
    assert view.status=="AGENT_VERIFIED" and view.effective_completion
    assert view.independently_verified and view.completion_id==completed.completion_id
    assert not view.dispatch_authorized
    with pytest.raises(VersionConflict):
        _accept(dsn,user,command.model_copy(update={"idempotency_key":uuid4().hex}))
    with pytest.raises(IdempotencyConflict):
        _accept(dsn,user,wrong)
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute(
            """SELECT i.kind,c.operation_id,c.reference_count,c.result_sha256
               FROM task_research_completions c JOIN task_completion_identities i USING(completion_id)
               WHERE c.task_id=%s""",(plan.task_id,)).fetchone()==(
                   "AGENT_VERIFIED",cmd.research_id,1,observed.proof.result_sha256)
        assert conn.execute("SELECT count(*) FROM task_agent_completions WHERE task_id=%s",
                            (plan.task_id,)).fetchone()==(0,)
        assert conn.execute("SELECT count(*) FROM procedure_runs WHERE task_id=%s",
                            (plan.task_id,)).fetchone()==(0,)
    result=read(dsn,user,instance,cmd.research_id)
    assert result.references==(REFERENCE,) and not result.independently_verified
    g,=call(dsn,list_goals,actor(user),instance)
    assert g.status=="ACTIVE" and g.version==2 and g.selected_strategy_id is None
    proposal=candidate(dsn,user,instance,conv,cmd,result.pins)
    call(dsn,propose_goal_strategy,actor(user),proposal)
    assert call(dsn,list_goals,actor(user),instance)[0].selected_strategy_id is None
    from test_p3_f75c_goal_research_suitability import approve_suitability
    approve_suitability(dsn,user,instance,conv,goal,proposal.strategy_id)
    call(dsn,select_goal_strategy,actor(user),select_command(
        dsn,user,instance,conv,goal,proposal.strategy_id,2))
    assert _views(dsn,user,instance,goal)[plan.task_id].effective_completion
    assert read(dsn,user,instance,cmd.research_id).references==(REFERENCE,)


@pytest.mark.parametrize("mode,reason",[("queued","OPERATION_NOT_COMPLETED"),
    ("failed","OPERATION_NOT_COMPLETED"),("empty","OUTPUT_MISMATCH")])
def test_unqualified_lookup_cannot_be_accepted(dsn,monkeypatch,mode,reason):
    import psycopg
    from test_p3_f75a_goal_research_task import _fixture
    from test_external_strategy_research import cancel
    from persona_agent.runtime import VersionConflict
    f=_fixture(dsn)
    user,instance,_,goal,plan,cmd=f
    _lookup(dsn,monkeypatch,f,mode)
    command=_command(cmd)
    try:
        assert _read(dsn,user,command).reason==reason
        with pytest.raises(VersionConflict,match=reason):
            _accept(dsn,user,command)
        assert _views(dsn,user,instance,goal)[plan.task_id].status=="PLANNED"
        with psycopg.connect(dsn,autocommit=True) as conn:
            assert conn.execute("SELECT count(*) FROM task_research_completions WHERE task_id=%s",
                                (plan.task_id,)).fetchone()==(0,)
    finally:
        if mode=="queued":
            cancel(dsn,user,cmd.research_id)


def _dependent(dsn,user,instance,conv,goal,task):
    from test_phase3_tasks import make_task,edge,report_done,confirm_done
    downstream,_,_=make_task(dsn,user,instance,conv,goal,2)
    linked=edge(dsn,user,instance,conv,downstream,task,3)
    report=report_done(dsn,user,instance,conv,downstream,linked.version)
    confirmed=confirm_done(dsn,user,instance,conv,downstream,report.version,report.report_id)
    return downstream,confirmed


@pytest.mark.parametrize("source",["task","research"])
def test_source_withdrawal_revokes_completion_and_dependent_evidence(dsn,monkeypatch,source):
    from test_p3_f75a_goal_research_task import _fixture
    from test_external_strategy_research import read
    from workflow_evidence_helpers import link_memory,invalidate
    f=_fixture(dsn)
    user,instance,conv,goal,plan,cmd=f
    saved=link_memory(dsn,user,instance,conv,plan.approval_turn_id if source=="task" else cmd.approval_turn_id)
    _lookup(dsn,monkeypatch,f)
    completed=_accept(dsn,user,_command(cmd))
    downstream,_=_dependent(dsn,user,instance,conv,goal,plan.task_id)
    assert _views(dsn,user,instance,goal)[downstream].effective_completion
    invalidate(dsn,user,instance,saved,"EXPIRE")
    views=_views(dsn,user,instance,goal)
    assert views[plan.task_id].status=="AGENT_VERIFIED"
    assert views[plan.task_id].completion_id==completed.completion_id
    assert views[plan.task_id].needs_reassessment and not views[plan.task_id].effective_completion
    assert views[downstream].needs_reassessment and not views[downstream].effective_completion
    assert read(dsn,user,instance,cmd.research_id).status=="SOURCE_UNAVAILABLE"


def test_withdrawal_after_qualification_rolls_back_completion(dsn,monkeypatch):
    import psycopg
    from test_p3_f75a_goal_research_task import _fixture
    from workflow_evidence_helpers import link_memory,invalidate
    from persona_agent.runtime import VersionConflict
    import persona_agent.task_completion as owner
    f=_fixture(dsn)
    user,instance,conv,goal,plan,cmd=f
    saved=link_memory(dsn,user,instance,conv,cmd.approval_turn_id)
    _lookup(dsn,monkeypatch,f)
    original=owner.read_agent_task_outcome
    def race(connection,actor,command):
        assessment=original(connection,actor,command)
        assert assessment.disposition=="MATCHED"
        invalidate(dsn,user,instance,saved,"EXPIRE")
        return assessment
    monkeypatch.setattr(owner,"read_agent_task_outcome",race)
    with pytest.raises(VersionConflict,match="proof changed"):
        _accept(dsn,user,_command(cmd))
    assert _views(dsn,user,instance,goal)[plan.task_id].status=="PLANNED"
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT count(*) FROM task_research_completions WHERE task_id=%s",
                            (plan.task_id,)).fetchone()==(0,)


def test_late_memory_fence_rolls_back_inserted_completion(dsn,monkeypatch):
    import psycopg
    from test_p3_f75a_goal_research_task import _fixture
    from workflow_evidence_helpers import link_memory,invalidate
    from persona_agent.runtime import VersionConflict
    import persona_agent.research_task_completion as research
    f=_fixture(dsn)
    user,instance,conv,goal,plan,cmd=f
    saved=link_memory(dsn,user,instance,conv,cmd.approval_turn_id)
    _lookup(dsn,monkeypatch,f)
    original=research.lock_scope
    def race(cur,uid,iid):
        invalidate(dsn,user,instance,saved,"EXPIRE")
        return original(cur,uid,iid)
    monkeypatch.setattr(research,"lock_scope",race)
    with pytest.raises(VersionConflict):
        _accept(dsn,user,_command(cmd))
    assert _views(dsn,user,instance,goal)[plan.task_id].status=="PLANNED"
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT count(*) FROM task_research_completions WHERE task_id=%s",
                            (plan.task_id,)).fetchone()==(0,)


def test_reopening_requires_new_consent_and_does_not_restore_old_dependency_pins(dsn,monkeypatch):
    import psycopg
    from test_p3_f75a_goal_research_task import _fixture
    from test_external_strategy_research import read
    from test_phase3_goals import call,actor,turn,authorize
    from test_phase3_tasks import approve
    from persona_agent.task_contracts import ReopenVerifiedAgentTaskCommand
    from persona_agent.task_state import reopen_verified_agent_task
    from persona_agent.external_research import stage_external_research
    from persona_agent.runtime import PermissionDenied,VersionConflict
    f=_fixture(dsn)
    user,instance,conv,goal,plan,cmd=f
    _lookup(dsn,monkeypatch,f)
    completed=_accept(dsn,user,_command(cmd))
    downstream,confirmed=_dependent(dsn,user,instance,conv,goal,plan.task_id)
    msg="The reference retrieval needs a fresh verified lookup."
    source=turn(dsn,user,instance,conv,msg)
    correction=ReopenVerifiedAgentTaskCommand(instance_id=instance,expected_generation=1,
        idempotency_key=uuid4().hex,conversation_id=conv,evidence_turn_id=source.turn_id,
        evidence_quote=msg,task_id=plan.task_id,expected_task_version=completed.version,
        completion_id=completed.completion_id,reason=msg)
    with pytest.raises(PermissionDenied):
        call(dsn,reopen_verified_agent_task,actor(user),correction)
    reopened=call(dsn,reopen_verified_agent_task,actor(user),approve(dsn,user,instance,correction))
    assert reopened.version==3
    views=_views(dsn,user,instance,goal)
    assert views[plan.task_id].status=="PLANNED" and not views[plan.task_id].effective_completion
    assert not views[downstream].effective_completion
    assert read(dsn,user,instance,cmd.research_id).status=="SOURCE_UNAVAILABLE"
    old=_command(cmd).model_copy(update={"expected_task_version":reopened.version})
    with pytest.raises(VersionConflict):
        _accept(dsn,user,old)
    msg="Authorize only the same public bibliographic query for a fresh lookup."
    src=turn(dsn,user,instance,conv,msg)
    fresh=cmd.model_copy(update={"research_id":uuid4(),"idempotency_key":uuid4().hex,
        "expected_task_version":reopened.version,"expected_goal_version":4,
        "evidence_turn_id":src.turn_id,"evidence_quote":msg,"approval_turn_id":None})
    with pytest.raises(PermissionDenied):
        call(dsn,stage_external_research,actor(user),fresh)
    fresh=authorize(dsn,user,instance,fresh)
    # Restore the original worker policy before installing the new exact filter.
    monkeypatch.undo()
    _lookup(dsn,monkeypatch,(*f[:-1],fresh))
    replacement=_accept(dsn,user,_command(fresh))
    assert replacement.completion_id!=completed.completion_id
    views=_views(dsn,user,instance,goal)
    assert views[plan.task_id].effective_completion and views[plan.task_id].version==4
    assert views[downstream].status=="USER_CONFIRMED" and not views[downstream].effective_completion
    assert read(dsn,user,instance,cmd.research_id).status=="SOURCE_UNAVAILABLE"
    assert read(dsn,user,instance,fresh.research_id).status=="REFERENCES_AVAILABLE"
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT count(*) FROM task_research_completions WHERE task_id=%s",
                            (plan.task_id,)).fetchone()==(2,)
        assert conn.execute(
            "SELECT prerequisite_confirmation_id FROM task_confirmation_prerequisites WHERE confirmation_id=%s",
            (confirmed.confirmation_id,)).fetchone()==(completed.completion_id,)


def test_reference_expiry_revokes_accepted_completion(dsn,monkeypatch):
    import psycopg
    from test_p3_f75a_goal_research_task import _fixture
    from test_external_strategy_research import read
    import persona_agent.external_research as research
    f=_fixture(dsn)
    user,instance,_,goal,plan,cmd=f
    # Shorten the actual provider-result TTL in the fixture, preserving the
    # immutable result and database clock-based eligibility predicate.
    monkeypatch.setattr(research,"RESULT_TTL_DAYS",15/86400)
    _lookup(dsn,monkeypatch,f)
    completed=_accept(dsn,user,_command(cmd))
    assert _views(dsn,user,instance,goal)[plan.task_id].effective_completion
    with psycopg.connect(dsn,autocommit=True) as conn:
        conn.execute(
            """SELECT pg_sleep(GREATEST(0,EXTRACT(EPOCH FROM expires_at-clock_timestamp())+0.01))
               FROM external_strategy_research_results WHERE research_id=%s""",(cmd.research_id,))
    view=_views(dsn,user,instance,goal)[plan.task_id]
    assert view.completion_id==completed.completion_id and view.needs_reassessment
    assert not view.effective_completion
    assert read(dsn,user,instance,cmd.research_id).status=="SOURCE_UNAVAILABLE"
