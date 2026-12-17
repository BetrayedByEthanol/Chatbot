"""F6a private transport, owned lifecycle and application delivery boundary."""
import json
import os
from pathlib import Path
import socket
import threading
import time
from uuid import uuid4

import pytest

pytestmark=pytest.mark.skipif(not hasattr(socket,"SO_PEERCRED"),reason="Linux local IPC")

from persona_agent.local_transport import (
    APP_SOCKET,CONTROL_SOCKET,MAX_REQUEST,LocalUnavailable,runtime_directory,
    control,application_request,
)
from persona_agent.local_runtime import Settings,Supervisor,_listen,_lock,check_dependencies
from persona_agent.local_chat import ChatClient,safe_text


class Child:
    def __init__(self):
        self.code=None
        self.terminated=0
        self.killed=0

    def poll(self):
        return self.code

    def terminate(self):
        self.terminated+=1
        self.code=0

    def kill(self):
        self.killed+=1
        self.code=-9

    def wait(self,timeout=None):
        return self.code


class FakeApplication:
    def __init__(self):
        self.requests=[]

    def handle(self,raw):
        request=json.loads(raw)
        self.requests.append(request)
        return {"type":"echo","action":request["request"]["action"]}


@pytest.fixture
def local_dir(tmp_path):
    directory=tmp_path/"local"
    return runtime_directory(directory,create=True)


class Running:
    def __init__(self,directory,app,*,diagnostics=None,settings=None):
        self.directory=directory
        self.lock=_lock(directory)
        self.app_server=_listen(directory,APP_SOCKET)
        self.ctrl_server=_listen(directory,CONTROL_SOCKET)
        self.child=Child()
        self.supervisor=Supervisor(directory,self.lock,app,
            settings or Settings("secret-dsn","test",False,("text",)),
            {"database":"REACHABLE","schema":"FEATURE_SENTINELS_PRESENT","provider":"MODELS_LISTED"},
            spawn=lambda _:self.child,diagnostics=diagnostics)
        self.thread=threading.Thread(target=self.supervisor.serve,
            args=(self.app_server,self.ctrl_server),daemon=True)
        self.thread.start()

    def close(self):
        self.supervisor.shutdown.set()
        self.thread.join(timeout=5)
        assert not self.thread.is_alive()
        self.supervisor.finish()
        self.app_server.close()
        self.ctrl_server.close()
        os.close(self.lock)


def test_directory_and_exclusive_lock(local_dir,tmp_path):
    fd=_lock(local_dir)
    try:
        with pytest.raises(BlockingIOError):
            _lock(local_dir)
        assert (local_dir/"owner.lock").stat().st_mode&0o777==0o600
    finally:
        os.close(fd)
    other=tmp_path/"wide"
    other.mkdir(mode=0o755)
    with pytest.raises(LocalUnavailable):
        runtime_directory(other)
    alias=tmp_path/"alias"
    alias.symlink_to(local_dir,target_is_directory=True)
    with pytest.raises(LocalUnavailable):
        runtime_directory(alias)
    # A misplaced regular file must not be deleted to create a socket.
    target=local_dir/APP_SOCKET
    target.write_text("keep")
    with pytest.raises(LocalUnavailable):
        _listen(local_dir,APP_SOCKET)
    assert target.read_text()=="keep"


def test_private_socket_client_disconnect_does_not_stop_runtime(local_dir):
    app=FakeApplication()
    running=Running(local_dir,app)
    try:
        assert (local_dir/APP_SOCKET).stat().st_mode&0o777==0o600
        assert application_request(local_dir,"test-token",{"action":"status"})=={"type":"echo","action":"status"}
        assert application_request(local_dir,"test-token",{"action":"status"})["type"]=="echo"
        state=control(local_dir,"status")
        assert state["state"]=="RUNNING"
        assert state["workers"]=={"text":"PROCESS_ALIVE"}
        assert "test-token" not in repr(state) and "secret-dsn" not in repr(state)
        assert running.child.terminated==0
        with pytest.raises(BlockingIOError):
            _lock(local_dir)
        assert control(local_dir,"stop")["state"]=="DRAINING"
        running.thread.join(timeout=5)
        assert not running.thread.is_alive()
        assert running.child.terminated==1 and running.child.killed==0
    finally:
        running.close()


