"""Full F7b owner path against PostgreSQL and a strictly fake HTTP transport.

CI never contacts OpenAI. Fake transport proves exact contract, not live API.
"""
import io
import json
from urllib.error import URLError
from uuid import UUID

import pytest

psycopg=pytest.importorskip("psycopg")
from scripts import p35_f7b_provider_verification as runner
from persona_agent.model_probe import PROBE_MESSAGES,STRUCTURED_MESSAGES,PROBE_SCHEMA
from persona_agent.model_registry import read_registry,REGISTRY_OPERATOR
from persona_agent.lifecycle import TrustedPlatformActor


@pytest.mark.parametrize("case",["success","text_failure","schema_failure","missing_usage"])
def test_registered_verification_uses_only_two_synthetic_calls_and_revokes(dsn,monkeypatch,case):
    calls=[]
    secret="synthetic-f7b-test-secret"
    def transport(req,timeout):
        assert req.full_url=="https://api.openai.com/v1/chat/completions"
        assert req.get_header("Authorization")=="Bearer "+secret
        assert timeout==15
        body=json.loads(req.data)
        calls.append(body)
        assert len(calls)<=2
        structured=len(calls)==2
        assert body["model"]=="fixture-cloud-model"
        assert body["max_completion_tokens"]==128
        assert body["store"] is False and body["stream"] is False
        assert "tools" not in body
        assert body["messages"]==[{"role":m.role,"content":m.content}
            for m in (STRUCTURED_MESSAGES if structured else PROBE_MESSAGES)]
        if structured:
            assert body["response_format"]["json_schema"]["schema"]==PROBE_SCHEMA
            assert body["response_format"]["json_schema"]["strict"] is True
        else:
            assert "response_format" not in body
        if case=="text_failure":
            raise URLError("unavailable")
        text='{"ok":false}' if structured and case=="schema_failure" else '{"ok":true}' if structured else "OK"
        reply={"choices":[{"finish_reason":"stop","message":{"content":text}}],
               "usage":{"prompt_tokens":20,"completion_tokens":3}}
        if case=="missing_usage":
            reply.pop("usage")
        return io.BytesIO(json.dumps(reply).encode())
    monkeypatch.setattr("persona_agent.registered_model_gateway.restricted_open",transport)
    report={}
    with psycopg.connect(dsn,autocommit=True) as conn:
        if case in ("text_failure","schema_failure"):
            with pytest.raises(runner.Rejected):
                runner.verify(conn,"fixture-cloud-model",secret,report)
        else:
            assert runner.verify(conn,"fixture-cloud-model",secret,report)==(case=="success")
        assert report["probe_calls_started"]==len(calls)==(1 if case=="text_failure" else 2)
        assert report["private_route_denied"] and report["synthetic_route_exact"]
        assert report["scope_unchanged"] and report["reference_revoked"]
        assert report["budget_reservation_count"]==len(calls)
        uid,iid=UUID(report["user_id"]),UUID(report["instance_id"])
        snapshot=read_registry(conn,TrustedPlatformActor(user_id=uid,source_id=REGISTRY_OPERATOR),iid)
        assert snapshot.revision==2 and not snapshot.spec.providers[0].enabled
        assert UUID(report["credential_ref_id"]) in snapshot.spec.revoked_credentials
        assert secret not in snapshot.model_dump_json()
        assert secret not in json.dumps(report)
        assert "Synthetic connection check" not in json.dumps(report)
        assert not runner.evaluate(report) or case=="success"
