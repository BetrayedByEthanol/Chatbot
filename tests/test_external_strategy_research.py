"""P3-F5a: no network in CI; exercise the actual P0/Goal/Memory boundaries."""
import json
from urllib.parse import parse_qs,urlsplit
from uuid import uuid4

import pytest

from persona_agent.external_research_contracts import (
    ResearchReference,RESEARCH_OPERATION,RESEARCH_RESOURCE,encode_references,result_ref,
)
from persona_agent.external_research_provider import decode_crossref,search_crossref,HOST,MAX_BODY_BYTES
from persona_agent.goal_contracts import ResearchExternalStrategiesCommand,ProposeExternalResearchStrategyCommand


REFERENCE=ResearchReference(doi="10.1234/Example",title="Local TLS certificate methods",
                           publication_year=2024,work_type="journal-article")
QUERY="local TLS certificate"


def provider_payload(items):
    return json.dumps({"status":"ok","message-type":"work-list","message":{"items":items}}).encode()


def item(**updates):
    return {"DOI":"10.1234/Example","title":["Local TLS certificate methods"],
            "published":{"date-parts":[[2024,2,1]]},"type":"journal-article",**updates}


def test_crossref_normalizes_only_reference_metadata_and_deduplicates():
    body=provider_payload([item(abstract="Untrusted content",URL="http://127.0.0.1/secret"),
                           item(DOI="10.1234/example"),item(DOI="not a DOI")])
    assert decode_crossref(body)==(REFERENCE,)
    assert REFERENCE.source_url=="https://doi.org/10.1234/example"
    assert "abstract" not in encode_references((REFERENCE,))
    assert "127.0.0.1" not in encode_references((REFERENCE,))


@pytest.mark.parametrize("body",[
    b"not-json",
    b'{"status":"error"}',
    b'{"status":"ok","message-type":"work-list","message":[]}',
    provider_payload([item()]*5),
    b"x"*(MAX_BODY_BYTES+1),
])
def test_crossref_rejects_malformed_or_oversized_envelope(body):
    with pytest.raises(ValueError):
        decode_crossref(body)


@pytest.mark.parametrize("status,media,encoding,valid",[
    (200,"application/json; charset=UTF-8","identity",True),
    (302,"application/json","identity",False),
    (429,"application/json","identity",False),
    (200,"text/html","identity",False),
    (200,"application/json","gzip",False),
])
def test_fixed_provider_request_and_no_redirects(status,media,encoding,valid):
    calls=[]
    class Response:
        def getheader(self,key,default=None):
            return {"Content-Type":media,"Content-Encoding":encoding}.get(key,default)
        def read(self,limit):
            assert limit==MAX_BODY_BYTES+1
            return provider_payload([item()])
    class Connection:
        def __init__(self,host,timeout):
            assert host==HOST and timeout==10
        def request(self,method,path,headers):
            calls.append((method,path,headers))
        def getresponse(self):
            response=Response()
            response.status=status
            return response
        def close(self):
            calls.append("closed")
    query="TLS & redirect=https://private.example/path"
    if valid:
        assert search_crossref(query,connection_factory=Connection)==(REFERENCE,)
    else:
        with pytest.raises(ValueError):
            search_crossref(query,connection_factory=Connection)
    method,path,headers=calls[0]
    assert method=="GET" and urlsplit(path).path=="/works" and not urlsplit(path).netloc
    assert parse_qs(urlsplit(path).query)=={
        "query.bibliographic":[query],"rows":["4"],"select":["DOI,title,type,published"]}
    assert "Authorization" not in headers and "Cookie" not in headers
    assert calls[1:]==["closed"]


@pytest.fixture
def postgres():
    return pytest.importorskip("psycopg")


def setup(dsn):
    from test_mvp06d_strategy_research import setup as goal_setup
    from test_phase3_goals import call
    from persona_agent.operation_scheduler import configure_resource_pool
    call(dsn,configure_resource_pool,RESEARCH_RESOURCE,capacity_units=8)
    return goal_setup(dsn)