def test_graceful_stop_waits_for_active_request_and_rejects_new_admission(local_dir):
    entered=threading.Event()
    release=threading.Event()
    class Slow:
        def handle(self,raw):
            entered.set()
            assert release.wait(5)
            return {"type":"done"}
    running=Running(local_dir,Slow())
    results=[]
    caller=threading.Thread(target=lambda:results.append(
        application_request(local_dir,"secret",{"action":"status"},timeout=8)))
    caller.start()
    try:
        assert entered.wait(3)
        assert control(local_dir,"stop")["state"]=="DRAINING"
        assert running.thread.is_alive()
        assert application_request(local_dir,"secret",{"action":"status"})["code"]=="DRAINING"
        release.set()
        caller.join(5)
        assert results==[{"type":"done"}]
        running.thread.join(5)
        assert not running.thread.is_alive()
    finally:
        release.set()
        caller.join(5)
        running.close()


def test_chat_preserves_uncertain_message_key_and_requires_delivery_confirmation():
    sent=[]
    output=[]
    confirmations=[]
    def send(request):
        sent.append(dict(request))
        if request["action"]=="message":
            if len(sent)==1:
                raise TimeoutError("transport lost")
            return {"type":"reply","text":"Hello\x1b[2J","response_id":str(uuid4()),
                    "delivery_status":"GENERATED"}
        return {"type":"ack"}
    def confirm(prompt):
        confirmations.append(prompt)
        return False
    chat=ChatClient(send,output.append,confirm,manual_ack=True)
    assert chat.execute("Hello")
    assert chat.execute("Do not supersede")
    assert len(sent)==1
    assert chat.execute("/retry")
    assert sent[0]==sent[1]
    assert chat.pending_message is None
    assert len(confirmations)==1 and len(sent)==2
    assert "\x1b" not in "".join(output)
    assert not chat.execute("/quit")
    assert len(sent)==2
    assert safe_text("\u202e")=="\\u202e"


def test_chat_ack_only_after_successful_display():
    sent=[]
    output=[]
    response_id=str(uuid4())
    def send(request):
        sent.append(request)
        if request["action"]=="message":
            return {"type":"reply","text":"Hi","response_id":response_id,"delivery_status":"GENERATED"}
        assert any("Persona: Hi" in s for s in output)
        return {"type":"ack"}
    chat=ChatClient(send,output.append,lambda _:pytest.fail("unexpected manual confirmation"))
    chat.execute("Hi")
    assert sent[1]=={"action":"ack","response_id":response_id}


def test_configuration_is_explicit_and_credentials_not_repr():
    settings=Settings.from_env({"PERSONA_APPLICATION_DSN":"postgresql://secret",
        "PERSONA_MODEL_ROUTING":"registry","PERSONA_LOCAL_WORKERS":"text,memory"})
    assert settings.registry and settings.workers==("text","memory")
    assert "secret" not in repr(settings)
    for extra in ({"PERSONA_LOCAL_WORKERS":"text,text"},{"PERSONA_LOCAL_WORKERS":"unreviewed"},
                  {"PERSONA_MODEL_ROUTING":"legacy"},{"PERSONA_MODEL_ROUTING":"unknown"}):
        with pytest.raises(LocalUnavailable):
            Settings.from_env({"PERSONA_APPLICATION_DSN":"secret","PERSONA_MODEL_ROUTING":"registry",**extra})


