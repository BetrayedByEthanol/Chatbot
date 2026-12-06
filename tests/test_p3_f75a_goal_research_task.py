"""F7.5a: exact Goal-derived Task + disclosure consent, real P0 worker.

No provider network or live model is used. A successful lookup is metadata
evidence, not independent strategy effectiveness or Task/Goal completion.
"""
from uuid import uuid4

import pytest

from persona_agent.goal_contracts import ResearchGoalTaskCommand,goal_action_approval_phrase
from persona_agent.external_research_contracts import RESEARCH_OPERATION,RESEARCH_RESOURCE


def _command(**changes):
    values=dict(instance_id=uuid4(),expected_generation=1,idempotency_key=uuid4().hex,
        conversation_id=uuid4(),evidence_turn_id=uuid4(),evidence_quote="Research alternatives.",
        research_id=uuid4(),goal_id=uuid4(),expected_goal_version=2,query="local TLS certificate",
        task_id=uuid4(),expected_task_version=1,
        context_review="Only bibliographic metadata; no personal data in query.")
    values.update(changes)
    return ResearchGoalTaskCommand(**values)


def test_disclosure_approval_binds_task_version_query_and_review():
    command=_command()
    phrase=goal_action_approval_phrase(command)
    for change in ({"task_id":uuid4()},{"expected_task_version":2},{"query":"another query"},
                   {"context_review":"Review a different disclosure and context."}):
        assert goal_action_approval_phrase(command.model_copy(update=change))!=phrase
    with pytest.raises(ValueError):
        _command(context_review="short")


def test_research_operation_contract_accepts_only_registered_task_version_shape():
    pytest.importorskip("psycopg")
    from persona_agent.external_research import research_operation
    from persona_agent.operation_contracts import EnqueueOperation
    from persona_agent.external_research_contracts import SYNTHESIS_OPERATION
    command=_command()
    op=research_operation(command)
    assert op.task_id==command.task_id
    assert op.input_versions=={"task":command.expected_task_version}
    assert EnqueueOperation.model_validate(op.model_dump())==op
    for changes in (
        {"input_versions":{}},
        {"input_versions":{"task":0}},
        {"input_versions":{"task":1,"procedure_run":1}},
        {"input_versions":{"persona_instance":1}},
        {"task_id":None},
        {"operation_type":SYNTHESIS_OPERATION},
        {"operation_type":"arbitrary.code.exec"},
    ):
        with pytest.raises(ValueError):
            EnqueueOperation.model_validate({**op.model_dump(),**changes})


def _fixture(dsn):
    pytest.importorskip("psycopg")
    from test_external_strategy_research import setup,QUERY
    from test_phase3_goals import call,actor,turn,authorize
    from test_phase3_tasks import approve
    from persona_agent.goal_research_task import research_task_plan
    from persona_agent.task_state import create_task
    user,instance,conv,goal=setup(dsn)
    text="Plan reference discovery for my approved goal."
    src=turn(dsn,user,instance,conv,text)
    plan=research_task_plan(instance_id=instance,expected_generation=1,
        idempotency_key=uuid4().hex,conversation_id=conv,evidence_turn_id=src.turn_id,
        evidence_quote=text,task_id=uuid4(),goal_id=goal,expected_goal_version=1,query=QUERY)
    plan=approve(dsn,user,instance,plan)
    call(dsn,create_task,actor(user),plan)
    text="Approve only the specified public bibliographic query."
    source=turn(dsn,user,instance,conv,text)
    command=_command(instance_id=instance,conversation_id=conv,evidence_turn_id=source.turn_id,
        evidence_quote=text,goal_id=goal,task_id=plan.task_id,query=QUERY)
    return user,instance,conv,goal,plan,authorize(dsn,user,instance,command)


def _isolate(monkeypatch,rid):
    import persona_agent.operation_scheduler as scheduler
    policy=scheduler._eligible_for_policy
    monkeypatch.setattr(scheduler,"_eligible_for_policy",
        lambda cur,op,selected: op["operation_id"]==rid and policy(cur,op,selected))


def _cancel_task(dsn,user,instance,conv,task):
    from test_phase3_goals import actor,call,turn
    from test_phase3_tasks import approve
    from persona_agent.task_contracts import CancelTaskCommand
    from persona_agent.task_state import cancel_task
    text="Cancel the research task."
    src=turn(dsn,user,instance,conv,text)
    cmd=CancelTaskCommand(instance_id=instance,expected_generation=1,
        idempotency_key=uuid4().hex,conversation_id=conv,evidence_turn_id=src.turn_id,
        evidence_quote=text,task_id=task,expected_task_version=1)
    call(dsn,cancel_task,actor(user),approve(dsn,user,instance,cmd))


