"""PostgreSQL: owner-qualified private inspection and deeper diagnostics."""
import json
from datetime import timedelta
from uuid import uuid4

import pytest
psycopg=pytest.importorskip("psycopg")

from persona_agent.application_contracts import InspectionContent as C
from persona_agent.inspection import InspectionAction,_authorized_read
from persona_agent.inspection_consent import revoke_inspection_consent
from persona_agent.private_inspection import inspect_private_state,PRIVATE_VIEWS,PRIVATE_PAGED
from persona_agent.subsystem_inspection import inspect_task_status,inspect_goal_status,inspect_retrieval
from persona_agent.developer_cli import PRIVATE_VIEWS as CLI_VIEWS,PRIVATE_PAGED as CLI_PAGED
from persona_agent.runtime import PermissionDenied
from persona_agent import inspection_views as views
from persona_agent.diagnostics import DiagnosticBuffer,DiagnosticDomain,Severity
from persona_agent.diagnostic_collection import collect_diagnostics,tail_collected_diagnostics
from persona_agent.worker_diagnostics import observe_attempt
from persona_agent.conversation import respond_to_text,acknowledge_text_delivery
from persona_agent.memory import admit_memory,amend_memory
from test_p35_f1_inspection import operator,snapshot
from test_p35_f1b_consent import approval,provision
from test_p35_f2a_developer_cli import credential,cli
from test_phase1_conversation import actor,call,seed,FakeGateway
from test_phase2_memory import turn,candidate,correction
from workflow_evidence_helpers import link_memory,invalidate


def private_token(dsn,user,instance,scope,*,app=None,export=False):
    return provision(dsn,user,instance,app=app,request=approval(
        content_scope=scope,private_capture=False,private_export=export))


def read(dsn,token,instance,name,**kwargs):
    return call(dsn,inspect_private_state,token.token,instance,name,**kwargs)


def test_all_private_queries_on_empty_scope(dsn):
    user,instance=seed(dsn)
    assert PRIVATE_VIEWS==CLI_VIEWS and PRIVATE_PAGED==CLI_PAGED
    groups={
        C.MEMORY:("memory","episodes"),
        C.CONVERSATION:("turns","summaries","dialogue","dialogue-acts"),
        C.COGNITION:("thoughts","intentions","prediction"),
        C.AFFECT:("emotions",),C.RELATIONSHIP:("relationship",),
        C.WORKFLOW:("goals","tasks","strategies","run-steps"),
    }
    app=None
    before=snapshot(dsn,user)
    for scope,names in groups.items():
        app,_,_,token=private_token(dsn,user,instance,scope,app=app)
        for name in names:
            if name=="run-steps":
                with pytest.raises(PermissionDenied):
                    read(dsn,token,instance,name,target_id=uuid4())
                continue
            result=read(dsn,token,instance,name,**(
                {"target_id":uuid4()} if name=="prediction" else {}))
            assert result["content_scope"]==scope.value
            if name in PRIVATE_PAGED:
                assert result["records"]==[] and not result["truncated"]
    assert snapshot(dsn,user)==before


