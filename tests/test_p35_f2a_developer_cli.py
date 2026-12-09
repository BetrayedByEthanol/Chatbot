"""PostgreSQL: real guarded metadata, durable traces and scoped terminal tail."""
import io
import json
from time import monotonic,sleep
from uuid import UUID,uuid4

import pytest
psycopg=pytest.importorskip("psycopg")

from persona_agent.application_auth import issue_application_session
from persona_agent.application_host import AuthenticatedTextApplication
from persona_agent.developer_cli import STATE_VIEWS,main
from persona_agent.diagnostic_collection import collect_diagnostics,tail_collected_diagnostics
from persona_agent.diagnostic_maintenance import DiagnosticMaintenance
from persona_agent.diagnostics import (
    DiagnosticBuffer,DiagnosticCode,DiagnosticDomain,DiagnosticEvent,
    DiagnosticOutcome,DiagnosticReason,Severity,
)
from persona_agent.inspection import InspectionRole,issue_inspection_session
from persona_agent import inspection_views as views
from persona_agent.lifecycle import SwitchPersonaCommand,switch_persona
from persona_agent.operation_control import CancelOperationCommand,cancel_operation
from persona_agent.runtime import PermissionDenied
from test_p35_f1_inspection import operator,snapshot
from test_phase1_conversation import FakeGateway,actor,call,seed


def credential(dsn,user,instance):
    return call(dsn,issue_inspection_session,operator(user),instance,
                principal_id=uuid4(),role=InspectionRole.DEVELOPER)


def cli(dsn,instance,token,*args):
    out,err=io.StringIO(),io.StringIO()
    code=main(list(args),env={"PERSONA_INSPECTION_DSN":dsn,
        "PERSONA_INSPECTION_TOKEN":token.token,"PERSONA_INSPECTION_INSTANCE_ID":str(instance)},
        stdout=out,stderr=err)
    return code,out.getvalue(),err.getvalue()


def submit(app,token,text,key):
    return app.handle(json.dumps({"token":token.token,"request":{
        "action":"message","text":text,"idempotency_key":key}}).encode())


def ack(app,token,response):
    return app.handle(json.dumps({"token":token.token,"request":{
        "action":"ack","response_id":response["response_id"]}}).encode())


def test_all_fixed_views_and_unavailable_registry_are_guarded(dsn):
    user,active,inactive=seed(dsn,two=True)
    foreign,other=seed(dsn)
    token=credential(dsn,user,inactive)
    before=snapshot(dsn,user)
    assert STATE_VIEWS==views.VIEW_NAMES
    for name in STATE_VIEWS:
        page=call(dsn,views.inspect_state,token.token,inactive,name,limit=1)
        assert len(page["records"])<=1
    for name in ("emotions","relationship"):
        assert call(dsn,views.inspect_state_heads,token.token,inactive,name)["private_values"] is None
    assert call(dsn,views.inspect_background,token.token,inactive)["records"]==[]
    doctor=call(dsn,views.inspect_doctor,token.token,inactive)
    assert doctor["instance"]["mode"]=="INACTIVE" and all(doctor["schema"].values())
    assert doctor["provider"]=="NOT_CHECKED"
    for name in ("models","budgets"):
        code,out,err=cli(dsn,inactive,token,"inspect",name,"--format","json")
        assert code==5 and not json.loads(out)["available"] and not err
    for wrong in (active,other):
        with pytest.raises(PermissionDenied):
            call(dsn,views.inspect_state,token.token,wrong,"memory")
    with pytest.raises(ValueError):
        call(dsn,views.inspect_state,token.token,inactive,"arbitrary SQL")
    assert snapshot(dsn,user)==before


