"""F7a operator-only target-host evidence runner (Linux, loopback Ollama/Postgres).

No production service changes, database creation/deletion, credential capture,
provider loading policy changes or formal Phase 3.5 acceptance decisions.
"""
import argparse
from contextlib import ExitStack
import csv
import hashlib
import http.client
import json
import math
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
import threading
import time

ROOT=Path(__file__).resolve().parents[1]
HEX64=re.compile(r"^[0-9a-f]{64}$")
SHA=re.compile(r"^[0-9a-f]{40}$")
MODEL=re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$")
GATES={"launcher","authority_admin","real_model_and_restart","consent_and_cancellation",
       "worker_recovery","paired_observation","budget_and_lifecycle","shutdown","cleanup"}
LIMITS=("response_p50_ms","response_p95_ms","output_ready_p95_ms",
        "diagnostic_delta_p95_ms","loaded_response_p95_ms","contention_delta_p95_ms",
        "cognitive_schedule_to_claim_p95_ms","runtime_tree_peak_rss_mib",
        "host_ram_used_peak_mib","device_memory_used_peak_mib")


class Rejected(ValueError):
    """Fixed safe validation error; never render raw driver/provider errors."""


def finite(value):
    return type(value) in (int,float) and math.isfinite(value)


def parse_json(raw):
    if len(raw)>8*1024*1024:
        raise Rejected("Evidence or protocol exceeds size bound.")
    def pairs(items):
        result={}
        for key,value in items:
            if key in result:
                raise Rejected("Duplicate JSON field.")
            result[key]=value
        return result
    def nonfinite(_):
        raise Rejected("Non-finite JSON.")
    return json.loads(raw,object_pairs_hook=pairs,parse_constant=nonfinite)


def read_bytes(path):
    with path.open("rb") as source:
        raw=source.read(8*1024*1024+1)
    if len(raw)>8*1024*1024:
        raise Rejected("Evidence or protocol exceeds size bound.")
    return raw


def read_json(path):
    return parse_json(read_bytes(path))


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def protocol(value):
    fields={"schema","checkout_sha","hardware_sha256","model","model_digest","pairs","min_overlap_pairs",
            "min_cognitive_commits","device_mode","limits"}
    if type(value) is not dict or set(value)!=fields or value["schema"]!="p35-f7a-protocol-v1":
        raise Rejected("Protocol fields/schema do not match.")
    for key,pattern in (("checkout_sha",SHA),("hardware_sha256",HEX64),("model",MODEL),("model_digest",HEX64)):
        if not isinstance(value[key],str) or not pattern.fullmatch(value[key]):
            raise Rejected("Set exact checkout, hardware fingerprint, installed model and model digest.")
    n=value["pairs"]
    # F7 supports at most 20 pairs; smaller CI smoke runs are not target runs.
    if type(n) is not int or n!=20:
        raise Rejected("Target protocol requires 20 pairs in both harnesses.")
    for key in ("min_overlap_pairs","min_cognitive_commits"):
        if type(value[key]) is not int or not 1<=value[key]<=n:
            raise Rejected("Approve positive minimum overlap and cognitive commit counts.")
    if value["device_mode"] not in ("CPU_ONLY","NVIDIA"):
        raise Rejected("Declare CPU-only deployment or NVIDIA device measurement.")
    limits=value["limits"]
    if type(limits) is not dict or set(limits)!=set(LIMITS):
        raise Rejected("Provide all named measurement limits.")
    for key,number in limits.items():
        if key=="device_memory_used_peak_mib" and value["device_mode"]=="CPU_ONLY":
            if number is not None:
                raise Rejected("CPU-only device limit must be null (not zero).")
        elif not finite(number) or number<0 or (number==0 and "delta" not in key):
            raise Rejected("Every applicable limit must be an explicit finite nonnegative number.")
    if limits["response_p50_ms"]>limits["response_p95_ms"]:
        raise Rejected("Response p50 limit exceeds p95 limit.")
    return value


def rank(values,q):
    if not values or not all(finite(v) for v in values):
        return None
    return sorted(values)[math.ceil(q*len(values))-1]


def nonnegative(value):
    return finite(value) and value>=0