def request(dsn,user,instance,conv,goal,*,approved=True):
    from test_phase3_goals import turn,authorize
    text="Research external scholarly references for this goal."
    src=turn(dsn,user,instance,conv,text)
    cmd=ResearchExternalStrategiesCommand(
        instance_id=instance,expected_generation=1,idempotency_key=uuid4().hex,
        conversation_id=conv,evidence_turn_id=src.turn_id,evidence_quote=text,
        research_id=uuid4(),goal_id=goal,expected_goal_version=1,query=QUERY)
    return authorize(dsn,user,instance,cmd) if approved else cmd


def candidate(dsn,user,instance,conv,cmd,pins,*,approved=True):
    from test_phase3_goals import turn,authorize
    text="Consider this candidate after reviewing the bibliographic reference."
    src=turn(dsn,user,instance,conv,text)
    proposal=ProposeExternalResearchStrategyCommand(
        instance_id=instance,expected_generation=1,idempotency_key=uuid4().hex,
        conversation_id=conv,evidence_turn_id=src.turn_id,evidence_quote=text,
        strategy_id=uuid4(),goal_id=cmd.goal_id,expected_goal_version=cmd.expected_goal_version,
        research_id=cmd.research_id,external_sources=tuple(pins),
        title="Dedicated local certificate approach",approach="Review a dedicated local TLS certificate method",
        suitability_note="Consider only after checking actual applicability",
        limitations="Bibliographic metadata alone is not evidence that the method works.")
    return authorize(dsn,user,instance,proposal) if approved else proposal


def read(dsn,user,instance,rid):
    from test_phase3_goals import call,actor
    from persona_agent.external_research import read_external_research
    return call(dsn,read_external_research,actor(user),instance,rid)


def cancel(dsn,user,rid):
    from test_phase3_goals import actor,call
    from persona_agent.operation_control import CancelOperationCommand,cancel_operation
    import psycopg
    with psycopg.connect(dsn,autocommit=True) as conn:
        version=conn.execute("SELECT version FROM operations WHERE operation_id=%s",(rid,)).fetchone()[0]
    return call(dsn,cancel_operation,actor(user),CancelOperationCommand(
        operation_id=rid,expected_version=version,idempotency_key=uuid4().hex))


def pause(dsn,user,instance,conv,goal):
    from test_phase3_goals import call,actor,turn,authorize
    from persona_agent.goal_contracts import SetGoalStatusCommand
    from persona_agent.goal_state import set_goal_status
    text="Pause this research goal."
    src=turn(dsn,user,instance,conv,text)
    cmd=SetGoalStatusCommand(instance_id=instance,expected_generation=1,
        idempotency_key=uuid4().hex,conversation_id=conv,evidence_turn_id=src.turn_id,
        evidence_quote=text,goal_id=goal,expected_goal_version=1,new_status="PAUSED")
    return call(dsn,set_goal_status,actor(user),authorize(dsn,user,instance,cmd))


def test_external_stage_requires_exact_approval_and_generic_enqueue_cannot_bypass(dsn,postgres,monkeypatch):
    from test_phase3_goals import call,actor
    from persona_agent.external_research import request_external_research,research_operation
    from persona_agent.operation_scheduler import enqueue_operation,claim_operation
    from persona_agent.runtime import PermissionDenied
    user,instance,conv,goal=setup(dsn)
    cmd=request(dsn,user,instance,conv,goal)
    for altered in (cmd.model_copy(update={"approval_turn_id":None}),
                    cmd.model_copy(update={"query":"unapproved disclosure"})):
        with pytest.raises(PermissionDenied):
            call(dsn,request_external_research,actor(user),altered)
    with pytest.raises(PermissionDenied,match="approved stage"):
        call(dsn,enqueue_operation,actor(user),research_operation(cmd))
    with postgres.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT count(*) FROM external_strategy_research WHERE research_id=%s",
                            (cmd.research_id,)).fetchone()==(0,)
        assert conn.execute("SELECT count(*) FROM operations WHERE operation_id=%s",
                            (cmd.research_id,)).fetchone()==(0,)
    queued=call(dsn,request_external_research,actor(user),cmd)
    assert queued.status.value=="QUEUED"
    # Isolate this assertion from unrelated queued work in the session DB.
    # Preserve the real eligibility policy for this exact research row.
    import persona_agent.operation_scheduler as scheduler
    policy=scheduler._eligible_for_policy
    monkeypatch.setattr(scheduler,"_eligible_for_policy",
        lambda cur,op,selected: op["operation_id"]==cmd.research_id and policy(cur,op,selected))
    try:
        # Advertising a capability without the explicit worker type is insufficient.
        assert call(dsn,claim_operation,worker_id="generic",capabilities=(RESEARCH_OPERATION,)) is None
    finally:
        assert cancel(dsn,user,cmd.research_id).value=="CANCELLED"


