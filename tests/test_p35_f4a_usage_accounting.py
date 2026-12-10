"""F4a real PostgreSQL, fake HTTP: scoped, exactly-once dispatch accounting."""
import json
from urllib.error import URLError
from uuid import uuid4

import pytest
psycopg=pytest.importorskip("psycopg")

from persona_agent.conversation import ingest_text,respond_to_text
from persona_agent.conversation_contracts import ModelUnavailable
from persona_agent.inference_usage import InferenceUsage
from persona_agent.model_admission import finish_dispatch,release_stopped_dispatch
from persona_agent.model_probe import probe_model
from persona_agent.model_registry import inspect_models,replace_registry
from persona_agent.model_registry_contracts import RegistrySpec
from persona_agent.registered_model_gateway import credential_environment_name
from persona_agent.runtime import PermissionDenied
from persona_agent.runtime_model_routing import RegistryRuntime
from persona_agent.inspection_views import trace_turn
from test_phase1_conversation import actor,call,seed,command
from test_phase1_model_gateway import FakeHTTPResponse
from test_p35_f2a_developer_cli import credential,cli
from test_p35_f3a_model_contracts import fixture_spec
from test_p35_f3a_model_registry import operator,replace_command
from test_p35_f3b_runtime_routing import install_models,dispatch_rows


def response(payload):
    return FakeHTTPResponse(json.dumps(payload).encode())


def test_registered_usage_and_replay_are_durable_and_scoped(dsn,monkeypatch):
    uid,iid,other=seed(dsn,two=True)
    spec,profiles=install_models(dsn,uid,iid,{"CONVERSATION":("local-chat",)})
    sent=[]
    def transport(req,timeout):
        sent.append(req)
        return response({"message":{"content":"An oak is a tree.","thinking":"private provider trace"},
            "prompt_eval_count":31,"eval_count":7,"done_reason":"stop"})
    monkeypatch.setattr("persona_agent.registered_model_gateway.restricted_open",transport)
    turn=call(dsn,ingest_text,actor(uid),command(iid,text="Explain an oak tree."))
    reply=call(dsn,respond_to_text,actor(uid),turn.turn_id,RegistryRuntime())
    row,=dispatch_rows(dsn,uid,iid)
    assert row["owner_result_id"]==reply.response_id and row["source_id"]==turn.turn_id
    assert row["input_tokens_reported"]==31 and row["output_tokens_reported"]==7
    assert row["usage_version"]==1 and row["invocation_duration_ms"]>=0
    assert row["cached_input_tokens_reported"] is None
    with pytest.raises(ModelUnavailable):
        call(dsn,finish_dispatch,uid,iid,row["dispatch_id"],success=True,reason="COMPLETED",
             usage=InferenceUsage(999,999),duration_ms=1)
    replay=call(dsn,respond_to_text,actor(uid),turn.turn_id,RegistryRuntime())
    assert replay.response_id==reply.response_id
    assert len(sent)==1 and dispatch_rows(dsn,uid,iid)==[row]
    inspector=credential(dsn,uid,iid)
    trace=call(dsn,trace_turn,inspector.token,iid,turn.turn_id)
    assert trace["token_usage"]["input_tokens_reported"]==31
    assert trace["first_token_ms"] is None
    # Another revision must not relabel old consumption.
    changed=spec.model_dump(mode="json")
    changed["profiles"][0]["model"]="replacement"
    call(dsn,replace_registry,operator(uid),replace_command(iid,RegistrySpec.model_validate(changed),1))
    view=call(dsn,inspect_models,inspector.token,iid)
    assert view["registry_revision"]==2
    total=view["usage"]["total"]
    assert total["admitted_attempts"]==total["input_known_attempts"]==1
    assert total["input_tokens_reported"]==31 and total["output_tokens_reported"]==7
    group,=view["usage"]["groups"]
    assert group["registry_revision"]==1 and group["profile_id"]==profiles["local-chat"].profile_id
    assert group["workload"]=="CONVERSATION"
    assert "private provider trace" not in repr(view)
    with pytest.raises(PermissionDenied):
        call(dsn,inspect_models,inspector.token,other)
    other_token=credential(dsn,uid,other)
    empty=call(dsn,inspect_models,other_token.token,other)["usage"]["total"]
    assert empty["admitted_attempts"]==0 and empty["input_tokens_reported"] is None
    code,out,err=cli(dsn,iid,inspector,"inspect","models","--format","json")
    assert code==0 and not err
    assert json.loads(out)["usage"]["total"]["input_tokens_reported"]==31