def test_turn_trace_actual_model_context_and_replay_no_private_payload(dsn):
    user,instance,other=seed(dsn,two=True)
    token=credential(dsn,user,instance)
    app_token=call(dsn,issue_application_session,operator(user),instance,1)
    buffer=DiagnosticBuffer(minimum_level=Severity.DEBUG)
    marker="Private marker for developer trace"
    gateway=FakeGateway("Sensitive reply marker")
    app=AuthenticatedTextApplication(dsn,gateway,diagnostics=buffer)
    reply=submit(app,app_token,marker,"one")
    assert reply["type"]=="reply"
    assert ack(app,app_token,reply)["type"]=="ack"
    replay=submit(app,app_token,marker,"one")
    assert replay["type"]=="reply" and replay["replayed"]
    assert len(gateway.calls)==1
    turn=UUID(reply["turn_id"])
    call(dsn,collect_diagnostics,operator(user),instance,buffer,limit=200)
    before=snapshot(dsn,user)
    trace=call(dsn,views.trace_turn,token.token,instance,turn)
    assert trace["turn"]["response_id"]==UUID(reply["response_id"])
    assert trace["turn"]["response_status"]=="DELIVERED"
    assert trace["turn"]["output_ready_ms"]>=0 and trace["turn"]["delivered_ms"]>=0
    assert trace["first_token_ms"] is None and trace["token_usage"] is None
    assert trace["context"]["recorded"]["context_revision"]>=1
    assert trace["context"]["assembled_prompt"] is None
    events=trace["diagnostics"]["records"]
    model=[r for r in events if r["code"]=="INFERENCE_FINISHED"]
    assert len(model)==1 and model[0]["outcome"]=="SUCCESS"
    assert model[0]["duration_ms"]>=0
    assert model[0]["message_count"]==len(gateway.calls[0])
    assert model[0]["context_chars"]==sum(len(m.content) for m in gateway.calls[0])
    stage=next(r for r in events if r["code"]=="CONTEXT_PREPARED")
    allocation=trace["context"]["processing"]["records"]
    parts=[r for r in allocation if r["code"]=="CONTEXT_COMPONENT"
           and r["processing_decision"] in ("INCLUDED","TRUNCATED")
           and r["context_category"]!="PROACTIVE"]
    assert parts and sum(r["context_chars"] for r in parts)==stage["context_chars"]
    assert all(r["attempt"]==1 for r in parts)
    assert stage["budget_chars"]==12000
    assert any(r["context_category"]=="CURRENT_INPUT" for r in parts)
    assert any(r["code"]=="DECISION" and r["route"]=="MODEL" for r in events)
    assert any(r["code"]=="RESPONSE_COMMITTED" and r["trace_id"]==model[0]["trace_id"] for r in events)
    assert trace["events"]["records"]
    for fmt in ("json","text"):
        code,out,err=cli(dsn,instance,token,"trace","--turn",str(turn),"--format",fmt)
        assert code==0 and not err and reply["response_id"] in out
        for secret in (marker,"Sensitive reply marker",app_token.token,token.token,"fake-model"):
            assert secret not in out
    other_token=credential(dsn,user,other)
    with pytest.raises(PermissionDenied):
        call(dsn,views.trace_turn,other_token.token,other,turn)
    code,out,err=cli(dsn,other,token,"trace","--turn",str(turn))
    assert code==3 and not out and "denied" in err
    assert snapshot(dsn,user)==before
    # Inactive inspection remains possible without changing presence.
    call(dsn,switch_persona,actor(user),SwitchPersonaCommand(
        expected_instance_id=instance,target_instance_id=other,expected_generation=1,idempotency_key=str(uuid4())))
    inactive_before=snapshot(dsn,user)
    assert call(dsn,views.trace_turn,token.token,instance,turn)["turn"]["turn_id"]==turn
    assert snapshot(dsn,user)==inactive_before


def test_fixed_state_keyset_pagination(dsn):
    from persona_agent.conversation import ingest_text
    from test_phase1_conversation import command
    user,instance=seed(dsn)
    token=credential(dsn,user,instance)
    conversation=uuid4()
    ids=[call(dsn,ingest_text,actor(user),command(instance,conversation,text=f"Message {n}")).turn_id
         for n in range(3)]
    first=call(dsn,views.inspect_state,token.token,instance,"turns",limit=1)
    second=call(dsn,views.inspect_state,token.token,instance,"turns",limit=1,before=first["next_before"])
    third=call(dsn,views.inspect_state,token.token,instance,"turns",limit=1,before=second["next_before"])
    assert first["truncated"] and second["truncated"] and not third["truncated"]
    assert {p["records"][0]["turn_id"] for p in (first,second,third)}==set(ids)
    code,out,err=cli(dsn,instance,token,"inspect","turns","--limit","1","--format","json")
    assert code==0 and not err
    page=json.loads(out)
    code,out,err=cli(dsn,instance,token,"inspect","turns","--limit","1","--before",page["next_before"],"--format","json")
    assert code==0 and not err and json.loads(out)["records"][0]["turn_id"]!=page["records"][0]["turn_id"]