def strict_metric(rows,key,q=0.95):
    values=[row.get(key) for row in rows]
    return rank(values,q) if all(nonnegative(v) for v in values) else None


def evaluate(p,live,contention,host,*,returncodes,identity_matches):
    """Recompute bounded gates from raw samples, not reported summaries."""
    p=protocol(p)
    n=p["pairs"]
    checks={}
    def check(name,passed,observed=None,limit=None):
        checks[name]={"status":"BLOCKED" if passed is None else "PASS" if passed else "FAIL",
                      "observed":observed,"limit":limit}
    check("execution",returncodes==[0,0],returncodes,[0,0])
    check("checkout_and_model",identity_matches is True and
          live.get("schema")=="p35-f7-live-v1" and live.get("evidence_kind")=="OPERATOR_RUN" and
          live.get("checkout_sha")==contention.get("tested_checkout_sha")==p["checkout_sha"] and
          live.get("model")==contention.get("model")==p["model"] and
          contention.get("model_mode")=="OLLAMA" and
          contention.get("environment",{}).get("model_digest")==p["model_digest"])
    gates=live.get("gates",{})
    check("deployment",live.get("passed") is True and set(gates)==GATES and
          all(v=="PASS" for v in gates.values()) and contention.get("contract_passed") is True)
    pairs=live.get("samples",[])
    c_pairs=contention.get("contention_pairs",[])
    count_ok=(len(pairs)==len(c_pairs)==n and live.get("pairs_requested")==n and
              contention.get("pairs_requested_per_workload")==n and
              len(contention.get("approach_pairs",[]))==n)
    check("sample_count",count_ok,{"deployment":len(pairs),"contention":len(c_pairs)},n)
    minimal=[a.get("minimal",{}) for a in pairs]
    collected=[a.get("collected",{}) for a in pairs]
    all_live=minimal+collected
    overlap=[a for a in c_pairs if finite(a.get("http_overlap_ms")) and a["http_overlap_ms"]>0
             and a.get("baseline",{}).get("completed") is True
             and a.get("treatment",{}).get("completed") is True]
    commits=sum(a.get("background",{}).get("completed") is True and
                a.get("background",{}).get("owner_result")=="COMMITTED" and
                a.get("background",{}).get("operation_status")=="COMPLETED" for a in overlap)
    check("foreground_completion",len(c_pairs)==n and all(
        a.get(side,{}).get("completed") is True for a in c_pairs for side in ("baseline","treatment")))
    check("http_overlap",len(overlap)>=p["min_overlap_pairs"],len(overlap),p["min_overlap_pairs"])
    check("cognitive_commits_during_overlap",commits>=p["min_cognitive_commits"],
          commits,p["min_cognitive_commits"])
    memory_complete=bool(all_live) and all(
        type(row.get("runtime_tree_samples")) is int and row["runtime_tree_samples"]>=2 and
        type(row.get("runtime_tree_min_processes")) is int and row["runtime_tree_min_processes"]>=2 and
        row.get("runtime_tree_read_errors")==0 for row in all_live)
    check("runtime_memory_coverage",True if memory_complete else None)
    def max_of(values):
        return max(values) if values and all(nonnegative(v) for v in values) else None
    def delta(rows,a,b,key):
        values=[]
        for row in rows:
            x,y=row.get(a,{}).get(key),row.get(b,{}).get(key)
            if not nonnegative(x) or not nonnegative(y):
                return None
            values.append(y-x)
        return rank(values,.95)
    peak=max_of([row.get("runtime_tree_peak_rss_kib") for row in all_live]) if memory_complete else None
    observed={
        "response_p50_ms":max_of([strict_metric(minimal,"response_ms",.50),strict_metric(collected,"response_ms",.50)]),
        "response_p95_ms":max_of([strict_metric(minimal,"response_ms"),strict_metric(collected,"response_ms")]),
        "output_ready_p95_ms":max_of([strict_metric(minimal,"output_ready_ms"),strict_metric(collected,"output_ready_ms")]),
        "diagnostic_delta_p95_ms":delta(pairs,"minimal","collected","response_ms"),
        "loaded_response_p95_ms":strict_metric([a["treatment"] for a in overlap],"response_ms"),
        "contention_delta_p95_ms":delta(overlap,"baseline","treatment","response_ms"),
        "cognitive_schedule_to_claim_p95_ms":strict_metric([a.get("background",{}) for a in c_pairs],"schedule_to_claim_ms"),
        "runtime_tree_peak_rss_mib":peak/1024 if peak is not None else None,
        "host_ram_used_peak_mib":host.get("ram_used_peak_mib"),
        "device_memory_used_peak_mib":host.get("device_memory_used_peak_mib"),
    }
    check("host_sampling",True if host.get("samples",0)>=2 and host.get("read_errors")==0 else None)
    if p["device_mode"]=="NVIDIA":
        check("device_sampling",True if host.get("gpu_samples",0)>=2 and host.get("gpu_read_errors")==0 else None)
    for name,value in observed.items():
        limit=p["limits"][name]
        if limit is None:
            continue  # explicit CPU-only declaration, no fabricated device metric
        valid=finite(value) if "delta" in name else nonnegative(value)
        check(name,None if not valid else value<=limit,value if valid else None,limit)
    statuses={v["status"] for v in checks.values()}
    return {"bounded_metrics_status":"FAIL" if "FAIL" in statuses else "BLOCKED" if "BLOCKED" in statuses else "PASS",
            "checks":checks,"overlap_pairs":len(overlap),"overlap_cognitive_commits":commits,
            "full_phase_acceptance":False,
            "open_evidence":["full tracing-off/on comparison","model queue delay (no actual queue timestamp)",
                "device-attributed concurrent compute and representative registered P0/P1/P2 contention",
                "manual target-host GUI and deployment review","cloud-live decision and other F7 residuals"]}