def test_task_bound_research_uses_existing_worker_and_separate_candidate_approval(dsn,monkeypatch):
    import psycopg
    from psycopg.pq import TransactionStatus
    from test_external_strategy_research import REFERENCE,QUERY,read,candidate
    from test_phase3_goals import call,actor
    from test_mvp06d_strategy_research import select_command
    from persona_agent.external_research import stage_external_research,run_one_external_research,research_operation
    from persona_agent.goal_research_task import request_goal_research_task
    from persona_agent.operation_scheduler import enqueue_operation,claim_operation
    from persona_agent.goal_state import list_goals,propose_goal_strategy,select_goal_strategy
    from persona_agent.task_state import list_tasks
    from persona_agent.runtime import PermissionDenied,VersionConflict
    from workflow_evidence_helpers import link_memory,invalidate
    user,instance,conv,goal,plan,cmd=_fixture(dsn)
    _isolate(monkeypatch,cmd.research_id)
    with pytest.raises(PermissionDenied,match="approved stage"):
        call(dsn,enqueue_operation,actor(user),research_operation(cmd))
    with pytest.raises(PermissionDenied):
        call(dsn,stage_external_research,actor(user),cmd.model_copy(update={"approval_turn_id":None}))
    stage=call(dsn,stage_external_research,actor(user),cmd)
    assert stage.action=="EXTERNAL_RESEARCH_STAGED"
    assert call(dsn,stage_external_research,actor(user),cmd).replayed
    forged=research_operation(cmd).model_copy(update={"task_id":None,"input_versions":{}})
    with pytest.raises(PermissionDenied,match="Task grant mismatch"):
        call(dsn,enqueue_operation,actor(user),forged)
    queued=call(dsn,request_goal_research_task,actor(user),cmd)
    assert queued.status.value=="QUEUED"
    assert call(dsn,request_goal_research_task,actor(user),cmd).replayed
    assert call(dsn,claim_operation,worker_id="generic",capabilities=(RESEARCH_OPERATION,)) is None
    calls=[]
    with psycopg.connect(dsn,autocommit=True) as conn:
        def provider(query):
            assert conn.info.transaction_status==TransactionStatus.IDLE
            calls.append(query)
            return (REFERENCE,)
        lease=run_one_external_research(conn,worker_id="goal-research",provider=provider)
    assert lease.operation_id==cmd.research_id and calls==[QUERY]
    result=read(dsn,user,instance,cmd.research_id)
    assert result.status=="REFERENCES_AVAILABLE" and result.references==(REFERENCE,)
    assert not result.independently_verified
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute(
            "SELECT task_id,input_versions,origin,priority_class,status FROM operations WHERE operation_id=%s",
            (cmd.research_id,)).fetchone()==(plan.task_id,{"task":1},"USER","P1","COMPLETED")
        assert conn.execute(
            "SELECT task_id,context_review FROM goal_research_task_grants WHERE research_id=%s",
            (cmd.research_id,)).fetchone()==(plan.task_id,cmd.context_review)
    assert call(dsn,list_tasks,actor(user),instance,goal)[0].status=="PLANNED"
    assert call(dsn,list_goals,actor(user),instance)[0].selected_strategy_id is None
    missing=candidate(dsn,user,instance,conv,cmd,result.pins,approved=False)
    with pytest.raises(PermissionDenied):
        call(dsn,propose_goal_strategy,actor(user),missing)
    proposal=candidate(dsn,user,instance,conv,cmd,result.pins)
    call(dsn,propose_goal_strategy,actor(user),proposal)
    assert call(dsn,list_goals,actor(user),instance)[0].selected_strategy_id is None
    selection=select_command(dsn,user,instance,conv,goal,proposal.strategy_id,2)
    with pytest.raises(PermissionDenied):
        call(dsn,select_goal_strategy,actor(user),selection.model_copy(update={"approval_turn_id":None}))
    # F7.5c requires a current contextual review before Task-bound adoption.
    with pytest.raises(VersionConflict,match="contextual suitability"):
        call(dsn,select_goal_strategy,actor(user),selection)
    from test_p3_f75c_goal_research_suitability import approve_suitability
    approve_suitability(dsn,user,instance,conv,goal,proposal.strategy_id)
    call(dsn,select_goal_strategy,actor(user),selection)
    assert call(dsn,list_goals,actor(user),instance)[0].selected_strategy_id==proposal.strategy_id
    assert read(dsn,user,instance,cmd.research_id).references==(REFERENCE,)
    invalidate(dsn,user,instance,link_memory(dsn,user,instance,conv,plan.approval_turn_id),"EXPIRE")
    assert read(dsn,user,instance,cmd.research_id).status=="SOURCE_UNAVAILABLE"
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT strategy_research_usable(%s,%s,%s)",
                            (user,instance,proposal.strategy_id)).fetchone()==(False,)


