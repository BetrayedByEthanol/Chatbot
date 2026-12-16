"""ADM-6A: real collection, exact cursor/filter, export audit and failure inspection."""
from uuid import uuid4

import pytest
psycopg=pytest.importorskip("psycopg")

from persona_agent.diagnostics import (
    DiagnosticBuffer,DiagnosticCode,DiagnosticDomain,DiagnosticOutcome,DiagnosticReason,
    RetrievalSource,Severity,
)
from persona_agent.inspection import revoke_inspection_session
from persona_agent.operation_contracts import EffectClass
from persona_agent.operation_control import fail_operation,mark_external_dispatched
from test_p35_f1b_collection import event,collect
from test_p35_f2a_developer_cli import credential
from test_p35_f1_inspection import operator,snapshot
from test_admin_turns import client_for
from test_admin_http import login
from test_mvp07a_application import provision
from test_phase0_operations import isolate_operation_queue,seed,pool,cmd,enqueue,claim,invoke,resources

PATH="/api/v1/admin/diagnostics"


def read(client,path,body):
    response=client.post(PATH+path,json=body)
    assert response.status_code==200,response.text
    return response.json()


def test_filtered_tail_preserves_gaps_and_export_is_a_fresh_audited_read(dsn,monkeypatch):
    from persona_agent import diagnostic_collection
    monkeypatch.setattr(diagnostic_collection,"SCOPE_CAPACITY",65)
    uid,iid,sibling=seed(dsn,two=True)
    foreign,other=seed(dsn)
    token=credential(dsn,uid,iid)
    foreign_token=credential(dsn,foreign,other)
    app_token=provision(dsn,uid,iid)
    buffer=DiagnosticBuffer(minimum_level=Severity.TRACE)
    trace,turn,operation,source=uuid4(),uuid4(),uuid4(),uuid4()
    for _ in range(64):
        assert buffer.emit(event(uid,iid))
    assert buffer.emit(event(uid,iid,trace_id=trace,turn_id=turn,operation_id=operation,
        severity=Severity.WARNING,domain=DiagnosticDomain.MEMORY,
        source_type=RetrievalSource.USER_MEMORY,source_id=source))
    assert buffer.emit(event(uid,iid,trace_id=trace,turn_id=turn,operation_id=uuid4(),
        severity=Severity.ERROR,domain=DiagnosticDomain.MEMORY))
    assert buffer.emit(event(uid,sibling,trace_id=trace,turn_id=turn,operation_id=operation))
    assert buffer.emit(event(foreign,other,trace_id=trace,turn_id=turn,operation_id=operation))
    result=collect(dsn,uid,iid,buffer,limit=100)
    assert result.inserted==66 and result.capacity_removed==1
    collect(dsn,uid,sibling,buffer)
    collect(dsn,foreign,other,buffer)
    before=snapshot(dsn,uid)
    query={"after":"0","minimum_level":"WARNING","domain":"MEMORY","trace_id":str(trace),
        "turn_id":str(turn),"operation_id":str(operation)}
    with client_for(dsn,iid) as client:
        assert client.post(PATH+"/page",json=query).status_code==401
        assert login(client,"inspection",foreign_token.token).status_code==403
        assert login(client,"application",app_token.token).status_code==200
        assert client.post(PATH+"/page",json=query).status_code==403
        assert client.post(PATH+"/export",json={"query":query,"confirmed":True}).status_code==403
        assert login(client,"inspection",token.token).status_code==200
        first=read(client,"/page",query)
        assert first["next_after"]=="65" and first["high_watermark"]=="66"
        assert first["has_more"] and first["unavailable_collected"]=="1" and first["filtered"]==63
        row,=first["records"]
        assert row["collection_sequence"]=="65" and row["trace_id"]==str(trace)
        assert row["turn_id"]==str(turn) and row["operation_id"]==str(operation)
        assert str(source) not in repr(first) and str(sibling) not in repr(first) and str(other) not in repr(first)
        assert set(row)=={"collection_sequence","record_id","trace_id","recorded_at","severity","domain",
            "code","outcome","reason","turn_id","operation_id","duration_ms"}
        second=read(client,"/page",{**query,"after":first["next_after"]})
        assert not second["records"] and second["filtered"]==1 and not second["has_more"]
        assert second["next_after"]=="66" and second["unavailable_collected"]=="0"
        assert client.post(PATH+"/page",json={**query,"after":"67"}).status_code==422
        assert client.post(PATH+"/page",json={**query,"after":"9223372036854775808"}).status_code==422
        assert client.post(PATH+"/page",json={**query,"instance_id":str(other)}).status_code==422
        assert client.post(PATH+"/export",json={"query":query,"confirmed":False}).status_code==403
        assert client.post(PATH+"/export",json={"query":query,"confirmed":True,"private_content":True}).status_code==422
        assert client.post(PATH+"/export",json={"query":query,"confirmed":True},
                           headers={"Origin":"http://evil.test"}).status_code==403
        with psycopg.connect(dsn,autocommit=True) as conn:
            def audits():
                return conn.execute("""SELECT count(*) FROM inspection_audit WHERE session_id=%s
                    AND action='READ_METADATA' AND outcome='ALLOWED'""",(token.session_id,)).fetchone()[0]
            count=audits()
            response=client.post(PATH+"/export",json={"query":query,"confirmed":True})
            assert response.status_code==200,response.text
            exported=response.json()
            assert audits()==count+1
        assert exported["metadata_only"] and not exported["private_content_included"]
        assert exported["format"]=="persona-diagnostic-metadata.v1"
        assert exported["access_audit"]=="READ_METADATA" and exported["page"]==first
        assert response.headers["cache-control"]=="no-store" and token.token not in response.text
        assert snapshot(dsn,uid)==before
        invoke(dsn,revoke_inspection_session,operator(uid),token.session_id)
        assert client.post(PATH+"/page",json=query).status_code==403
        assert client.post(PATH+"/export",json={"query":query,"confirmed":True}).status_code==403