def local_get(path):
    conn=http.client.HTTPConnection("127.0.0.1",11434,timeout=5)
    try:
        conn.request("GET",path)
        resp=conn.getresponse()
        data=resp.read(1024*1024+1)
        if resp.status!=200 or len(data)>1024*1024:
            raise Rejected("Local Ollama inventory unavailable.")
        return json.loads(data)
    finally:
        conn.close()


def model_identity(model):
    if not isinstance(model,str) or not MODEL.fullmatch(model):
        raise Rejected("Invalid installed model name.")
    models=local_get("/api/tags")["models"]
    # The existing contention harness resolves exact installed names.
    rows=[row for row in models if row.get("name")==model]
    if len(rows)!=1 or not HEX64.fullmatch(rows[0].get("digest","")):
        raise Rejected("Installed model alias is missing or ambiguous.")
    return {"model":model,"resolved_model":rows[0]["name"],"model_digest":rows[0]["digest"],
            "model_size_bytes":rows[0].get("size"),"ollama_version":local_get("/api/version").get("version")}


def git_identity():
    sha=subprocess.check_output(["git","rev-parse","HEAD"],cwd=ROOT,text=True).strip()
    clean=not subprocess.check_output(["git","status","--porcelain"],cwd=ROOT,text=True).strip()
    return sha,clean


def ram():
    fields={}
    for line in Path("/proc/meminfo").read_text().splitlines():
        key,_,value=line.partition(":")
        if key in ("MemTotal","MemAvailable"):
            fields[key]=int(value.split()[0])/1024
    return fields["MemTotal"],fields["MemTotal"]-fields["MemAvailable"]


def gpus():
    try:
        rows=subprocess.check_output(["nvidia-smi","--query-gpu=name,memory.total,memory.used,utilization.gpu",
            "--format=csv,noheader,nounits"],text=True,timeout=4,stderr=subprocess.DEVNULL)
        result=[]
        for name,total,used,util in csv.reader(rows.splitlines()):
            total,used,util=map(float,(total,used,util))
            if not all(finite(v) and v>=0 for v in (total,used,util)):
                return None
            result.append({"name":name.strip()[:128],"total_mib":total,"used_mib":used,"utilization_pct":util})
        return result or None
    except (OSError,ValueError,subprocess.SubprocessError):
        return None


