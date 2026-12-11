"""F7b protocol and explicit operator decision, with no live network calls."""
from copy import deepcopy
import json
from pathlib import Path
from uuid import uuid4

import pytest

from scripts import p35_f7b_provider_verification as runner


def test_protocol_requires_exact_choice_and_bounded_requests():
    live=runner.new_protocol("a"*40,runner.LIVE,"fixture-model")
    assert live["max_requests"]==2
    assert live["max_output_tokens_per_request"]==128
    local=runner.new_protocol("a"*40,runner.LOCAL)
    assert local["max_requests"]==local["max_output_tokens_per_request"]==0
    assert local["run_id"]!=live["run_id"]
    for field,value in (("max_requests",3),("max_requests",True),("model",None),
                        ("max_output_tokens_per_request",129),("decision","AUTO"),
                        ("model","sk-test-secret"),("checkout_sha","wrong"),("run_id","wrong")):
        with pytest.raises(runner.Rejected):
            runner.protocol({**live,field:value})
    for field,value in (("model","fixture-model"),("max_requests",2),("max_output_tokens_per_request",1)):
        with pytest.raises(runner.Rejected):
            runner.protocol({**local,field:value})
    with pytest.raises(runner.Rejected):
        runner.protocol({**live,"api_key":"secret"})
    with pytest.raises(runner.Rejected):
        runner.protocol({**live,"prompt":"private text"})
    with pytest.raises(runner.Rejected):
        runner.protocol({**live,"endpoint":"https://example.test"})


def prepared(tmp_path,monkeypatch,decision):
    monkeypatch.delenv("CI",raising=False)
    monkeypatch.delenv("GITHUB_ACTIONS",raising=False)
    monkeypatch.setattr(runner,"git_identity",lambda:("a"*40,True))
    p=runner.new_protocol("a"*40,decision,"fixture-model" if decision==runner.LIVE else None)
    raw=json.dumps(p,indent=2).encode()
    file=tmp_path/"plan.json"
    file.write_bytes(raw)
    out=tmp_path/"evidence"
    args=["run","--protocol",str(file),"--approve-sha256",runner.digest(raw),"--out-dir",str(out)]
    return p,raw,out,args


def test_local_only_records_explicit_scope_without_provider_or_database(tmp_path,monkeypatch):
    p,raw,out,args=prepared(tmp_path,monkeypatch,runner.LOCAL)
    monkeypatch.setattr(runner,"check_database",lambda *a:pytest.fail("unexpected database"))
    monkeypatch.setattr(runner,"prompt_key",lambda:pytest.fail("unexpected key prompt"))
    monkeypatch.setattr(runner,"verify",lambda *a:pytest.fail("unexpected provider"))
    monkeypatch.setenv("OPENAI_API_KEY","ambient-key-not-authorized")
    assert runner.main(args)==0
    assert (out/"approved-protocol.json").read_bytes()==raw
    report=json.loads((out/"provider-report.json").read_bytes())
    assert report["status"]=="RECORDED" and report["cloud_live"]=="NOT_RUN"
    assert report["scope_decision"]=="LOCAL_ONLY_OPERATOR_DECLARED"
    assert report["probe_calls_started"]==0 and not report["runtime_configuration_changed"]
    assert not report["full_phase_acceptance"] and not report["private_cloud_authorized"]
    assert report["protocol_sha256"]==runner.digest(raw)
    assert report["run_id"]==p["run_id"]
    assert "ambient-key-not-authorized" not in repr(report)
    assert (out.stat().st_mode&0o077)==0
    assert ((out/"provider-report.json").stat().st_mode&0o077)==0
    assert runner.main(args)==2  # no overwrite/re-execution at same evidence path


@pytest.mark.parametrize("fault",["hash","checkout","ci"])
def test_unapproved_or_ci_live_run_refuses_before_database_or_key(tmp_path,monkeypatch,fault):
    _,_,out,args=prepared(tmp_path,monkeypatch,runner.LIVE)
    monkeypatch.setattr(runner,"check_database",lambda *a:pytest.fail("unexpected database"))
    monkeypatch.setattr(runner,"prompt_key",lambda:pytest.fail("unexpected key"))
    if fault=="hash":
        args[args.index("--approve-sha256")+1]="0"*64
    elif fault=="checkout":
        monkeypatch.setattr(runner,"git_identity",lambda:("b"*40,True))
    else:
        monkeypatch.setenv("CI","true")
    assert runner.main(args)==2
    assert not out.exists()