def test_live_application_socket_reuses_existing_auth_and_delivery(dsn,local_dir):
    from persona_agent.application_host import AuthenticatedTextApplication
    from test_phase1_conversation import seed,FakeGateway
    from test_mvp07a_application import provision
    from test_p35_f1_inspection import snapshot
    import psycopg
    uid,iid=seed(dsn)
    credential=provision(dsn,uid,iid)
    gateway=FakeGateway("Local response")
    running=Running(local_dir,AuthenticatedTextApplication(dsn,gateway))
    try:
        before=snapshot(dsn,uid)
        assert application_request(local_dir,"wrong",{"action":"status"})["code"]=="NOT_AUTHORIZED"
        assert application_request(local_dir,credential.token,{"action":"status"})["latest"] is None
        assert snapshot(dsn,uid)==before
        request={"action":"message","text":"Hello there","idempotency_key":str(uuid4())}
        result=application_request(local_dir,credential.token,request)
        assert result["type"]=="reply" and result["delivery_status"]=="GENERATED"
        # Separate connections deliberately mimic closing/reopening a client.
        replay=application_request(local_dir,credential.token,request)
        assert replay["response_id"]==result["response_id"] and replay["replayed"]
        assert len(gateway.calls)==1
        with psycopg.connect(dsn,autocommit=True) as conn:
            assert conn.execute("SELECT delivery_status FROM conversation_responses WHERE response_id=%s",
                                (result["response_id"],)).fetchone()==("GENERATED",)
        ack=application_request(local_dir,credential.token,{"action":"ack","response_id":result["response_id"]})
        assert ack["type"]=="ack"
        assert control(local_dir,"status")["state"]=="RUNNING"
    finally:
        running.close()
    # Service-only stop/restart does not reset persistent application state.
    restarted=Running(local_dir,AuthenticatedTextApplication(dsn,FakeGateway("must not regenerate")))
    try:
        latest=application_request(local_dir,credential.token,{"action":"status"})["latest"]
        assert latest["response_id"]==result["response_id"] and latest["delivery_status"]=="DELIVERED"
    finally:
        restarted.close()


def test_schema_feature_probe_without_model_dispatch(dsn):
    report=check_dependencies(Settings(dsn,None,True,("text",)))
    assert report["database"]=="REACHABLE"
    assert report["schema"]=="FEATURE_SENTINELS_PRESENT"
    assert report["provider"]=="REGISTRY_OWNER_PROBE_REQUIRED"