@pytest.mark.parametrize("change",["cancel","withdraw_task","withdraw_disclosure"])
@pytest.mark.parametrize("timing",["queued","during_provider"])
def test_revoked_task_research_cannot_accept_or_disclose_new_work(dsn,monkeypatch,change,timing):
    import psycopg
    from test_external_strategy_research import REFERENCE,read,cancel
    from test_phase3_goals import call,actor
    from persona_agent.goal_research_task import request_goal_research_task
    from persona_agent.external_research import run_one_external_research
    from workflow_evidence_helpers import link_memory,invalidate
    user,instance,conv,goal,plan,cmd=_fixture(dsn)
    _isolate(monkeypatch,cmd.research_id)
    call(dsn,request_goal_research_task,actor(user),cmd)
    def revoke():
        if change=="cancel":
            _cancel_task(dsn,user,instance,conv,plan.task_id)
        else:
            turn=plan.approval_turn_id if change=="withdraw_task" else cmd.approval_turn_id
            invalidate(dsn,user,instance,link_memory(dsn,user,instance,conv,turn),"EXPIRE")
    calls=[]
    def provider(query):
        calls.append(query)
        revoke()
        return (REFERENCE,)
    if timing=="queued":
        revoke()
        try:
            assert call(dsn,run_one_external_research,worker_id="research",
                        provider=lambda _:pytest.fail("revoked query must not be sent")) is None
        finally:
            cancel(dsn,user,cmd.research_id)
        assert not calls
    else:
        lease=call(dsn,run_one_external_research,worker_id="research",provider=provider)
        assert lease.operation_id==cmd.research_id and calls==[cmd.query]
    assert read(dsn,user,instance,cmd.research_id).references==()
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT status FROM operations WHERE operation_id=%s",
                            (cmd.research_id,)).fetchone()==(
                                "CANCELLED" if timing=="queued" else "FAILED",)
        assert conn.execute("SELECT count(*) FROM external_strategy_research_results WHERE research_id=%s",
                            (cmd.research_id,)).fetchone()==(0,)


@pytest.mark.parametrize("empty",[False,True])
def test_provider_failure_or_empty_result_does_not_finish_task(dsn,monkeypatch,empty):
    from test_external_strategy_research import read
    from test_phase3_goals import call,actor
    from persona_agent.goal_research_task import request_goal_research_task
    from persona_agent.external_research import run_one_external_research
    from persona_agent.task_state import list_tasks
    user,instance,conv,goal,plan,cmd=_fixture(dsn)
    _isolate(monkeypatch,cmd.research_id)
    call(dsn,request_goal_research_task,actor(user),cmd)
    def provider(query):
        if empty:
            return ()
        raise OSError("fixture provider unavailable")
    call(dsn,run_one_external_research,worker_id="research",provider=provider)
    assert read(dsn,user,instance,cmd.research_id).status==("NO_ELIGIBLE_SOURCE" if empty else "FAILED")
    assert call(dsn,list_tasks,actor(user),instance,goal)[0].status=="PLANNED"


def test_research_task_query_and_version_cannot_be_substituted(dsn):
    from test_phase3_goals import actor,call,authorize
    from persona_agent.external_research import stage_external_research
    from persona_agent.runtime import PermissionDenied,VersionConflict
    user,instance,conv,goal,plan,cmd=_fixture(dsn)
    for changes,error in (({"query":"different query"},PermissionDenied),
                          ({"expected_task_version":2},VersionConflict)):
        altered=cmd.model_copy(update={**changes,"idempotency_key":uuid4().hex,"approval_turn_id":None})
        with pytest.raises(error):
            call(dsn,stage_external_research,actor(user),authorize(dsn,user,instance,altered))
    call(dsn,stage_external_research,actor(user),cmd)
    duplicate=cmd.model_copy(update={"research_id":uuid4(),"idempotency_key":uuid4().hex,"approval_turn_id":None})
    with pytest.raises(VersionConflict,match="already has a staged attempt"):
        call(dsn,stage_external_research,actor(user),authorize(dsn,user,instance,duplicate))
