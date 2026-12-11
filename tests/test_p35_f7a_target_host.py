"""Driver-free F7a threshold, provenance and safety regression tests."""
from contextlib import ExitStack
from copy import deepcopy
import json
from pathlib import Path
import sys
import types

import pytest

from scripts import p35_f7a_target_host as runner


def inputs():
    p={"schema":"p35-f7a-protocol-v1","checkout_sha":"a"*40,"hardware_sha256":"d"*64,
       "model":"fixture:7b","model_digest":"b"*64,"pairs":20,
       "min_overlap_pairs":18,"min_cognitive_commits":10,"device_mode":"CPU_ONLY",
       "limits":{key:500 for key in runner.LIMITS}}
    p["limits"]["device_memory_used_peak_mib"]=None
    p["limits"]["host_ram_used_peak_mib"]=8000
    sample={"response_ms":100,"output_ready_ms":80,"runtime_tree_peak_rss_kib":128*1024,
            "runtime_tree_samples":5,"runtime_tree_min_processes":2,"runtime_tree_max_processes":2,
            "runtime_tree_read_errors":0}
    live={"schema":"p35-f7-live-v1","evidence_kind":"OPERATOR_RUN","checkout_sha":p["checkout_sha"],
          "model":p["model"],"passed":True,"pairs_requested":20,"gates":dict.fromkeys(runner.GATES,"PASS"),
          "samples":[{"minimal":deepcopy(sample),"collected":{**sample,"response_ms":120}} for _ in range(20)]}
    pair={"baseline":{"completed":True,"response_ms":100},"treatment":{"completed":True,"response_ms":140},
          "http_overlap_ms":30,"background":{"completed":True,"owner_result":"COMMITTED",
                   "operation_status":"COMPLETED","schedule_to_claim_ms":5}}
    contention={"tested_checkout_sha":p["checkout_sha"],"model_mode":"OLLAMA","model":p["model"],
                "environment":{"model_digest":p["model_digest"]},"contract_passed":True,
                "pairs_requested_per_workload":20,"approach_pairs":[{} for _ in range(20)],
                "contention_pairs":[deepcopy(pair) for _ in range(20)]}
    host={"samples":100,"read_errors":0,"ram_used_peak_mib":4000,"gpu_samples":0,
          "gpu_read_errors":0,"device_memory_used_peak_mib":None}
    return p,live,contention,host


def result(p,live,contention,host,**kwargs):
    return runner.evaluate(p,live,contention,host,**{"returncodes":[0,0],"identity_matches":True,**kwargs})


def test_operator_protocol_and_nearest_rank():
    p,live,contention,host=inputs()
    assert runner.protocol(p)==p
    assert runner.rank(list(range(1,21)),.95)==19
    r=result(p,live,contention,host)
    assert r["bounded_metrics_status"]=="PASS" and r["full_phase_acceptance"] is False
    assert r["checks"]["diagnostic_delta_p95_ms"]["observed"]==20
    assert r["checks"]["runtime_tree_peak_rss_mib"]["observed"]==128
    assert "device_memory_used_peak_mib" not in r["checks"]
    assert r["checks"]["cognitive_schedule_to_claim_p95_ms"]["observed"]==5
    assert r["overlap_pairs"]==20


@pytest.mark.parametrize("key,value",[("pairs",2),("pairs",True),("min_overlap_pairs",0),
    ("min_cognitive_commits",21),("checkout_sha","wrong"),("hardware_sha256",None),
    ("model","bad model"),("model_digest","wrong"),("device_mode","AMD")])
def test_protocol_rejects_incomplete_or_unapproved_fields(key,value):
    p,*_=inputs()
    p[key]=value
    with pytest.raises(runner.Rejected):
        runner.protocol(p)


@pytest.mark.parametrize("value",[None,True,float("nan"),float("inf"),-1,0])
def test_required_latency_threshold_is_not_inferred(value):
    p,*_=inputs()
    p["limits"]["response_p95_ms"]=value
    with pytest.raises(runner.Rejected):
        runner.protocol(p)


def test_template_deliberately_unapproved_and_duplicate_json_rejected():
    with pytest.raises(runner.Rejected):
        runner.protocol(runner.read_json(runner.ROOT/"docs/p35-f7a-protocol-template.json"))
    with pytest.raises(runner.Rejected):
        runner.parse_json(b'{"x":1,"x":2}')
    with pytest.raises(runner.Rejected):
        runner.parse_json(b'{"x":NaN}')


