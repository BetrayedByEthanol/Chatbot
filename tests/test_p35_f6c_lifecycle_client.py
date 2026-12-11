"""Driver-free typed lifecycle and client secret-separation contracts."""
import json
from uuid import uuid4
import pytest
from persona_agent.application_contracts import ApplicationEnvelope
from persona_agent.local_admin_core import LifecycleClient,ClientError
from persona_agent.local_chat import ChatClient


def fixture():
    source,target=map(str,(uuid4(),uuid4()))
    session,conv=map(str,(uuid4(),uuid4()))
    expires="2027-01-01T00:00:00+00:00"
    secret="a"*43
    calls=[]
    pending={}
    def send(request):
        calls.append(request)
        if request["action"]=="lifecycle_list":
            return {"type":"lifecycle_list","instance_id":source,"generation":1,
                    "mode":"FOREGROUND","presence_revision":0,"records":[],"next_after_instance":None}
        if request["action"]=="lifecycle_preview":
            pending.update(request)
            return {"type":"lifecycle_preview","status":"PENDING","request_id":request["request_id"],
                    "instance_id":source,"generation":1,"change":request["change"],"approval_sha256":"b"*64}
        change=pending["change"]
        result={"type":"lifecycle_receipt","status":"COMMITTED","request_id":pending["request_id"],
                "change":change,"instance_id":target,"generation":2,"presence_revision":1,
                "mode":"FOREGROUND","replayed":False,"reconnect_required":True,
                "successor_session_id":session,"successor_conversation_id":conv,"successor_expires_at":expires}
        if request["action"]=="lifecycle_approve":
            assert request["approval_sha256"]=="b"*64
            result["successor_credential"]={"token":secret,"session_id":session,"conversation_id":conv,"expires_at":expires}
        return result
    return source,target,secret,calls,send


def test_exact_switch_preview_and_secret_separation():
    source,target,secret,calls,send=fixture()
    client=LifecycleClient(send)
    with pytest.raises(ClientError):
        client.prepare("SWITCH",target)
    client.list()
    p=client.prepare("SWITCH",target)
    assert p["change"]["expected_presence_revision"]==0
    assert p["change"]["target_instance_id"]==target
    copy=client.pending.change
    copy["target_instance_id"]=source
    with pytest.raises(ClientError):
        client.approve()
    result=client.approve(confirmed=True)
    assert result.credential.token==secret
    assert secret not in repr(result)
    assert secret not in json.dumps(result.receipt)
    assert "successor_credential" not in client.receipt()
    assert calls[-1]=={"action":"lifecycle_receipt","request_id":p["request_id"]}


def test_terminal_adopts_new_bearer_only_after_explicit_confirmation():
    _,target,secret,calls,send=fixture()
    out,adopted=[],[]
    chat=ChatClient(send,out.append,lambda _:True,adopt_successor=adopted.append)
    assert chat.execute("/switch "+target)
    assert len(adopted)==1 and adopted[0].token==secret
    assert secret not in "".join(out)
    assert chat.lifecycle.pending is None
    assert [r["action"] for r in calls]==["lifecycle_list","lifecycle_preview","lifecycle_approve"]
    _,target,secret,calls,send=fixture()
    chat=ChatClient(send,out.append,lambda _:False,adopt_successor=adopted.append)
    chat.execute("/switch "+target)
    assert len(adopted)==1
    assert [r["action"] for r in calls]==["lifecycle_list","lifecycle_preview"]


@pytest.mark.parametrize("extra",[
    {"actor":"forged"},{"user_id":str(uuid4())},{"session_id":str(uuid4())},
    {"expected_generation":True},{"expected_presence_revision":-1},{"action":"IDLE_TIMEOUT"},
    {"expected_mode":"INACTIVE"},{"token":"forged"},
])
def test_untrusted_lifecycle_fields_rejected(extra):
    change={"action":"SWITCH","target_instance_id":str(uuid4()),"expected_generation":1,
            "expected_presence_revision":0,"expected_mode":"FOREGROUND",**extra}
    with pytest.raises(ValueError):
        ApplicationEnvelope.model_validate({"token":"test","request":{
            "action":"lifecycle_preview","request_id":str(uuid4()),"change":change}})
