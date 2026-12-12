"""Driver-free fixed request and frozen client tests."""
from uuid import uuid4
import pytest
from pydantic import ValidationError
from persona_agent.application_contracts import ApplicationEnvelope
from persona_agent.procedure_agent_contracts import RenewBackgroundAgentStepCommand,RetryBlockedBackgroundAgentStepCommand
from persona_agent.procedure_contracts import procedure_approval_phrase
from persona_agent.local_admin_core import UserAdmin,ClientError,GlobalHealthAdmin

def test_retry_envelope_allows_only_specialized_command_and_rejects_global_read():
    base={"instance_id":str(uuid4()),"expected_generation":1,"idempotency_key":"test-key",
          "conversation_id":str(uuid4()),"evidence_turn_id":str(uuid4()),"evidence_quote":"Retry this step",
          "operation_id":str(uuid4()),"run_id":str(uuid4()),"expected_run_version":1,
          "step_id":"inspect","expected_step_version":1,"expected_task_version":1,
          "max_words":5,"expected_background_epoch":3}
    for cmd in (RenewBackgroundAgentStepCommand(**base,resume_from_operation_id=uuid4(),resume_checkpoint_ref="checkpoint"),
                RetryBlockedBackgroundAgentStepCommand(**base,retry_from_operation_id=uuid4(),expected_source_version=2)):
        value=ApplicationEnvelope.model_validate({"token":"bearer","request":{
            "action":"procedure_retry_apply","command":cmd.model_dump(mode="json")}})
        assert type(value.request.command) is type(cmd)
    for request in ({"action":"procedure_retry_apply","command":base},
                    {"action":"global_operator_health"},
                    {"action":"procedure_retry_preview","request_id":str(uuid4()),
                     "source_operation_id":str(uuid4()),"evidence_turn_id":str(uuid4()),
                     "evidence_quote":"Retry","user_id":str(uuid4())}):
        with pytest.raises(ValidationError):
            ApplicationEnvelope.model_validate({"token":"bearer","request":request})
    with pytest.raises(ClientError):
        GlobalHealthAdmin({"PERSONA_ADMIN_DSN":"not-a-global-dsn"})

def test_native_retry_freezes_exact_command_and_approval_turn():
    instance,conversation,source,evidence,approval=map(str,(uuid4(),uuid4(),uuid4(),uuid4(),uuid4()))
    sent=[]
    def send(request):
        sent.append(request)
        if request["action"]=="procedure_retry_preview":
            cmd=RenewBackgroundAgentStepCommand(instance_id=instance,expected_generation=1,
                idempotency_key="application-procedure-retry:"+request["request_id"],conversation_id=conversation,
                evidence_turn_id=evidence,evidence_quote=request["evidence_quote"],operation_id=request["request_id"],
                run_id=uuid4(),expected_run_version=1,step_id="inspect",expected_step_version=1,
                expected_task_version=1,expected_background_epoch=3,max_words=5,
                resume_from_operation_id=source,resume_checkpoint_ref="procedure-step:v1:"+source+":1")
            return {"type":"procedure_retry_preview","route":"RENEW_SAFE_STOP","instance_id":instance,
                    "generation":1,"command":cmd.model_dump(mode="json"),
                    "approval_phrase":procedure_approval_phrase(cmd),"execution_authorized":False}
        return {"type":"procedure_retry_receipt"}
    client=UserAdmin(None,"bearer",send=send).procedure_retry
    draft=client.prepare(source,evidence,"Retry this step")
    rid=client.pending.request_id
    draft["command"]["max_words"]=20
    assert client.pending.change["max_words"]==5
    with pytest.raises(ClientError):
        client.apply(approval)
    client.apply(approval,confirmed=True)
    assert sent[-1]["command"]["max_words"]==5 and sent[-1]["command"]["approval_turn_id"]==approval
    exact=sent[-1]
    client.apply(approval,confirmed=True)
    assert sent[-1]==exact
    with pytest.raises(ClientError):
        client.apply(str(uuid4()),confirmed=True)
    client.discard()
    client.receipt(rid)
    assert sent[-1]=={"action":"procedure_retry_receipt","operation_id":rid}