def inventory(model):
    sha,clean=git_identity()
    cpu=next((line.partition(":")[2].strip()[:160] for line in Path("/proc/cpuinfo").read_text().splitlines()
              if line.startswith("model name")),"NOT_RECORDED")
    total,_=ram()
    gpu_rows=gpus()
    hardware={"machine":platform.machine(),"cpu_model":cpu,"logical_cpus":os.cpu_count(),
              "available_cpus":len(os.sched_getaffinity(0)),"ram_total_mib":total,
              "nvidia_devices":[{"name":row["name"],"total_mib":row["total_mib"]}
                                for row in gpu_rows] if gpu_rows else None}
    # Configuration fingerprint, not a unique machine ID or attestation.
    fingerprint=digest(json.dumps(hardware,sort_keys=True,separators=(",",":")).encode())
    return {"checkout_sha":sha,"clean_checkout":clean,"model":model_identity(model),
            **hardware,"hardware_sha256":fingerprint,"kernel":platform.release(),
            "python":platform.python_version(),
            "migration_sha256":digest(b"".join(p.read_bytes() for p in sorted((ROOT/"migrations").glob("*.sql"))))}


class HostSamples:
    """Whole-host sampled RAM/NVIDIA device metrics, not workload attribution."""
    def __init__(self,nvidia):
        self.nvidia=nvidia
        self.stop=threading.Event()
        self.result={"samples":0,"read_errors":0,"ram_used_peak_mib":None,
                     "gpu_samples":0,"gpu_read_errors":0,"device_memory_used_peak_mib":None,
                     "device_utilization_peak_pct":None,"nominal_delay_between_reads_seconds":1}
    def once(self):
        r=self.result
        try:
            _,used=ram()
            r["samples"]+=1
            r["ram_used_peak_mib"]=max(used,r["ram_used_peak_mib"] or 0)
        except (OSError,ValueError,KeyError):
            r["read_errors"]+=1
        if self.nvidia:
            rows=gpus()
            if rows is None:
                r["gpu_read_errors"]+=1
            else:
                r["gpu_samples"]+=1
                r["device_memory_used_peak_mib"]=max(r["device_memory_used_peak_mib"] or 0,
                                                       max(row["used_mib"] for row in rows))
                r["device_utilization_peak_pct"]=max(r["device_utilization_peak_pct"] or 0,
                                                      max(row["utilization_pct"] for row in rows))
    def loop(self):
        while not self.stop.is_set():
            self.once()
            self.stop.wait(1)
    def __enter__(self):
        self.thread=threading.Thread(target=self.loop,daemon=True)
        self.thread.start()
        return self
    def __exit__(self,*_):
        self.stop.set()
        self.thread.join()
        self.once()


def safe_env():
    return {k:v for k,v in os.environ.items()
            if not k.startswith(("PERSONA_","OPENAI_","OLLAMA_","P35_F7_","P35_F7A_","P2F34_",
                                 "ACCEPTANCE_","PG","PYTEST_"))
            and k not in ("TEST_DATABASE_URL","HTTP_PROXY","HTTPS_PROXY","ALL_PROXY",
                          "http_proxy","https_proxy","all_proxy","PYTHONPATH","PYTHONHOME")}