def test_failed_attempts_and_unknown_usage_do_not_look_free(dsn,monkeypatch):
    uid,iid=seed(dsn)
    install_models(dsn,uid,iid,{"CONVERSATION":("local-chat",)})
    responses=iter([
        {"message":{"content":"truncated"},"done_reason":"length","prompt_eval_count":11,"eval_count":3},
        URLError("synthetic transport failure"),
        {"message":{"content":"Complete."},"done_reason":"stop"},
    ])
    def transport(req,timeout):
        value=next(responses)
        if isinstance(value,Exception):
            raise value
        return response(value)
    monkeypatch.setattr("persona_agent.registered_model_gateway.restricted_open",transport)
    turn=call(dsn,ingest_text,actor(uid),command(iid,text="Explain an oak tree."))
    # Reuse the same pending turn; each independent admitted call is a
    # different attempt and must be charged/accounted independently.
    for _ in range(2):
        with pytest.raises(ModelUnavailable):
            call(dsn,respond_to_text,actor(uid),turn.turn_id,RegistryRuntime())
    call(dsn,respond_to_text,actor(uid),turn.turn_id,RegistryRuntime())
    rows=dispatch_rows(dsn,uid,iid)
    assert [r["status"] for r in rows]==["FAILED","FAILED","SUCCEEDED"]
    assert [r["input_tokens_reported"] for r in rows]==[11,None,None]
    assert [r["output_tokens_reported"] for r in rows]==[3,None,None]
    assert all(r["usage_version"]==1 and r["invocation_duration_ms"]>=0 for r in rows)
    token=credential(dsn,uid,iid)
    total=call(dsn,inspect_models,token.token,iid)["usage"]["total"]
    assert total["admitted_attempts"]==3 and total["failed"]==2
    assert total["input_known_attempts"]==total["output_known_attempts"]==1
    assert total["input_tokens_reported"]==11 and total["output_tokens_reported"]==3


def test_synthetic_openai_usage_preserves_subsets(dsn,monkeypatch):
    uid,iid=seed(dsn)
    spec=fixture_spec()
    cloud=spec.providers[1]
    profile=spec.profiles[2]
    call(dsn,replace_registry,operator(uid),replace_command(iid,spec))
    env={credential_environment_name(uid,cloud.credential):"synthetic-test-secret"}
    monkeypatch.setattr("persona_agent.registered_model_gateway.restricted_open",
        lambda *a,**k:response({"choices":[{"finish_reason":"stop","message":{"content":"OK"}}],
            "usage":{"prompt_tokens":80,"completion_tokens":25,
                "prompt_tokens_details":{"cached_tokens":20},
                "completion_tokens_details":{"reasoning_tokens":10}}}))
    result=call(dsn,probe_model,operator(uid),iid,profile_id=profile.profile_id,env=env)
    assert result.outcome=="SUCCESS"
    row,=dispatch_rows(dsn,uid,iid)
    assert row["dispatch_id"]==result.probe_id and row["data_class"]=="SYNTHETIC"
    assert (row["input_tokens_reported"],row["output_tokens_reported"],
            row["cached_input_tokens_reported"],row["reasoning_output_tokens_reported"])==(80,25,20,10)
    assert row["invocation_duration_ms"]==result.duration_ms
    assert "synthetic-test-secret" not in repr(row)