def test_private_memory_consent_export_correction_and_withdrawal(dsn):
    user,instance,other=seed(dsn,two=True)
    conv=uuid4()
    source=turn(dsn,user,instance,conv,"My favorite drink is tea.")
    saved=call(dsn,admit_memory,actor(user),candidate(instance,conv,source))
    app,_,grant,token=private_token(dsn,user,instance,C.MEMORY)
    _,_,_,export_token=private_token(dsn,user,instance,C.MEMORY,app=app,export=True)
    _,_,_,conversation=private_token(dsn,user,instance,C.CONVERSATION,app=app)
    metadata=credential(dsn,user,instance)
    before=snapshot(dsn,user)
    page=read(dsn,token,instance,"memory")
    assert page["records"][0]["content"]["value_text"]=="tea"
    assert "content" not in call(dsn,views.inspect_state,metadata.token,instance,"memory")["records"][0]
    for wrong,target,view in ((metadata,instance,"memory"),(token,other,"memory"),
                              (token,instance,"turns"),(conversation,instance,"memory")):
        with pytest.raises(PermissionDenied):
            read(dsn,wrong,target,view)
    with pytest.raises(PermissionDenied):
        read(dsn,token,instance,"memory",export=True)
    assert cli(dsn,instance,token,"inspect","memory","--private","--format","json")[0]==2
    assert cli(dsn,instance,token,"inspect","memory","--private","--export","--format","json")[0]==3
    code,out,err=cli(dsn,instance,export_token,"inspect","memory","--private","--export","--format","json")
    assert code==0 and not err
    assert json.loads(out)["records"][0]["content"]["value_text"]=="tea"
    assert snapshot(dsn,user)==before
    newer=turn(dsn,user,instance,conv,"Actually my favorite drink is coffee.")
    call(dsn,amend_memory,actor(user),correction(instance,conv,newer,saved.memory_id))
    assert read(dsn,token,instance,"memory")["records"][0]["content"]["value_text"]=="coffee"
    earlier=next(r for r in read(dsn,conversation,instance,"turns")["records"] if r["turn_id"]==source.turn_id)
    assert earlier["content"] is None
    call(dsn,revoke_inspection_consent,operator(user),grant.grant_id)
    with pytest.raises(PermissionDenied):
        read(dsn,token,instance,"memory")
    assert call(dsn,views.inspect_state,metadata.token,instance,"memory")["records"]


def test_private_read_rechecks_evidence_and_expiration(dsn,monkeypatch):
    from persona_agent import private_inspection as private,inspection
    user,instance=seed(dsn)
    conv=uuid4()
    source=turn(dsn,user,instance,conv,"My favorite drink is tea.")
    saved=call(dsn,admit_memory,actor(user),candidate(instance,conv,source))
    _,_,_,token=private_token(dsn,user,instance,C.MEMORY)
    original=private._fixed_page
    def race(*args):
        page=original(*args)
        invalidate(dsn,user,instance,saved,"RETRACT")
        return page
    with monkeypatch.context() as patch:
        patch.setattr(private,"_fixed_page",race)
        with pytest.raises(PermissionDenied):
            read(dsn,token,instance,"memory")
    assert read(dsn,token,instance,"memory")["records"][0]["content"] is None
    original_lock=inspection.lock_live_consent
    def short_grant(cur,*args,**kwargs):
        assert original_lock(cur,*args,**kwargs) is not None
        cur.execute("SELECT clock_timestamp() AS now")
        return cur.fetchone()["now"]-timedelta(seconds=1)
    monkeypatch.setattr(inspection,"lock_live_consent",short_grant)
    invoked=[]
    def query(cur,identity):
        invoked.append(True)
        return {"private":"not released"}
    with pytest.raises(PermissionDenied):
        call(dsn,_authorized_read,token.token,instance,InspectionAction.READ_PRIVATE,
             query,content_scope=C.MEMORY)
    assert invoked==[True]


def test_reflection_lineage_and_actual_worker_attempt(dsn):
    import test_phase2_cognition as owner
    from persona_agent.cognitive_engine import schedule_cognition,run_cognition
    user,instance,_=owner.seed(dsn)
    conv=uuid4()
    history=owner.turns(dsn,user,instance,conv,4)
    scheduled=call(dsn,schedule_cognition,owner.platform(user),conv,instance,1)
    lease=owner.claim(dsn)
    assert lease.operation_id==scheduled.operation_id
    gateway=owner.FixedCognition()
    buffer=DiagnosticBuffer(minimum_level=Severity.DEBUG)
    with observe_attempt(buffer,lease,DiagnosticDomain.COGNITION) as observation:
        result=call(dsn,run_cognition,lease,gateway,observation=observation)
    assert result.reflection_count==2 and gateway.calls==1
    _,_,_,token=private_token(dsn,user,instance,C.COGNITION)
    thoughts=read(dsn,token,instance,"thoughts")["records"]
    assert len(thoughts)==2 and all(r["content"] for r in thoughts)
    assert read(dsn,token,instance,"intentions")["records"][0]["content"]
    call(dsn,collect_diagnostics,operator(user),instance,buffer)
    records=call(dsn,tail_collected_diagnostics,token.token,instance).records
    assert [r["code"] for r in records]==[
        "OPERATION_CLAIMED","INFERENCE_FINISHED","OWNER_COMMITTED","OPERATION_FINISHED"]
    assert all(str(r["operation_id"])==str(lease.operation_id) for r in records)
    assert len({str(r["trace_id"]) for r in records})==1
    assert "timing obstacle" not in str(records)
    linked=link_memory(dsn,user,instance,conv,history[0].turn_id)
    invalidate(dsn,user,instance,linked,"RETRACT")
    assert all(r["content"] is None for r in read(dsn,token,instance,"thoughts")["records"])
    assert read(dsn,token,instance,"intentions")["records"][0]["content"] is None