def test_no_ambient_key_or_echoing_fallback(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY","ambient-key")
    monkeypatch.setattr(runner.sys.stdin,"isatty",lambda:False)
    monkeypatch.setattr(runner.getpass,"getpass",lambda *a:pytest.fail("unsafe prompt"))
    with pytest.raises(runner.Rejected):
        runner.prompt_key()


def test_live_preflight_failure_is_not_local_only_acceptance(tmp_path,monkeypatch):
    _,_,out,args=prepared(tmp_path,monkeypatch,runner.LIVE)
    def denied(*a):
        raise runner.Rejected("test database unavailable")
    monkeypatch.setattr(runner,"check_database",denied)
    monkeypatch.setattr(runner,"prompt_key",lambda:pytest.fail("unexpected key"))
    assert runner.main(args)==2
    report=json.loads((out/"provider-report.json").read_bytes())
    assert report["status"]=="BLOCKED" and report["scope_decision"]=="PENDING"
    assert report["cloud_live"]=="NOT_RUN" and report["probe_calls_started"]==0


def good_evidence():
    profile,provider=str(uuid4()),str(uuid4())
    report={"profile_id":profile,"provider_id":provider,"probe_calls_started":2,
            "budget_reservation_count":2,"scope_unchanged":True,"private_route_denied":True,
            "synthetic_route_exact":True,"reference_revoked":True,"probes":[],"dispatches":[]}
    for cap in ("TEXT","STRUCTURED"):
        probe=str(uuid4())
        report["probes"].append({"probe_id":probe,"profile_id":profile,"registry_revision":1,
                                 "capability":cap,"outcome":"SUCCESS","duration_ms":42,"workload":None})
        report["dispatches"].append({"dispatch_id":probe,"source_id":probe,"profile_id":profile,
            "provider_id":provider,"registry_revision":1,"capability":cap,"source_kind":"PROBE",
            "data_class":"SYNTHETIC","status":"SUCCEEDED","reason":"COMPLETED","priority_class":"P1",
            "budget_policy_revision":1,"output_tokens":128,"owner_result_id":None,"usage_version":1,
            "input_tokens_reported":20,"output_tokens_reported":3,"invocation_duration_ms":42,
            "events":[{"event_id":str(uuid4()),"event_type":kind,"outcome":outcome,"capability":cap,
                "profile_id":profile,"registry_revision":"1","outbox_recorded":True}
                for kind,outcome in (("model.probe.started.v1","ADMITTED"),("model.probe.finished.v1","SUCCESS"))]})
    return report


@pytest.mark.parametrize("field,value",[
    ("status","FAILED"),("data_class","PRIVATE"),("profile_id","wrong"),("registry_revision",2),
    ("input_tokens_reported",None),("output_tokens_reported",129),("owner_result_id","wrong"),
    ("budget_policy_revision",None),("invocation_duration_ms",43),("events",[]),
])
def test_evidence_requires_exact_durable_usage_and_audit(field,value):
    report=good_evidence()
    assert runner.evaluate(report)
    broken=deepcopy(report)
    broken["dispatches"][0][field]=value
    assert not runner.evaluate(broken)


def test_evidence_cannot_pass_with_missing_probe_revocation_or_scope():
    report=good_evidence()
    for field in ("reference_revoked","private_route_denied","scope_unchanged","synthetic_route_exact"):
        assert not runner.evaluate({**report,field:False})
    assert not runner.evaluate({**report,"probe_calls_started":3})
    assert not runner.evaluate({**report,"budget_reservation_count":1})
    assert not runner.evaluate({**report,"probes":report["probes"][:1]})
    report["dispatches"][1]["events"][1]["outbox_recorded"]=False
    assert not runner.evaluate(report)