def test_research_replay_recovers_staged_admission_and_provider_only_gets_query(dsn,postgres):
    from test_phase3_goals import call,actor
    from persona_agent.external_research import (
        stage_external_research,request_external_research,run_one_external_research,
    )
    from persona_agent.goal_state import list_goal_strategies,list_goals
    from persona_agent.runtime import IdempotencyConflict
    from psycopg.pq import TransactionStatus
    user,instance,conv,goal=setup(dsn)
    cmd=request(dsn,user,instance,conv,goal)
    staged=call(dsn,stage_external_research,actor(user),cmd)
    assert staged.action=="EXTERNAL_RESEARCH_STAGED"
    assert read(dsn,user,instance,cmd.research_id).status=="STAGED"
    assert call(dsn,stage_external_research,actor(user),cmd).replayed
    queued=call(dsn,request_external_research,actor(user),cmd)
    assert call(dsn,request_external_research,actor(user),cmd).replayed
    with pytest.raises(IdempotencyConflict):
        call(dsn,stage_external_research,actor(user),cmd.model_copy(update={"query":"tampered query"}))
    calls=[]
    with postgres.connect(dsn,autocommit=True) as conn:
        def provider(query):
            assert conn.info.transaction_status==TransactionStatus.IDLE
            calls.append(query)
            return (REFERENCE,)
        lease=run_one_external_research(conn,worker_id="reference-worker",provider=provider)
    assert lease.operation_id==queued.operation_id and calls==[QUERY]
    view=read(dsn,user,instance,cmd.research_id)
    assert view.status=="REFERENCES_AVAILABLE" and view.references==(REFERENCE,)
    assert view.pins[0].claim_generation==lease.claim_generation
    assert view.expires_at>view.retrieved_at and not view.independently_verified
    assert call(dsn,list_goal_strategies,actor(user),instance,goal)==()
    assert call(dsn,list_goals,actor(user),instance)[0].version==1
    with postgres.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT status,result_ref FROM operations WHERE operation_id=%s",
                            (cmd.research_id,)).fetchone()==(
                                "COMPLETED",result_ref(cmd.research_id,lease.claim_generation))
        assert conn.execute("SELECT active_units FROM execution_resource_pools WHERE resource_key=%s",
                            (RESEARCH_RESOURCE,)).fetchone()==(0,)


