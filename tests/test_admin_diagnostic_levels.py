"""ADM-6A: actual threshold/readback, epoch fences, runtime journal and IPC."""
import hashlib
from uuid import uuid4

import pytest
from pydantic import ValidationError

from persona_agent.diagnostics import (
    DiagnosticBuffer,DiagnosticCode,DiagnosticDomain,DiagnosticEvent,
    DiagnosticOutcome,DiagnosticReason,Severity,
)
from persona_agent.diagnostic_level_control import LevelChange,LevelRequest,RuntimeDiagnosticLevels
from persona_agent.local_worker import WORKERS


def event(level):
    return DiagnosticEvent(uuid4(),uuid4(),uuid4(),level,DiagnosticDomain.CONVERSATION,
        DiagnosticCode.DECISION,DiagnosticOutcome.SUCCESS,DiagnosticReason.COMPLETED)


def change(snapshot,level):
    return LevelChange(expected_epoch=snapshot.epoch,expected_revision=snapshot.revision,level=level)


def test_live_buffer_readback_fence_and_bounded_audit():
    buffer=DiagnosticBuffer(minimum_level=Severity.INFO)
    owner=RuntimeDiagnosticLevels(buffer,("text","summary"))
    first=owner.snapshot()
    assert first.effective_level=="INFO" and first.revision=="0" and not first.raw_content_enabled
    assert {w.role for w in first.workers}==set(WORKERS)
    assert {w.role for w in first.workers if w.configured}=={"text","summary"}
    assert all(w.effective_level is None and w.live_adjustment=="UNSUPPORTED" for w in first.workers)
    debug=event(Severity.DEBUG)
    assert not buffer.emit(debug)
    applied=owner.apply(change(first,"DEBUG"))
    assert applied.outcome=="APPLIED" and applied.snapshot.revision=="1"
    assert buffer.minimum_level is Severity.DEBUG and buffer.emit(debug)
    assert owner.apply(change(first,"TRACE")).outcome=="STALE"
    assert owner.apply(change(applied.snapshot,"DEBUG")).outcome=="NO_CHANGE"
    denied=owner.apply(change(applied.snapshot,"ERROR"),draining=True)
    assert denied.outcome=="BLOCKED" and buffer.minimum_level is Severity.DEBUG
    assert [a.outcome for a in denied.snapshot.audit]==["APPLIED","STALE","NO_CHANGE","BLOCKED"]
    assert denied.snapshot.audit[0].previous_level=="INFO"
    assert denied.snapshot.audit[0].effective_level=="DEBUG"
    for _ in range(35):
        assert owner.apply(change(applied.snapshot,"DEBUG")).outcome=="NO_CHANGE"
    final=owner.snapshot()
    assert final.audit_truncated and len(final.audit)==32 and final.revision=="1"
    assert final.audit[-1].sequence=="39"
    restarted=RuntimeDiagnosticLevels(DiagnosticBuffer(),("text",))
    assert restarted.snapshot().epoch!=first.epoch and restarted.snapshot().effective_level=="INFO"
    assert restarted.apply(change(final,"TRACE")).outcome=="STALE"
    assert RuntimeDiagnosticLevels(None,()).snapshot().application_control=="UNSUPPORTED"


@pytest.mark.parametrize("changes",[
    {"confirmed":"true"},{"level":"RAW"},{"expected_revision":"01"},{"expected_revision":1},
    {"private_capture":True},{"role":"text"},
])
def test_strict_level_command(changes):
    body={"expected_epoch":str(uuid4()),"expected_revision":"0","level":"DEBUG","confirmed":True}
    with pytest.raises(ValidationError):
        LevelRequest.model_validate({**body,**changes})


def test_operator_http_real_same_uid_supervisor(tmp_path):
    pytest.importorskip("psycopg")
    import socket
    if not hasattr(socket,"SO_PEERCRED"):
        pytest.skip("Linux local IPC")
    from fastapi.testclient import TestClient
    from persona_agent.admin_http import create_admin_api,PREFIX
    from test_admin_runtime import controller
    from test_admin_http import BASE,login
    from test_p35_f6a_local_runtime import Running,FakeApplication
    facade=controller(tmp_path)
    assert facade.diagnostic_status() is None
    buffer=DiagnosticBuffer()
    running=Running(facade.directory,FakeApplication(),diagnostics=buffer)
    raw_token="o"*43
    app=create_admin_api(dsn="not-a-real-dsn",directory=facade.directory,instance_id=None,
        runtime_controller=facade,operator_digest=hashlib.sha256(raw_token.encode()).digest())
    path=PREFIX+"/runtime/diagnostics"
    try:
        with TestClient(app,base_url=BASE,headers={"Origin":BASE}) as client:
            assert client.get(path).status_code==401
            assert login(client,"operator","x"*43).status_code==403
            assert login(client,"operator",raw_token).status_code==200
            before=client.get(path).json()
            body={"expected_epoch":before["epoch"],"expected_revision":before["revision"],
                  "level":"TRACE","confirmed":True}
            assert client.post(path+"/action",json={**body,"confirmed":False}).status_code==403
            assert client.post(path+"/action",json=body,headers={"Origin":"http://evil.test"}).status_code==403
            assert buffer.minimum_level is Severity.INFO
            assert client.post(PREFIX+"/diagnostics/page",json={}).status_code==403
            response=client.post(path+"/action",json=body)
            assert response.status_code==200,response.text
            result=response.json()
            assert result["outcome"]=="APPLIED" and result["snapshot"]["effective_level"]=="TRACE"
            assert buffer.minimum_level is Severity.TRACE and buffer.emit(event(Severity.TRACE))
            assert client.post(path+"/action",json={**body,"level":"ERROR"}).json()["outcome"]=="STALE"
            after=client.get(path).json()
            assert after["revision"]=="1" and after["audit"][-1]["outcome"]=="STALE"
            assert running.child.terminated==0 and running.child.killed==0
            assert raw_token not in repr(after) and "secret-dsn" not in repr(after)
            assert response.headers["cache-control"]=="no-store"
    finally:
        running.close()
    assert facade.diagnostic_status() is None