def test_evaluate_recomputes_percentiles_and_exceeded_limits():
    p,live,contention,host=inputs()
    p["limits"]["response_p95_ms"]=130
    p["limits"]["response_p50_ms"]=100
    live["summaries"]={"collected":{"response_ms":{"p95":1}}}
    # Two slow samples must affect nearest-rank p95 of twenty.
    for pair in live["samples"][-2:]:
        pair["collected"]["response_ms"]=160
    r=result(p,live,contention,host)
    assert r["checks"]["response_p95_ms"]=={"status":"FAIL","observed":160,"limit":130}
    assert r["bounded_metrics_status"]=="FAIL"


def test_missing_and_invalid_metrics_block_without_zero_imputation():
    p,live,contention,host=inputs()
    del live["samples"][0]["minimal"]["output_ready_ms"]
    live["samples"][1]["collected"]["runtime_tree_read_errors"]=1
    r=result(p,live,contention,host)
    assert r["bounded_metrics_status"]=="BLOCKED"
    assert r["checks"]["output_ready_p95_ms"]["observed"] is None
    assert r["checks"]["runtime_memory_coverage"]["status"]=="BLOCKED"
    assert r["checks"]["runtime_tree_peak_rss_mib"]["status"]=="BLOCKED"


def test_overlap_denominator_and_valid_cognitive_commit_are_required():
    p,live,contention,host=inputs()
    for pair in contention["contention_pairs"][:3]:
        pair["http_overlap_ms"]=0
    for pair in contention["contention_pairs"][3:14]:
        pair["background"]["owner_result"]="MODEL_REJECTED"
        pair["background"]["completed"]=False
    r=result(p,live,contention,host)
    assert r["overlap_pairs"]==17
    assert r["overlap_cognitive_commits"]==6
    assert r["checks"]["http_overlap"]["status"]=="FAIL"
    assert r["checks"]["cognitive_commits_during_overlap"]["status"]=="FAIL"


@pytest.mark.parametrize("fault",["ci","sha","model_digest","identity","exit","incomplete"])
def test_provenance_execution_and_denominator_cannot_be_waived(fault):
    p,live,contention,host=inputs()
    kw={}
    if fault=="ci":
        live["evidence_kind"]="CI"
    elif fault=="sha":
        live["checkout_sha"]="0"*40
    elif fault=="model_digest":
        contention["environment"]["model_digest"]="e"*64
    elif fault=="identity":
        kw["identity_matches"]=False
    elif fault=="exit":
        kw["returncodes"]=[0,1]
    else:
        live["samples"].pop()
    assert result(p,live,contention,host,**kw)["bounded_metrics_status"]=="FAIL"


def test_nvidia_required_evidence_and_peak_limit():
    p,live,contention,host=inputs()
    p["device_mode"]="NVIDIA"
    p["limits"]["device_memory_used_peak_mib"]=1024
    assert result(p,live,contention,host)["bounded_metrics_status"]=="BLOCKED"
    host.update(gpu_samples=20,device_memory_used_peak_mib=2048)
    r=result(p,live,contention,host)
    assert r["checks"]["device_sampling"]["status"]=="PASS"
    assert r["checks"]["device_memory_used_peak_mib"]["status"]=="FAIL"


def test_safe_env_strips_ambient_credentials_and_test_overrides(monkeypatch):
    for key in ("PERSONA_APPLICATION_DSN","OPENAI_API_KEY","P35_F7_DB","P35_F7A_DEPLOY_DB",
                "P2F34_REPORT","PGHOSTADDR","PYTEST_ADDOPTS","TEST_DATABASE_URL","HTTP_PROXY"):
        monkeypatch.setenv(key,"private-fixture")
        assert key not in runner.safe_env()


@pytest.mark.parametrize("params",[
    {"dbname":"production","host":"127.0.0.1"},
    {"dbname":"phase35_f7_deploy_test","host":"remote.example"},
    {"dbname":"phase35_f7_deploy_test","host":"127.0.0.1","hostaddr":"192.0.2.1"},
    {"dbname":"phase35_f7_deploy_test","host":"/tmp,/other"},
    {"dbname":"phase35_f7_deploy_test","host":"127.0.0.1","service":"unknown"},
    {"dbname":"phase35_f7_deploy_test","host":"127.0.0.1","options":"-c search_path=other"},
])
def test_disallowed_dsn_fails_before_driver_connect(monkeypatch,params):
    driver=types.ModuleType("psycopg")
    conninfo=types.ModuleType("psycopg.conninfo")
    conninfo.conninfo_to_dict=lambda _:params
    driver.connect=lambda *a,**k:pytest.fail("unexpected database connection")
    monkeypatch.setitem(sys.modules,"psycopg",driver)
    monkeypatch.setitem(sys.modules,"psycopg.conninfo",conninfo)
    with ExitStack() as stack,pytest.raises(runner.Rejected):
        runner.check_database(stack,"private-fixture","phase35_f7_deploy_")