def test_stopped_dispatch_keeps_usage_unknown_and_rejects_late_finalize(dsn,monkeypatch):
    uid,iid=seed(dsn)
    install_models(dsn,uid,iid,{"CONVERSATION":("local-chat",)})
    turn=call(dsn,ingest_text,actor(uid),command(iid,text="Explain an oak tree."))
    def transport(req,timeout):
        row,=dispatch_rows(dsn,uid,iid)
        assert row["status"]=="ACTIVE" and row["usage_version"] is None
        assert call(dsn,release_stopped_dispatch,operator(uid),iid,row["dispatch_id"])
        return response({"message":{"content":"Late reply."},"prompt_eval_count":12,"eval_count":3})
    monkeypatch.setattr("persona_agent.registered_model_gateway.restricted_open",transport)
    with pytest.raises(ModelUnavailable,match="no longer current"):
        call(dsn,respond_to_text,actor(uid),turn.turn_id,RegistryRuntime())
    row,=dispatch_rows(dsn,uid,iid)
    assert row["status"]=="STOPPED" and row["owner_result_id"] is None
    assert row["usage_version"] is None and row["input_tokens_reported"] is None
    token=credential(dsn,uid,iid)
    total=call(dsn,inspect_models,token.token,iid)["usage"]["total"]
    assert total["admitted_attempts"]==total["stopped"]==1
    assert total["input_known_attempts"]==0 and total["input_tokens_reported"] is None


def test_summary_usage_correlates_to_claim_and_owner_result(dsn,monkeypatch):
    import test_phase2_summaries as owner
    from persona_agent.summary_memory import run_summary
    from persona_agent.inspection_views import trace_operation
    uid,iid,_=owner.seed(dsn)
    conv=uuid4()
    owner.history(dsn,uid,iid,conv)
    scheduled=owner.schedule(dsn,uid,iid,conv,max_turns=5)
    lease=owner.claim(dsn)
    assert lease.operation_id==scheduled.operation_id
    install_models(dsn,uid,iid,{"SHORT_SUMMARY":("fake-summary-v1",)})
    monkeypatch.setattr("persona_agent.registered_model_gateway.restricted_open",
        lambda *a,**k:response({"message":{"content":json.dumps({
            "summary":"The user discussed gardening.","episodes":[]})},
            "prompt_eval_count":125,"eval_count":18,"done_reason":"stop"}))
    result=owner.call(dsn,run_summary,lease,RegistryRuntime())
    row,=dispatch_rows(dsn,uid,iid)
    assert row["source_kind"]=="OPERATION" and row["source_id"]==lease.operation_id
    assert row["claim_generation"]==lease.claim_generation
    assert row["owner_result_id"]==result.summary_id and row["workload"]=="SHORT_SUMMARY"
    assert (row["input_tokens_reported"],row["output_tokens_reported"])==(125,18)
    token=credential(dsn,uid,iid)
    trace=call(dsn,trace_operation,token.token,iid,lease.operation_id)
    assert trace["operation"]["status"]=="COMPLETED"
    assert trace["model_dispatches"]["records"][0]["input_tokens_reported"]==125


def test_rejected_admission_is_not_an_inference_attempt(dsn,monkeypatch):
    uid,iid=seed(dsn)
    install_models(dsn,uid,iid,{"LONG_SUMMARY":("summary-only",)})
    monkeypatch.setattr("persona_agent.registered_model_gateway.restricted_open",
        lambda *a,**k:pytest.fail("rejected admission reached provider"))
    turn=call(dsn,ingest_text,actor(uid),command(iid,text="Explain an oak tree."))
    with pytest.raises(ModelUnavailable):
        call(dsn,respond_to_text,actor(uid),turn.turn_id,RegistryRuntime())
    row,=dispatch_rows(dsn,uid,iid)
    assert row["status"]=="REJECTED" and row["usage_version"] is None
    token=credential(dsn,uid,iid)
    total=call(dsn,inspect_models,token.token,iid)["usage"]["total"]
    assert total["admitted_attempts"]==0 and total["input_tokens_reported"] is None