def check_database(stack,dsn,prefix):
    """Operator supplies two new local databases. Hold a cooperative run lock."""
    import psycopg
    from psycopg.conninfo import conninfo_to_dict
    if not dsn:
        raise Rejected("Supply both disposable database DSNs privately.")
    params=conninfo_to_dict(dsn)
    host=params.get("host","")
    name=params.get("dbname","")
    port=params.get("port","5432")
    if (not name.startswith(prefix) or not re.fullmatch(r"[a-z0-9_]{1,63}",name) or
        any(key in params for key in ("service","hostaddr","options")) or "," in host or
        not re.fullmatch(r"[0-9]{1,5}",port) or not 1<=int(port)<=65535 or
        host not in ("127.0.0.1","::1") and not host.startswith("/")):
        raise Rejected("Use explicit loopback or Unix-socket DSN and a dedicated named database.")
    # Reject ambient libpq settings before opening any connection; the
    # subprocess also strips them. All connection settings are explicit.
    if any(key.startswith("PG") for key in os.environ):
        raise Rejected("Unset ambient PG variables; supply explicit private DSNs.")
    conn=stack.enter_context(psycopg.connect(dsn,autocommit=True,connect_timeout=3,
        options="-c statement_timeout=5000 -c lock_timeout=1000"))
    actual,address,schema=conn.execute("SELECT current_database(),host(inet_server_addr()),current_schema()").fetchone()
    if actual!=name or schema!="public" or (address is not None and address not in ("127.0.0.1","::1")):
        raise Rejected("Database identity does not match local disposable scope.")
    if not conn.execute("SELECT pg_try_advisory_lock(730051,7)").fetchone()[0]:
        raise Rejected("Another F7a runner holds this database.")
    if conn.execute("""SELECT
        EXISTS(SELECT 1 FROM pg_namespace WHERE nspname NOT IN ('pg_catalog','information_schema','public')
               AND nspname NOT LIKE 'pg_toast%' AND nspname NOT LIKE 'pg_temp_%')
        OR EXISTS(SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
                  WHERE n.nspname='public')
        OR EXISTS(SELECT 1 FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
                  WHERE n.nspname='public')
        OR EXISTS(SELECT 1 FROM pg_type t JOIN pg_namespace n ON n.oid=t.typnamespace
                  WHERE n.nspname='public')
        OR EXISTS(SELECT 1 FROM pg_extension WHERE extname<>'plpgsql')""").fetchone()[0]:
        raise Rejected("Database is not empty. Refusing migration or test execution.")
    return conn.execute("SHOW server_version").fetchone()[0]


def save(path,value):
    with os.fdopen(os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600),"w") as out:
        json.dump(value,out,sort_keys=True,indent=2,allow_nan=False)
        out.write("\n")


def run_child(test,env):
    # No raw traceback/DSN/secret-bearing pytest output in evidence artifacts.
    # No timeout kill of a detached runtime; existing harness owns cleanup.
    return subprocess.run([sys.executable,"-m","pytest","-q",test],cwd=ROOT,
                          env={**safe_env(),"PYTEST_DISABLE_PLUGIN_AUTOLOAD":"1",**env},
                          stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,check=False).returncode