def test_wrong_hash_refuses_before_inventory_or_database(tmp_path,monkeypatch):
    p,*_=inputs()
    path=tmp_path/"protocol.json"
    path.write_text(json.dumps(p))
    monkeypatch.delenv("GITHUB_ACTIONS",raising=False)
    monkeypatch.setattr(runner,"inventory",lambda _:pytest.fail("unexpected inventory"))
    assert runner.main(["run","--protocol",str(path),"--approve-sha256","0"*64,
                        "--out-dir",str(tmp_path/"out")])==2
    assert not (tmp_path/"out").exists()


def test_exclusive_evidence_creation(tmp_path):
    path=tmp_path/"report.json"
    runner.save(path,{"observed":1})
    with pytest.raises(FileExistsError):
        runner.save(path,{"observed":2})
    assert runner.read_json(path)=={"observed":1}
    assert path.stat().st_mode&0o077==0


def test_runner_freezes_protocol_and_passes_only_isolated_test_configuration(tmp_path,monkeypatch):
    p,live,contention,host=inputs()
    raw=json.dumps(p,indent=2).encode()+b"\n"
    path=tmp_path/"protocol.json"
    path.write_bytes(raw)
    monkeypatch.delenv("GITHUB_ACTIONS",raising=False)
    monkeypatch.setenv("P35_F7A_DEPLOY_DB","private-deployment-fixture")
    monkeypatch.setenv("P35_F7A_CONTENTION_DB","private-contention-fixture")
    identity={"clean_checkout":True,"checkout_sha":p["checkout_sha"],
        "hardware_sha256":p["hardware_sha256"],"model":{"model_digest":p["model_digest"]},
        "migration_sha256":"e"*64,"kernel":"fixture","python":"fixture","nvidia_devices":None}
    monkeypatch.setattr(runner,"inventory",lambda _:identity.copy())
    checks=[]
    def db(stack,dsn,prefix):
        checks.append((dsn,prefix))
        return "16"
    monkeypatch.setattr(runner,"check_database",db)
    driver=types.ModuleType("psycopg")
    conninfo=types.ModuleType("psycopg.conninfo")
    conninfo.conninfo_to_dict=lambda value:{"dbname":value}
    monkeypatch.setitem(sys.modules,"psycopg",driver)
    monkeypatch.setitem(sys.modules,"psycopg.conninfo",conninfo)
    class Samples:
        def __init__(self,nvidia):
            assert not nvidia
            self.result=host
        def __enter__(self):
            return self
        def __exit__(self,*_):
            pass
    monkeypatch.setattr(runner,"HostSamples",Samples)
    calls=[]
    def child(test,env):
        calls.append((test,env))
        if "P35_F7_REPORT" in env:
            assert env["P35_F7_TREE_SAMPLE"]=="1"
            assert "TEST_DATABASE_URL" not in env
            runner.save(Path(env["P35_F7_REPORT"]),live)
        else:
            assert "P35_F7_DB" not in env
            runner.save(Path(env["P2F34_REPORT"]),contention)
        return 0
    monkeypatch.setattr(runner,"run_child",child)
    out=tmp_path/"target"
    argv=["run","--protocol",str(path),"--approve-sha256",runner.digest(raw),"--out-dir",str(out)]
    assert runner.main(argv)==0
    assert checks==[("private-deployment-fixture","phase35_f7_deploy_"),
                    ("private-contention-fixture","phase35_f7a_contention_")]
    assert len(calls)==2
    assert calls[0][1]["P35_F7_DB"]=="private-deployment-fixture"
    assert calls[1][1]["TEST_DATABASE_URL"]=="private-contention-fixture"
    assert (out/"approved-protocol.json").read_bytes()==raw
    report=runner.read_json(out/"target-report.json")
    assert report["bounded_metrics_status"]=="PASS" and not report["full_phase_acceptance"]
    assert report["protocol_sha256"]==runner.digest(raw)
    assert "private-deployment-fixture" not in json.dumps(report)
    assert "private-contention-fixture" not in json.dumps(report)
    assert runner.main(argv)==2
    assert len(calls)==2