def test_reference_candidate_requires_exact_pins_separate_adoption_and_current_sources(dsn,postgres):
    from test_phase3_goals import call,actor
    from test_mvp06d_strategy_research import select_command
    from persona_agent.external_research import request_external_research,run_one_external_research
    from persona_agent.goal_state import propose_goal_strategy,select_goal_strategy,list_goals,list_goal_strategies
    from persona_agent.strategy_research import compare_goal_strategies
    from persona_agent.runtime import PermissionDenied,VersionConflict
    from workflow_evidence_helpers import link_memory,invalidate
    user,instance,conv,goal=setup(dsn)
    cmd=request(dsn,user,instance,conv,goal)
    call(dsn,request_external_research,actor(user),cmd)
    call(dsn,run_one_external_research,worker_id="research",provider=lambda _: (REFERENCE,))
    pin=read(dsn,user,instance,cmd.research_id).pins[0]
    missing=candidate(dsn,user,instance,conv,cmd,[pin],approved=False)
    with pytest.raises(PermissionDenied):
        call(dsn,propose_goal_strategy,actor(user),missing)
    for forged in (pin.model_copy(update={"content_sha256":"0"*64}),
                   pin.model_copy(update={"claim_generation":pin.claim_generation+1}),
                   pin.model_copy(update={"ordinal":2})):
        with pytest.raises(VersionConflict,match="reference unavailable"):
            call(dsn,propose_goal_strategy,actor(user),candidate(dsn,user,instance,conv,cmd,[forged]))
    proposal=candidate(dsn,user,instance,conv,cmd,[pin])
    created=call(dsn,propose_goal_strategy,actor(user),proposal)
    assert created.action=="STRATEGY_PROPOSED"
    assert call(dsn,propose_goal_strategy,actor(user),proposal).replayed
    compared=call(dsn,compare_goal_strategies,actor(user),instance,goal).strategies[0]
    assert compared.source_status=="CURRENT_EXTERNAL_REFERENCE" and compared.external_references==(REFERENCE,)
    assert compared.sources==() and not compared.selected and not compared.independently_verified_effectiveness
    assert call(dsn,list_goals,actor(user),instance)[0].selected_strategy_id is None
    selection=select_command(dsn,user,instance,conv,goal,proposal.strategy_id,1)
    with pytest.raises(PermissionDenied):
        call(dsn,select_goal_strategy,actor(user),selection.model_copy(update={"approval_turn_id":None}))
    call(dsn,select_goal_strategy,actor(user),selection)
    assert call(dsn,list_goals,actor(user),instance)[0].selected_strategy_id==proposal.strategy_id
    assert read(dsn,user,instance,cmd.research_id).references==(REFERENCE,)
    invalidate(dsn,user,instance,link_memory(dsn,user,instance,conv,cmd.evidence_turn_id),"EXPIRE")
    assert read(dsn,user,instance,cmd.research_id).status=="SOURCE_UNAVAILABLE"
    after=call(dsn,compare_goal_strategies,actor(user),instance,goal).strategies[0]
    assert after.selected and after.source_status=="SOURCE_UNAVAILABLE" and after.external_references==()
    assert call(dsn,list_goal_strategies,actor(user),instance,goal)[0].approach==""
    assert call(dsn,list_goals,actor(user),instance)[0].selected_strategy_id==proposal.strategy_id
    with postgres.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT count(*) FROM goal_tasks WHERE goal_id=%s",(goal,)).fetchone()==(0,)
        assert conn.execute("SELECT count(*) FROM external_strategy_research_results WHERE research_id=%s",
                            (cmd.research_id,)).fetchone()==(1,)
        assert not conn.execute("SELECT strategy_research_usable(%s,%s,%s)",
                                (user,instance,proposal.strategy_id)).fetchone()[0]


@pytest.mark.parametrize("change",["pause","withdraw"])
def test_stale_queued_research_never_dispatches(dsn,postgres,change):
    from test_phase3_goals import call,actor
    from persona_agent.external_research import request_external_research,run_one_external_research
    from workflow_evidence_helpers import link_memory,invalidate
    user,instance,conv,goal=setup(dsn)
    cmd=request(dsn,user,instance,conv,goal)
    call(dsn,request_external_research,actor(user),cmd)
    if change=="pause":
        pause(dsn,user,instance,conv,goal)
    else:
        invalidate(dsn,user,instance,link_memory(dsn,user,instance,conv,cmd.approval_turn_id),"EXPIRE")
    try:
        assert call(dsn,run_one_external_research,worker_id="research",
                    provider=lambda _:pytest.fail("revoked query must not be sent")) is None
        with postgres.connect(dsn,autocommit=True) as conn:
            assert conn.execute("SELECT attempt_count FROM operations WHERE operation_id=%s",
                                (cmd.research_id,)).fetchone()==(0,)
    finally:
        cancel(dsn,user,cmd.research_id)


@pytest.mark.parametrize("change",["pause","withdraw","cancel"])
def test_authority_lost_during_lookup_never_commits_result(dsn,postgres,change):
    from test_phase3_goals import call,actor
    from persona_agent.external_research import request_external_research,run_one_external_research
    from workflow_evidence_helpers import link_memory,invalidate
    user,instance,conv,goal=setup(dsn)
    cmd=request(dsn,user,instance,conv,goal)
    call(dsn,request_external_research,actor(user),cmd)
    def provider(query):
        assert query==QUERY
        if change=="pause":
            pause(dsn,user,instance,conv,goal)
        elif change=="withdraw":
            invalidate(dsn,user,instance,link_memory(dsn,user,instance,conv,cmd.evidence_turn_id),"EXPIRE")
        else:
            assert cancel(dsn,user,cmd.research_id).value=="CANCEL_REQUESTED"
        return (REFERENCE,)
    lease=call(dsn,run_one_external_research,worker_id="research",provider=provider)
    assert lease.operation_id==cmd.research_id
    result=read(dsn,user,instance,cmd.research_id)
    assert result.status==("CANCELLED" if change=="cancel" else "FAILED") and not result.references
    with postgres.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT count(*) FROM external_strategy_research_results WHERE research_id=%s",
                            (cmd.research_id,)).fetchone()==(0,)
        assert conn.execute("SELECT active_units FROM execution_resource_pools WHERE resource_key=%s",
                            (RESEARCH_RESOURCE,)).fetchone()==(0,)