def run(args):
    if os.environ.get("GITHUB_ACTIONS")=="true":
        raise Rejected("Hosted CI is not a target-host operator run.")
    raw=read_bytes(args.protocol)
    p=protocol(parse_json(raw))
    approved=digest(raw)
    if approved!=args.approve_sha256:
        raise Rejected("Approval hash differs from the exact protocol bytes.")
    before=inventory(p["model"])
    if (not before["clean_checkout"] or before["checkout_sha"]!=p["checkout_sha"] or
        before["model"]["model_digest"]!=p["model_digest"] or
        before["hardware_sha256"]!=p["hardware_sha256"]):
        raise Rejected("Checkout/model/hardware differs from approved protocol.")
    if p["device_mode"]=="NVIDIA" and not before["nvidia_devices"]:
        raise Rejected("Approved NVIDIA sampling unavailable.")
    out=args.out_dir
    if not out.is_absolute() or out.resolve().is_relative_to(ROOT.resolve()):
        raise Rejected("Use a new absolute output directory outside the repository.")
    # Only new private evidence directories; never overwrite existing files.
    out.mkdir(mode=0o700,parents=False,exist_ok=False)
    with os.fdopen(os.open(out/"approved-protocol.json",os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600),"wb") as saved:
        saved.write(raw)  # Preserve the exact bytes covered by the approval hash.
    report={"schema":"p35-f7a-target-v1","protocol_sha256":approved,"before":before,
            "returncodes":[],"full_phase_acceptance":False,"bounded_metrics_status":"BLOCKED"}
    stage="database_preflight"
    sampler=None
    try:
        dsn=os.environ.get("P35_F7A_DEPLOY_DB")
        contention_dsn=os.environ.get("P35_F7A_CONTENTION_DB")
        with ExitStack() as stack:
            report["postgres_versions"]=[
                check_database(stack,dsn,"phase35_f7_deploy_"),
                check_database(stack,contention_dsn,"phase35_f7a_contention_")]
            # Independent disposable databases; never apply two migration runs to one DB.
            from psycopg.conninfo import conninfo_to_dict
            if conninfo_to_dict(dsn)["dbname"]==conninfo_to_dict(contention_dsn)["dbname"]:
                raise Rejected("Deployment and contention databases must be distinct.")
            live_path=out/"deployment.json"
            cont_path=out/"contention.json"
            with HostSamples(p["device_mode"]=="NVIDIA") as sampler:
                stage="deployment"
                print("Running isolated deployment scenario.",flush=True)
                report["returncodes"].append(run_child("tests/test_p35_f7_live_deployment.py",{
                    "P35_F7_RUN":"1","P35_F7_DB":dsn,"P35_F7_MODEL":p["model"],
                    "P35_F7_PAIRS":str(p["pairs"]),"P35_F7_TREE_SAMPLE":"1","P35_F7_REPORT":str(live_path)}))
                if report["returncodes"][-1]!=0:
                    raise Rejected("Deployment check failed; inspect bounded stage report and runtime ownership.")
                stage="contention"
                print("Running paired live contention scenario.",flush=True)
                report["returncodes"].append(run_child(
                    "tests/test_p2f34_performance_contention.py::test_paired_performance_and_contention",{
                    "TEST_DATABASE_URL":contention_dsn,"P2F34_REPORT":str(cont_path),
                    "P2F34_MODEL":p["model"],"P2F34_PAIRS":str(p["pairs"]),
                    "ACCEPTANCE_OLLAMA_URL":"http://127.0.0.1:11434"}))
            report["host_samples"]=sampler.result
            stage="evidence_review"
            after=inventory(p["model"])
            report["after"]=after
            matches=(after["clean_checkout"] and after["checkout_sha"]==before["checkout_sha"] and
                     after["model"]==before["model"] and after["migration_sha256"]==before["migration_sha256"] and
                     after["hardware_sha256"]==before["hardware_sha256"] and
                     after["kernel"]==before["kernel"] and after["python"]==before["python"])
            report.update(evaluate(p,read_json(live_path),read_json(cont_path),sampler.result,
                returncodes=report["returncodes"],identity_matches=matches))
            if len(report["returncodes"])!=2 or any(report["returncodes"]):
                report["bounded_metrics_status"]="FAIL"
    except (Exception,KeyboardInterrupt):
        report["failed_stage"]=stage
        report["bounded_metrics_status"]="FAIL" if any(report["returncodes"]) else "BLOCKED"
        # No raw exception or DSN in console/report.
    finally:
        if sampler is not None:
            report["host_samples"]=sampler.result
        save(out/"target-report.json",report)
    print("Bounded target metrics: "+report["bounded_metrics_status"])
    if "failed_stage" in report:
        print("Incomplete stage: "+report["failed_stage"])
    return {"PASS":0,"FAIL":1,"BLOCKED":2}[report["bounded_metrics_status"]]


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest="action",required=True)
    inv=sub.add_parser("inventory")
    inv.add_argument("--model",required=True)
    plan=sub.add_parser("validate-protocol")
    plan.add_argument("protocol",type=Path)
    execute=sub.add_parser("run")
    execute.add_argument("--protocol",type=Path,required=True)
    execute.add_argument("--approve-sha256",required=True)
    execute.add_argument("--out-dir",type=Path,required=True)
    args=parser.parse_args(argv)
    try:
        if sys.platform!="linux":
            raise Rejected("Linux target host required.")
        if args.action=="inventory":
            print(json.dumps(inventory(args.model),indent=2,allow_nan=False))
            return 0
        if args.action=="validate-protocol":
            raw=read_bytes(args.protocol)
            p=protocol(parse_json(raw))
            print(json.dumps(p,indent=2))
            print("Approval SHA256: "+digest(raw))
            return 0
        return run(args)
    except Rejected as exc:
        print(str(exc),file=sys.stderr)
        return 2
    except (Exception,KeyboardInterrupt):
        print("Target validation unavailable; check local dependencies and private evidence path.",file=sys.stderr)
        return 2


if __name__=="__main__":
    raise SystemExit(main())