def test_private_affect_is_guidance_not_observed_expression(dsn):
    import test_phase2_affect as owner
    consumers=owner.register(dsn)
    user,instance,_=owner.seed(dsn)
    conv=uuid4()
    source=owner.turn(dsn,user,instance,conv,"I'm happy.")
    reply=call(dsn,respond_to_text,actor(user),source.turn_id,FakeGateway("That is nice."))
    call(dsn,acknowledge_text_delivery,actor(user),reply.response_id)
    owner.tick(dsn,consumers)
    app,_,_,token=private_token(dsn,user,instance,C.AFFECT)
    _,_,_,relationship=private_token(dsn,user,instance,C.RELATIONSHIP,app=app)
    before=snapshot(dsn,user)
    emotion=read(dsn,token,instance,"emotions")
    assert emotion["tentative_user_affect"]["label"]=="HAPPY"
    assert emotion["immediate_reaction"]["reaction_hint"]=="WARMTH"
    assert emotion["last_expressed_affect"] is None
    assert emotion["persistent_mood"] and emotion["baseline"]
    assert read(dsn,relationship,instance,"relationship")["interaction_count"]==1
    assert snapshot(dsn,user)==before


def test_workflow_observed_blockers_and_source_withdrawal(dsn):
    import test_phase3_tasks as owner
    user,instance,_=owner.seed(dsn)
    conv=uuid4()
    goal=owner.make_goal(dsn,user,instance,conv)
    first,_,_=owner.make_task(dsn,user,instance,conv,goal,1)
    second,_,cmd=owner.make_task(dsn,user,instance,conv,goal,2,title="Clean kitchen")
    owner.edge(dsn,user,instance,conv,second,first,3)
    _,_,_,token=private_token(dsn,user,instance,C.WORKFLOW)
    before=snapshot(dsn,user)
    task=call(dsn,inspect_task_status,token.token,instance,second)
    assert first in task["unmet_dependencies"]
    assert "PREREQUISITE_NOT_CONFIRMED" in task["observed_findings"]
    assert not task["execution_authorized"] and not task["effective_completion"]
    report=call(dsn,inspect_goal_status,token.token,instance,goal)
    assert report["direct_origin_current"] and report["effective_achievement"] is False
    assert report["achievement_status"]=="NOT_ACHIEVED" and report["latest_effective_assessment"] is None
    assert read(dsn,token,instance,"goals")["records"][0]["content"]["title"]=="Meals"
    assert snapshot(dsn,user)==before
    linked=link_memory(dsn,user,instance,conv,cmd.evidence_turn_id)
    invalidate(dsn,user,instance,linked,"RETRACT")
    task=call(dsn,inspect_task_status,token.token,instance,second)
    assert not task["task"]["plan_current"]
    row=next(r for r in read(dsn,token,instance,"tasks")["records"] if r["task_id"]==second)
    assert row["content"] is None
    retrieval=call(dsn,inspect_retrieval,token.token,instance,cmd.evidence_turn_id)
    assert retrieval["observation"] is None and retrieval["candidate_ranking"] is None