def test_tail_scope_order_resume_filter_and_known_loss(dsn,monkeypatch):
    user,instance=seed(dsn)
    foreign,other=seed(dsn)
    token=credential(dsn,user,instance)
    def event(u,i,domain):
        return DiagnosticEvent(u,i,uuid4(),Severity.INFO,domain,DiagnosticCode.DECISION,
                               DiagnosticOutcome.SUCCESS,DiagnosticReason.COMPLETED)
    first,second,foreign_buffer=DiagnosticBuffer(),DiagnosticBuffer(),DiagnosticBuffer()
    assert first.emit(event(user,instance,DiagnosticDomain.CONVERSATION))
    assert second.emit(event(user,instance,DiagnosticDomain.MODEL))
    assert foreign_buffer.emit(event(foreign,other,DiagnosticDomain.APPLICATION))
    call(dsn,collect_diagnostics,operator(user),instance,first)
    call(dsn,collect_diagnostics,operator(foreign),other,foreign_buffer)
    call(dsn,collect_diagnostics,operator(user),instance,second)
    page=call(dsn,tail_collected_diagnostics,token.token,instance,limit=1,domain=DiagnosticDomain.MODEL)
    assert page.records==() and page.filtered==1 and page.next_after==1 and page.has_more
    next_page=call(dsn,tail_collected_diagnostics,token.token,instance,after=1,limit=1)
    assert next_page.high_watermark==2 and next_page.next_after==2
    assert next_page.records[0]["domain"]=="MODEL" and not next_page.has_more
    with psycopg.connect(dsn,autocommit=True) as conn:
        conn.execute("""UPDATE collected_diagnostics SET recorded_at=clock_timestamp()-interval '20 minutes',
            expires_at=clock_timestamp()-interval '10 minutes'
            WHERE user_id=%s AND instance_id=%s AND collection_sequence=1""",(user,instance))
    lost=call(dsn,tail_collected_diagnostics,token.token,instance)
    assert lost.unavailable_collected==1 and lost.next_after==2
    code,out,err=cli(dsn,instance,token,"debug","--after","1","--format","json")
    assert code==0 and not err and json.loads(out)["next_after"]==2
    code,out,err=cli(dsn,instance,token,"debug","--after","3")
    assert code==2 and not out
    # Follow emits an initial page and then handles Ctrl-C, without spinning.
    import persona_agent.developer_cli as module
    def interrupt(_):
        raise KeyboardInterrupt
    monkeypatch.setattr(module.time,"sleep",interrupt)
    code,out,err=cli(dsn,instance,token,"debug","--follow","--after","2","--format","json")
    assert code==130 and json.loads(out)["next_after"]==2


def test_application_off_path_maintenance_and_direct_clock_dispatch(dsn):
    user,instance=seed(dsn)
    token=credential(dsn,user,instance)
    app_token=call(dsn,issue_application_session,operator(user),instance,1)
    buffer=DiagnosticBuffer(minimum_level=Severity.DEBUG)
    gateway=FakeGateway("Model reply")
    app=AuthenticatedTextApplication(dsn,gateway,diagnostics=buffer)
    with DiagnosticMaintenance(dsn,buffer,user,instance,interval=0.25):
        reply=submit(app,app_token,"What time is it?","clock")
        assert reply["type"]=="reply" and not gateway.calls
        turn=UUID(reply["turn_id"])
        before=snapshot(dsn,user)
        deadline=monotonic()+10
        while monotonic()<deadline:
            tail=call(dsn,tail_collected_diagnostics,token.token,instance)
            if any(r["turn_id"]==turn and r["code"]=="RESPONSE_OFFERED" for r in tail.records):
                break
            sleep(0.1)
        else:
            pytest.fail("off-path collection did not publish application metadata")
        assert any(r["turn_id"]==turn and r["code"]=="DECISION" and r["route"]=="CLOCK" for r in tail.records)
        assert not any(r["turn_id"]==turn and r["code"]=="INFERENCE_FINISHED" for r in tail.records)
        assert snapshot(dsn,user)==before


def test_operation_trace_is_read_only_and_correlated(dsn):
    from test_phase0_operations import pool,cmd,enqueue,operation
    user,instance=seed(dsn)
    token=credential(dsn,user,instance)
    resource=pool(dsn)
    command=cmd(instance,resource)
    enqueue(dsn,user,command)
    try:
        state=operation(dsn,command.operation_id)
        before=snapshot(dsn,user)
        trace=call(dsn,views.trace_operation,token.token,instance,command.operation_id)
        assert trace["operation"]["status"]=="QUEUED"
        assert trace["operation"]["operation_id"]==command.operation_id
        assert trace["events"]["records"]
        code,out,err=cli(dsn,instance,token,"trace","--operation",str(command.operation_id),"--format","json")
        assert code==0 and not err and json.loads(out)["operation"]["status"]=="QUEUED"
        assert snapshot(dsn,user)==before and operation(dsn,command.operation_id)==state
    finally:
        call(dsn,cancel_operation,actor(user),CancelOperationCommand(
            operation_id=command.operation_id,expected_version=state[6],idempotency_key=str(uuid4())))