@pytest.mark.parametrize("mode",["empty","exception","malformed"])
def test_empty_and_failed_provider_results_are_not_strategy_evidence(dsn,postgres,mode):
    from test_phase3_goals import call,actor
    from persona_agent.external_research import request_external_research,run_one_external_research
    from persona_agent.goal_state import list_goal_strategies
    user,instance,conv,goal=setup(dsn)
    cmd=request(dsn,user,instance,conv,goal)
    call(dsn,request_external_research,actor(user),cmd)
    def provider(query):
        if mode=="exception":
            raise RuntimeError("sensitive provider response")
        return () if mode=="empty" else [{"doi":"invalid"}]
    call(dsn,run_one_external_research,worker_id="research",provider=provider)
    view=read(dsn,user,instance,cmd.research_id)
    assert view.status==("NO_ELIGIBLE_SOURCE" if mode=="empty" else "FAILED")
    assert not view.references and not view.pins
    assert call(dsn,list_goal_strategies,actor(user),instance,goal)==()
    with postgres.connect(dsn,autocommit=True) as conn:
        error=conn.execute("SELECT last_error FROM operations WHERE operation_id=%s",(cmd.research_id,)).fetchone()[0]
        if error:
            assert "sensitive provider response" not in error


def test_p0_completion_requires_actual_exact_attempt_and_scope(dsn,postgres):
    from test_phase3_goals import call,actor,seed
    from persona_agent.external_research import request_external_research
    from persona_agent.operation_scheduler import claim_operation
    from persona_agent.operation_control import complete_operation,acknowledge_cancel
    from persona_agent.runtime import PermissionDenied,VersionConflict
    user,instance,conv,goal=setup(dsn)
    cmd=request(dsn,user,instance,conv,goal)
    call(dsn,request_external_research,actor(user),cmd)
    lease=call(dsn,claim_operation,worker_id="research",capabilities=(RESEARCH_OPERATION,),
               operation_types=(RESEARCH_OPERATION,),lease_seconds=60)
    assert lease.operation_id==cmd.research_id
    try:
        with pytest.raises(VersionConflict,match="exact attempt"):
            call(dsn,complete_operation,lease,result_ref="forged")
        with pytest.raises(VersionConflict,match="missing or corrupt"):
            call(dsn,complete_operation,lease,result_ref=result_ref(cmd.research_id,lease.claim_generation))
        foreign,other,_=seed(dsn)
        with pytest.raises(PermissionDenied):
            read(dsn,foreign,other,cmd.research_id)
        assert read(dsn,user,instance,cmd.research_id).status=="RUNNING"
    finally:
        cancel(dsn,user,cmd.research_id)
        call(dsn,acknowledge_cancel,lease)