def test_worker_inherited_lock_prevents_replacement_until_exit(local_dir):
    import subprocess
    import sys
    fd=_lock(local_dir)
    child=None
    try:
        # Use a real child and pass exactly the same inherited descriptor
        # as the production worker launcher; no database or provider.
        child=subprocess.Popen([sys.executable,"-c","import time; time.sleep(60)"],
                               pass_fds=(fd,),stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        os.close(fd)
        fd=None
        with pytest.raises(BlockingIOError):
            _lock(local_dir)
        child.terminate()
        child.wait(timeout=5)
        new=_lock(local_dir)
        os.close(new)
    finally:
        if fd is not None:
            os.close(fd)
        if child is not None and child.poll() is None:
            child.kill()
            child.wait(timeout=5)


def test_service_environment_does_not_inherit_client_bearers():
    from persona_agent.local_runtime import service_environment
    source={"PERSONA_APPLICATION_TOKEN":"private-user-token",
            "PERSONA_INSPECTION_TOKEN":"private-inspection-token",
            "PERSONA_APPLICATION_DSN":"operator-db"}
    assert service_environment(source)=={"PERSONA_APPLICATION_DSN":"operator-db"}
    assert len(source)==3

def test_auto_ack_flush_failure_and_uncertain_ack_recovery():
    response_id=str(uuid4())
    sent=[]
    output=[]
    def send(request):
        sent.append(dict(request))
        if request["action"]=="message":
            return {"type":"reply","text":"Hi","response_id":response_id,"delivery_status":"GENERATED"}
        if request["action"]=="ack":
            raise TimeoutError("ack outcome uncertain")
        raise AssertionError(request)
    def failed_display(text):
        if text.startswith("Persona:"):
            raise OSError("flush failed")
        output.append(text)
    chat=ChatClient(send,failed_display,lambda _:pytest.fail("unexpected confirmation"))
    chat.execute("Hi")
    assert [r["action"] for r in sent]==["message"]
    chat=ChatClient(send,output.append,lambda _:pytest.fail("unexpected confirmation"))
    chat.execute("Hi")
    assert sent[-1]=={"action":"ack","response_id":response_id}
    assert "Delivery acknowledgment uncertain" in "".join(output)
    assert response_id in "".join(output)
    assert chat.pending_message is None


def test_auto_ack_does_not_repeat_ack_for_already_delivered_response():
    output=[]
    sent=[]
    def send(request):
        sent.append(request)
        return {"type":"reply","text":"Hi","response_id":str(uuid4()),"delivery_status":"DELIVERED"}
    chat=ChatClient(send,output.append,lambda _:pytest.fail("unexpected confirmation"))
    chat.execute("Hi")
    assert len(sent)==1 and output==["Persona: Hi\n"]


def test_legacy_startup_validates_only_configured_workloads():
    base={"PERSONA_APPLICATION_DSN":"secret","PERSONA_APPLICATION_MODEL":"qwen3.5:9b",
          "PERSONA_LOCAL_WORKERS":"text,summary","PERSONA_CONVERSATION_TIMEOUT_SECONDS":"90",
          "PERSONA_SUMMARY_THINKING":"off","PERSONA_COGNITION_THINKING":"invalid"}
    assert not Settings.from_env(base).registry
    for changes in ({"PERSONA_CONVERSATION_TIMEOUT_SECONDS":"301"},{"PERSONA_SUMMARY_THINKING":"invalid"}):
        with pytest.raises(LocalUnavailable):
            Settings.from_env({**base,**changes})
    assert Settings.from_env({**base,"PERSONA_MODEL_ROUTING":"registry",
                             "PERSONA_SUMMARY_THINKING":"invalid"}).registry

def test_supervisor_reports_actual_startup_model_bindings(local_dir):
    env={"PERSONA_APPLICATION_DSN":"postgresql://private:secret@localhost/db",
         "PERSONA_APPLICATION_MODEL":"qwen3.5:9b","PERSONA_LOCAL_WORKERS":"summary,cognition",
         "SUMMARY_MODEL":"qwen2.5:7b","PERSONA_SUMMARY_TIMEOUT_SECONDS":"45",
         "PERSONA_CONVERSATION_THINKING":"off","PERSONA_CONVERSATION_TIMEOUT_SECONDS":"90"}
    settings=Settings.from_env(env)
    running=Running(local_dir,FakeApplication(),settings=settings)
    try:
        # Changing a separate environment mapping cannot change the
        # owning supervisor's recorded startup settings.
        env["SUMMARY_MODEL"]="wrong"
        report=control(local_dir,"model-settings")
        assert report["state"]=="RUNNING"
        rows={r["role"]:r for r in report["settings"]["bindings"]}
        assert rows["conversation"]["model"]=="qwen3.5:9b"
        assert rows["conversation"]["timeout_seconds"]==90 and rows["conversation"]["thinking"]=="off"
        assert rows["summary"]["model"]=="qwen2.5:7b" and rows["summary"]["timeout_seconds"]==45
        assert rows["cognition"]["model"]=="qwen3.5:9b"
        assert not rows["goal-evaluation"]["configured"] and rows["goal-evaluation"]["model"] is None
        assert "secret" not in json.dumps(report)
        assert not running.supervisor.app.requests
    finally:
        running.close()
    registry=Settings.from_env({**env,"PERSONA_MODEL_ROUTING":"registry"}).model_settings
    assert registry.routing=="registry" and all(row.model is None and row.timeout_seconds is None
        for row in registry.bindings)