def test_failure_overview_distinguishes_terminal_failure_unknown_and_admission_denial(dsn,monkeypatch):
    from persona_agent.conversation_contracts import ModelUnavailable
    from test_p35_f3b_runtime_routing import install_models
    from test_p35_f4c_budget_enforcement import configure,rule,turn,respond
    uid,iid=seed(dsn)
    foreign,other=seed(dsn)
    key=pool(dsn)
    failed=cmd(iid,key,max_attempts=1)
    enqueue(dsn,uid,failed)
    lease=claim(dsn,"private-worker")
    assert lease.operation_id==failed.operation_id
    assert invoke(dsn,fail_operation,lease,reason="secret exception payload").value=="FAILED"
    unknown=cmd(iid,key,effect=EffectClass.EXTERNAL)
    enqueue(dsn,uid,unknown)
    lease=claim(dsn,"external-worker")
    assert lease.operation_id==unknown.operation_id
    invoke(dsn,mark_external_dispatched,lease)
    assert invoke(dsn,fail_operation,lease,reason="private provider payload").value=="OUTCOME_UNKNOWN"
    other_failed=cmd(other,key,max_attempts=1)
    enqueue(dsn,foreign,other_failed)
    lease=claim(dsn,"foreign-worker")
    assert lease.operation_id==other_failed.operation_id
    invoke(dsn,fail_operation,lease,reason="foreign failure")
    buffer=DiagnosticBuffer()
    trace=uuid4()
    assert buffer.emit(event(uid,iid,trace_id=trace,operation_id=failed.operation_id,
        code=DiagnosticCode.OPERATION_ATTEMPT_FAILED,outcome=DiagnosticOutcome.FAILED,
        reason=DiagnosticReason.INTERNAL_ERROR,severity=Severity.ERROR,domain=DiagnosticDomain.EXECUTION))
    collect(dsn,uid,iid,buffer)
    install_models(dsn,uid,iid,{"CONVERSATION":("local-chat",)})
    configure(dsn,uid,iid,rule(metric="REQUESTS",hard_limit=0))
    def no_transport(*args,**kwargs):
        pytest.fail("budget denial must not reach transport")
    monkeypatch.setattr("persona_agent.registered_model_gateway.restricted_open",no_transport)
    denied_turn=turn(dsn,uid,iid)
    with pytest.raises(ModelUnavailable,match="budget"):
        respond(dsn,uid,denied_turn)
    token=credential(dsn,uid,iid)
    before=snapshot(dsn,uid)
    with client_for(dsn,iid) as client:
        assert login(client,"inspection",token.token).status_code==200
        page=read(client,"/failures",{})
        by={r["operation_id"]:r for r in page["operations"]}
        assert set(by)=={str(failed.operation_id),str(unknown.operation_id)}
        actual=by[str(failed.operation_id)]
        assert actual["status"]=="FAILED" and actual["error_reference_present"]
        assert actual["last_failure_observation"]["reason"]=="INTERNAL_ERROR"
        assert actual["last_failure_observation"]["trace_id"]==str(trace)
        quarantined=by[str(unknown.operation_id)]
        assert quarantined["status"]=="OUTCOME_UNKNOWN" and quarantined["effect_status"]=="UNKNOWN"
        assert quarantined["last_failure_observation"] is None
        dispatch,=page["model_dispatches"]
        assert dispatch["status"]=="REJECTED" and dispatch["reason"]=="BUDGET"
        assert dispatch["source_id"]==str(denied_turn.turn_id)
        for marker in ("secret exception payload","private provider payload","private-worker","external-worker",
            str(other_failed.operation_id),"foreign failure","Explain oak trees."):
            assert marker not in repr(page)
        assert resources(dsn,key)==1 and snapshot(dsn,uid)==before
        newest=page["operations"][0]
        older=read(client,"/failures",{"operation_before":{"at":newest["updated_at"],"id":newest["operation_id"]}})
        assert len(older["operations"])==1 and older["operations"][0]["operation_id"]!=newest["operation_id"]
        assert client.post(PATH+"/failures",json={"operation_before":{"at":"2026-01-01T00:00:00","id":str(uuid4())}}).status_code==422