def test_late_withdrawal_after_attempt_persistence_denies_completion_and_adoption(dsn,postgres,monkeypatch):
    from test_phase3_goals import call,actor
    from persona_agent.goal_state import propose_goal_strategy
    from persona_agent.goal_contracts import ExternalResearchPin
    from persona_agent.runtime import VersionConflict
    from workflow_evidence_helpers import link_memory,invalidate
    import persona_agent.external_research as owner
    user,instance,conv,goal=setup(dsn)
    cmd=request(dsn,user,instance,conv,goal)
    call(dsn,owner.request_external_research,actor(user),cmd)
    saved=link_memory(dsn,user,instance,conv,cmd.evidence_turn_id)
    original=owner.complete_operation
    def withdraw_before_complete(connection,lease,*,result_ref):
        invalidate(dsn,user,instance,saved,"EXPIRE")
        return original(connection,lease,result_ref=result_ref)
    monkeypatch.setattr(owner,"complete_operation",withdraw_before_complete)
    lease=call(dsn,owner.run_one_external_research,worker_id="research",provider=lambda _: (REFERENCE,))
    assert read(dsn,user,instance,cmd.research_id).status=="FAILED"
    with postgres.connect(dsn,autocommit=True) as conn:
        digest=conn.execute(
            "SELECT content_sha256 FROM external_strategy_research_results WHERE research_id=%s",
            (cmd.research_id,)).fetchone()[0]
        assert not conn.execute("SELECT external_research_result_current(%s,%s,%s,%s)",
            (user,instance,cmd.research_id,lease.claim_generation)).fetchone()[0]
        assert conn.execute("SELECT active_units FROM execution_resource_pools WHERE resource_key=%s",
                            (RESEARCH_RESOURCE,)).fetchone()==(0,)
    pin=ExternalResearchPin(research_id=cmd.research_id,claim_generation=lease.claim_generation,
                            ordinal=1,content_sha256=digest)
    with pytest.raises(VersionConflict,match="reference unavailable"):
        call(dsn,propose_goal_strategy,actor(user),candidate(dsn,user,instance,conv,cmd,[pin]))


def test_withdrawn_reference_cannot_authorize_first_selection(dsn,postgres):
    from test_phase3_goals import call,actor
    from test_mvp06d_strategy_research import select_command
    from persona_agent.external_research import request_external_research,run_one_external_research
    from persona_agent.goal_state import propose_goal_strategy,select_goal_strategy,list_goals
    from persona_agent.runtime import VersionConflict
    from workflow_evidence_helpers import link_memory,invalidate
    user,instance,conv,goal=setup(dsn)
    cmd=request(dsn,user,instance,conv,goal)
    call(dsn,request_external_research,actor(user),cmd)
    call(dsn,run_one_external_research,worker_id="research",provider=lambda _: (REFERENCE,))
    proposal=candidate(dsn,user,instance,conv,cmd,read(dsn,user,instance,cmd.research_id).pins)
    call(dsn,propose_goal_strategy,actor(user),proposal)
    selection=select_command(dsn,user,instance,conv,goal,proposal.strategy_id,1)
    invalidate(dsn,user,instance,link_memory(dsn,user,instance,conv,cmd.approval_turn_id),"EXPIRE")
    with pytest.raises(VersionConflict,match="external research source unavailable"):
        call(dsn,select_goal_strategy,actor(user),selection)
    goal_view=call(dsn,list_goals,actor(user),instance)[0]
    assert goal_view.version==1 and goal_view.selected_strategy_id is None


def test_expired_attempt_cannot_complete_even_with_matching_digest(dsn,postgres):
    from test_phase3_goals import call,actor
    from persona_agent.external_research import request_external_research
    from persona_agent.external_research_contracts import digest
    from persona_agent.operation_scheduler import claim_operation
    from persona_agent.operation_control import complete_operation,acknowledge_cancel
    from persona_agent.runtime import VersionConflict
    user,instance,conv,goal=setup(dsn)
    cmd=request(dsn,user,instance,conv,goal)
    call(dsn,request_external_research,actor(user),cmd)
    lease=call(dsn,claim_operation,worker_id="research",capabilities=(RESEARCH_OPERATION,),
               operation_types=(RESEARCH_OPERATION,),lease_seconds=60)
    try:
        payload=encode_references((REFERENCE,))
        with postgres.connect(dsn,autocommit=True) as conn:
            conn.execute(
                """INSERT INTO external_strategy_research_results(
                      research_id,claim_generation,user_id,instance_id,payload,content_sha256,
                      retrieved_at,expires_at)
                   VALUES(%s,%s,%s,%s,%s,%s,clock_timestamp()-interval '8 days',
                          clock_timestamp()-interval '2 days')""",
                (cmd.research_id,lease.claim_generation,user,instance,payload,digest(payload)))
        with pytest.raises(VersionConflict,match="missing or corrupt"):
            call(dsn,complete_operation,lease,result_ref=result_ref(cmd.research_id,lease.claim_generation))
        assert not read(dsn,user,instance,cmd.research_id).references
    finally:
        cancel(dsn,user,cmd.research_id)
        call(dsn,acknowledge_cancel,lease)
