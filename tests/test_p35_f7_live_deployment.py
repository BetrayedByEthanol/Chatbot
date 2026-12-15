"""Opt-in F7 isolated live deployment acceptance; never run on a live persona DB.

Actual local launcher, authenticated Unix socket, Ollama, PostgreSQL and
supervised text worker. All persona content is synthetic. No cloud requests.
"""
import json
import math
import os
from pathlib import Path
import platform
import subprocess
import sys
import tempfile
import threading
import time
from uuid import UUID,uuid4

import pytest

pytestmark=pytest.mark.skipif(os.environ.get("P35_F7_RUN")!="1",
    reason="explicit isolated F7 live deployment run required")
if os.environ.get("P35_F7_RUN")=="1":
    import psycopg  # Explicit live acceptance must not silently skip.
else:
    psycopg=pytest.importorskip("psycopg")

from persona_agent.local_transport import control,application_request,LocalUnavailable
from persona_agent.local_runtime import _lock,service_environment
from persona_agent.local_admin_core import Inspector,UserAdmin,ConfigurationAdmin,SessionIssuer
from persona_agent.model_registry_contracts import ProviderConfig,ModelProfile,RegistrySpec,RoutingPolicy
from persona_agent.budget_contracts import BudgetSpec,BudgetRule
from persona_agent.runtime import PermissionDenied
from persona_agent.tool_contracts import SLOW_TOOL,SlowTextToolCommand
from persona_agent.tool_gateway import respond_to_text_analysis
from test_phase1_conversation import seed,call,actor
from test_mvp07a_application import provision
from test_p35_f2a_developer_cli import credential
from test_p35_f1_inspection import snapshot
from test_p35_f6b_local_admin_integration import config_env,issuer_env
from test_p35_f5d_private_admin import saved_memory
from test_phase0_operations import pool,cmd,enqueue,operation
from test_p35_f3b_runtime_routing import dispatch_rows
from test_phase1_tools import incoming,configure_tool_pool

ROOT=Path(__file__).resolve().parents[1]


def wait_until(fn,timeout=35):
    deadline=time.monotonic()+timeout
    while time.monotonic()<deadline:
        value=fn()
        if value:
            return value
        time.sleep(.2)
    raise AssertionError("bounded acceptance wait expired")


@pytest.fixture
def isolated_db():
    # Deliberately do not use the shared dsn fixture: it automatically
    # applies migrations. Check an explicitly named empty database first.
    dsn=os.environ.get("P35_F7_DB")
    if not dsn:
        pytest.fail("P35_F7_DB must name a new disposable database")
    with psycopg.connect(dsn,autocommit=True,connect_timeout=3) as conn:
        database=conn.execute("SELECT current_database()").fetchone()[0]
        if not database.startswith("phase35_f7_"):
            pytest.fail("F7 requires a dedicated phase35_f7_* database")
        if conn.execute("""SELECT EXISTS(SELECT 1 FROM pg_class c JOIN pg_namespace n
            ON n.oid=c.relnamespace WHERE n.nspname NOT IN ('pg_catalog','information_schema')
            AND n.nspname NOT LIKE 'pg_toast%' AND n.nspname NOT LIKE 'pg_temp_%'
            AND c.relkind IN ('r','p','v','m','S','f'))""").fetchone()[0]:
            pytest.fail("F7 refuses a database containing existing relations")
        for migration in sorted((ROOT/"migrations").glob("*.sql")):
            with conn.transaction():
                conn.execute(migration.read_text())
    return dsn


def environment(dsn,uid,iid,*,diagnostics):
    # Minimal service environment, not arbitrary developer/provider overrides.
    env={k:v for k,v in os.environ.items() if not k.startswith(("PERSONA_","OPENAI_","OLLAMA_","P35_F7_","P2F34_"))
         and k not in ("TEST_DATABASE_URL","ACCEPTANCE_DATABASE_URL")}
    env.update(PERSONA_APPLICATION_DSN=dsn,PERSONA_MODEL_ROUTING="registry",
               PERSONA_LOCAL_WORKERS="text",PERSONA_DIAGNOSTIC_LEVEL="DEBUG" if diagnostics else "ERROR")
    if diagnostics:
        env.update(PERSONA_DIAGNOSTIC_COLLECTION_USER_ID=str(uid),
                   PERSONA_DIAGNOSTIC_COLLECTION_INSTANCE_ID=str(iid))
    return service_environment(env)


def command(directory,action,env,*,force=False):
    args=[sys.executable,"-m","persona_agent.local_runtime","--runtime-dir",str(directory),action]
    if force:
        args.append("--force")
    run=subprocess.run(args,env=env,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                       timeout=25,check=False)
    assert run.returncode==0, "local launcher command failed: "+action
    return json.loads(run.stdout) if action in ("doctor","status","start") else None


def ready(directory):
    try:
        status=control(directory,"status",timeout=.5)
        return status if status["state"]=="RUNNING" and status["workers"].get("text")=="PROCESS_ALIVE" else None
    except (OSError,LocalUnavailable):
        return None


def request(directory,cred,action,**fields):
    return application_request(directory,cred.token,{"action":action,**fields},timeout=190)


def runtime_pid(directory):
    # Obtain the actual runtime peer, never a PID read from an arbitrary file.
    import socket,struct
    from persona_agent.local_transport import same_uid,CONTROL_SOCKET
    with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as peer:
        peer.settimeout(.5)
        peer.connect(str(directory/CONTROL_SOCKET))
        if not same_uid(peer):
            raise AssertionError("unexpected runtime peer")
        pid,_,_=struct.unpack("3i",peer.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))
    return pid


def process_rss(pid):
    fields={}
    for line in Path(f"/proc/{pid}/status").read_text().splitlines():
        key,_,value=line.partition(":")
        if key in ("Uid","VmRSS"):
            fields[key]=int(value.split()[0])
    if fields.get("Uid")!=os.getuid() or "VmRSS" not in fields:
        raise ValueError("runtime process identity unavailable")
    return fields["VmRSS"]


def start_time(pid):
    # /proc stat field 22; comm can contain spaces and parentheses.
    return Path(f"/proc/{pid}/stat").read_text().rsplit(")",1)[1].split()[19]


def process_tree(pid,identity):
    """Sample summed RSS of same-UID runtime and its child process tree.

    Shared pages can be counted more than once. This is not PSS, exact peak,
    PostgreSQL, Ollama, device memory or a claim that every short-lived child
    was sampled. Fail a sample on identity changes or disappearing children.
    """
    if start_time(pid)!=identity:
        raise ValueError("runtime identity changed")
    pending=[pid]
    seen=set()
    total=0
    while pending:
        current=pending.pop()
        if current in seen or len(seen)>=128:
            raise ValueError("runtime process tree unavailable")
        seen.add(current)
        stamp=start_time(current)
        total+=process_rss(current)
        # Include children of all threads, not only the main task.
        children=set()
        for task in Path(f"/proc/{current}/task").iterdir():
            try:
                children.update(map(int,(task/"children").read_text().split()))
            except FileNotFoundError:
                # A finished application thread is normal. Its children, if
                # any, may have been reparented before this sampled snapshot.
                if task.exists():
                    raise
        if start_time(current)!=stamp:
            raise ValueError("runtime child identity changed")
        pending.extend(children-seen)
    if start_time(pid)!=identity:
        raise ValueError("runtime identity changed")
    return total,len(seen)


class TreeSamples:
    def __init__(self,directory):
        self.pid=runtime_pid(directory)
        self.identity=start_time(self.pid)
        self.stop=threading.Event()
        self.result={"runtime_tree_peak_rss_kib":None,"runtime_tree_samples":0,
                     "runtime_tree_max_processes":0,"runtime_tree_min_processes":None,
                     "runtime_tree_read_errors":0}
    def once(self):
        r=self.result
        try:
            rss,count=process_tree(self.pid,self.identity)
            r["runtime_tree_samples"]+=1
            r["runtime_tree_peak_rss_kib"]=max(rss,r["runtime_tree_peak_rss_kib"] or 0)
            r["runtime_tree_max_processes"]=max(count,r["runtime_tree_max_processes"])
            r["runtime_tree_min_processes"]=count if r["runtime_tree_min_processes"] is None else min(count,r["runtime_tree_min_processes"])
        except (OSError,ValueError,KeyError,IndexError):
            r["runtime_tree_read_errors"]+=1
    def loop(self):
        while not self.stop.wait(.1):
            self.once()
    def __enter__(self):
        self.once()
        self.thread=threading.Thread(target=self.loop,daemon=True)
        self.thread.start()
        return self
    def __exit__(self,*_):
        self.stop.set()
        self.thread.join()
        self.once()


def rss_kib(directory):
    return process_rss(runtime_pid(directory))


def sample(directory,dsn,uid,iid,meta):
    cred=provision(dsn,uid,iid)
    text="Reply with one short sentence about an oak tree."
    from contextlib import nullcontext
    # Default CI smoke is unchanged. Target mode samples both arms at 100ms.
    monitor=TreeSamples(directory) if os.environ.get("P35_F7_TREE_SAMPLE")=="1" else None
    with monitor if monitor is not None else nullcontext():
        t=time.monotonic()
        reply=request(directory,cred,"message",text=text,idempotency_key="f7-measure")
        elapsed=round((time.monotonic()-t)*1000,2)
    assert reply["type"]=="reply" and reply["delivery_status"]=="GENERATED"
    assert reply["text"].strip()
    assert request(directory,cred,"ack",response_id=reply["response_id"])["type"]=="ack"
    trace=meta.read("trace-turn",target=reply["turn_id"])
    row=trace["model_dispatches"]["records"][0]
    assert trace["turn"]["response_status"]=="DELIVERED"
    assert row["status"]=="SUCCEEDED" and row["owner_result_id"]==reply["response_id"]
    assert row["priority_class"]=="P0" and row["usage_version"]==1
    assert row["output_tokens_reported"] is not None and row["output_tokens_reported"]>0
    if text in repr(trace) or cred.token in repr(trace):
        pytest.fail("trace disclosure regression",pytrace=False)
    if monitor is not None:
        # The opt-in CI smoke verifies real process samples exist. Target
        # review independently checks read errors and coverage on every pair.
        assert monitor.result["runtime_tree_samples"]>=2
        assert monitor.result["runtime_tree_min_processes"]>=2
        assert monitor.result["runtime_tree_peak_rss_kib"]>0
    return {"response_ms":elapsed,"output_ready_ms":trace["turn"]["output_ready_ms"],
            "provider_ms":row["invocation_duration_ms"],"runtime_rss_kib":rss_kib(directory),
            "input_tokens":row["input_tokens_reported"],"output_tokens":row["output_tokens_reported"],
            **(monitor.result if monitor is not None else {})}


def stats(rows):
    result={}
    for key in ("response_ms","output_ready_ms","provider_ms","runtime_rss_kib","input_tokens","output_tokens"):
        values=sorted(r[key] for r in rows if r[key] is not None)
        result[key]={"n":len(values),"p50":values[math.ceil(.5*len(values))-1] if values else None,
                     "p95":values[math.ceil(.95*len(values))-1] if values else None}
    return result


def launch_claimant(dsn,op_id):
    # Real process claims one durable read-only operation and is then killed
    # by its direct parent. No SQL mutation of lease state, no external effect.
    code="""import os,time,psycopg
from persona_agent.operation_scheduler import claim_operation
from persona_agent.tool_contracts import SLOW_TOOL
with psycopg.connect(os.environ['F7_CLAIM_DSN'],autocommit=True) as conn:
    lease=claim_operation(conn,worker_id='f7-crash-fixture',capabilities=(SLOW_TOOL,),
                          operation_types=(SLOW_TOOL,),lease_seconds=5)
    assert lease is not None
    print(str(lease.operation_id),flush=True)
    time.sleep(60)
"""
    # Poll the durable claim rather than block on a pipe.
    child=subprocess.Popen([sys.executable,"-c",code],env={**environment(dsn,uuid4(),uuid4(),diagnostics=False),
        "F7_CLAIM_DSN":dsn},stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    try:
        def claimed():
            with psycopg.connect(dsn,autocommit=True) as conn:
                return conn.execute("""SELECT 1 FROM operations WHERE operation_id=%s AND
                    status='RUNNING' AND worker_id='f7-crash-fixture' AND attempt_count=1""",(op_id,)).fetchone()
        wait_until(claimed,timeout=10)
        child.kill()
        child.wait(timeout=5)
    finally:
        if child.poll() is None:
            child.kill()
            child.wait(timeout=5)


def write_report(path,report):
    # No raw messages, IDs, secrets, DSN, provider bodies or environment dumps.
    # Exclusive creation; never overwrite existing evidence.
    fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    with os.fdopen(fd,"w") as out:
        json.dump(report,out,sort_keys=True,indent=2,allow_nan=False)
        out.write("\n")


def test_f7_live_deployment(isolated_db):
    dsn=isolated_db
    path=Path(os.environ["P35_F7_REPORT"])
    assert path.is_absolute() and not path.exists()
    model=os.environ["P35_F7_MODEL"]
    pairs=int(os.environ.get("P35_F7_PAIRS","2"))
    assert 2<=pairs<=20
    uid,iid,other=seed(dsn,two=True)
    foreign,foreign_iid=seed(dsn)
    # Long target-host runs can exceed the normal one-hour fixture TTL.
    # Issue explicitly bounded, synthetic-scope credentials through the
    # existing trusted issuer; do not renew or extend a live user session.
    if os.environ.get("P35_F7_TREE_SAMPLE")=="1":
        fixture_issuer=SessionIssuer(issuer_env(dsn,uid,iid))
        a=fixture_issuer.issue_application(generation=1,ttl_seconds=86400)
        meta=Inspector(dsn,fixture_issuer.issue_inspection(principal_id=str(uuid4()),
            role="DEVELOPER",ttl_seconds=86400).token,iid)
    else:
        a=provision(dsn,uid,iid)
        meta=Inspector(dsn,credential(dsn,uid,iid).token,iid)
    foreign_cred=provision(dsn,foreign,foreign_iid)
    inactive=Inspector(dsn,credential(dsn,uid,other).token,other)
    config=ConfigurationAdmin(config_env(dsn,uid,iid))
    provider=ProviderConfig(provider_id=uuid4(),kind="OLLAMA",endpoint="http://127.0.0.1:11434",timeout_seconds=180)
    profile=ModelProfile(profile_id=uuid4(),provider_id=provider.provider_id,model=model,
                         capabilities=("TEXT",),allowed_workloads=("CONVERSATION",),
                         max_context_chars=48000,max_output_tokens=96)
    summary=ModelProfile(profile_id=uuid4(),provider_id=provider.provider_id,model=model,
                         capabilities=("TEXT",),allowed_workloads=("SHORT_SUMMARY",),
                         max_context_chars=48000,max_output_tokens=96)
    spec=RegistrySpec(providers=(provider,),profiles=(profile,summary),policies=(
        RoutingPolicy(workload="CONVERSATION",mode="FIXED",profile_ids=(profile.profile_id,)),
        RoutingPolicy(workload="SHORT_SUMMARY",mode="FIXED",profile_ids=(summary.profile_id,))))
    config.prepare("REPLACE_REGISTRY",spec.model_dump(mode="json"),0)
    registry=config.apply(confirmed=True)
    assert registry["owner_revision"]==1
    config.discard()
    budget=BudgetSpec(rules=(BudgetRule(scope="INSTANCE",target_id=iid,metric="REQUESTS",
        window_seconds=2678400,hard_limit=2*pairs+10,p0_reserved=1),))
    config.prepare("REPLACE_BUDGETS",budget.model_dump(mode="json"),0)
    assert config.apply(confirmed=True)["owner_revision"]==1
    config.discard()
    configure_tool_pool(dsn)
    report={"schema":"p35-f7-live-v1","evidence_kind":"CI" if os.environ.get("GITHUB_ACTIONS")=="true" else "OPERATOR_RUN",
        "checkout_sha":subprocess.check_output(["git","rev-parse","HEAD"],cwd=ROOT,text=True).strip(),
        "candidate_head":os.environ.get("P35_F7_CANDIDATE_HEAD"),
        "model":model,"host":{"machine":platform.machine(),"logical_cpus":os.cpu_count(),
            "kernel":platform.release()},"gates":{},"pairs_requested":pairs,"samples":[],
        "measurement_semantics":"ERROR/no collector vs DEBUG/collector; not full tracing-off; supervisor RSS only; no model queue metric or measured provider overlap",
        "target_host_thresholds":"NOT_AGREED","cloud_live":"BLOCKED","passed":False,
        "queue_wait_ms":None,"queue_wait_reason":"NO_MEASURED_MODEL_QUEUE_TIMESTAMP",
        "physical_contention":"NOT_RUN","full_phase_acceptance":False}
    if os.environ.get("P35_F7_TREE_SAMPLE")=="1":
        report["measurement_semantics"]=report["measurement_semantics"].replace(
            "supervisor RSS only","supervisor RSS and opt-in runtime-tree RSS sampled during responses at nominal 100ms (summed RSS, not PSS)")
    stage="startup"
    # Short unique path under sticky /tmp (Unix socket path bound).
    with tempfile.TemporaryDirectory(prefix="p35f7-",dir="/tmp") as raw_dir:
        directory=Path(raw_dir)
        on=environment(dsn,uid,iid,diagnostics=True)
        off=environment(dsn,uid,iid,diagnostics=False)
        try:
            doctor=command(directory,"doctor",on)
            assert doctor["database"]=="REACHABLE" and doctor["schema"]=="FEATURE_SENTINELS_PRESENT"
            command(directory,"start",on)
            wait_until(lambda:ready(directory))
            report["gates"]["launcher"]="PASS"
            stage="authority_admin"
            before=snapshot(dsn,uid)
            assert inactive.read("instance")["mode"]=="INACTIVE"
            assert meta.read("instance")["mode"]=="FOREGROUND"
            with pytest.raises(PermissionDenied):
                meta.read("memory",private=True)
            assert request(directory,foreign_cred,"status")["latest"] is None
            with pytest.raises(PermissionDenied):
                Inspector(dsn,meta.token,other).read("instance")
            assert snapshot(dsn,uid)==before
            user=UserAdmin(directory,a.token)
            goal=uuid4()
            p=user.prepare("CREATE_GOAL",{"goal_id":str(goal),"title":"Synthetic reading goal",
                "desired_outcome":"Read a book","success_criterion":"One book","horizon":"SHORT"})
            assert p["type"]=="goal_admin_preview"
            assert snapshot(dsn,uid)==before
            assert user.approve(confirmed=True)["goal_version"]==1
            assert user.approve(confirmed=True)["replayed"]
            user.discard()
            user.prepare("SET_STATUS",{"goal_id":str(goal),"expected_goal_version":1,"new_status":"PAUSED"})
            assert user.approve(confirmed=True)["goal_version"]==2
            user.discard()
            user.prepare("SET_STATUS",{"goal_id":str(goal),"expected_goal_version":1,"new_status":"ACTIVE"})
            assert user.approve(confirmed=True)["code"]=="CONFLICT"
            user.discard()
            report["gates"]["authority_admin"]="PASS"
            stage="real_model_and_restart"
            msg={"text":"Reply in one short sentence about a pine tree.","idempotency_key":"f7-restart"}
            reply=request(directory,a,"message",**msg)
            assert reply["type"]=="reply" and reply["model_id"]==model and reply["text"].strip()
            assert reply["delivery_status"]=="GENERATED"
            assert request(directory,foreign_cred,"resume",turn_id=reply["turn_id"])["code"]=="NOT_AUTHORIZED"
            assert request(directory,foreign_cred,"ack",response_id=reply["response_id"])["code"]=="NOT_AUTHORIZED"
            assert request(directory,a,"status")["latest"]["response_id"]==reply["response_id"]
            rows=dispatch_rows(dsn,uid,iid)
            assert len(rows)==1 and rows[0]["output_tokens_reported"]>0
            assert sum(rows[0]["context_allocation"]["categories"].values())==rows[0]["context_chars"]
            # True detached service restart; no replacement fixture host.
            command(directory,"restart",on)
            wait_until(lambda:ready(directory))
            replay=request(directory,a,"message",**msg)
            assert replay["response_id"]==reply["response_id"] and replay["replayed"]
            assert len(dispatch_rows(dsn,uid,iid))==1
            assert request(directory,a,"ack",response_id=reply["response_id"])["type"]=="ack"
            assert request(directory,a,"status")["latest"]["delivery_status"]=="DELIVERED"
            assert config.read()["registry"]["revision"]==1 and config.read()["budgets"]["revision"]==1
            assert user.read("goal-detail",target=str(goal))["goal"]["status"]=="PAUSED"
            trace=meta.read("trace-turn",target=reply["turn_id"])
            assert trace["model_profile"]["registry_revision"]==1
            assert trace["token_usage"]["output_tokens_reported"]>0
            wait_until(lambda:meta.read("diagnostics")["records"])
            report["gates"]["real_model_and_restart"]="PASS"
            stage="consent_and_cancellation"
            # Independent trusted fixture source; not a fabricated user turn
            # inserted by an administrative action.
            _,saved=saved_memory(dsn,uid,iid,uuid4())
            user.read("health")
            principal=uuid4()
            user.prepare_consent(str(principal),"OBSERVER","MEMORY",300)
            grant=user.consent(confirmed=True)
            assert grant["type"]=="inspection_consent"
            issuer=SessionIssuer(issuer_env(dsn,uid,iid))
            private=issuer.issue_inspection(principal_id=str(principal),role="OBSERVER",ttl_seconds=120,
                content_scope="MEMORY",grant_id=grant["grant_id"])
            private_view=Inspector(dsn,private.token,iid)
            assert private_view.read("memory",private=True)["records"][0]["content"]["value_text"]=="tea"
            user.prepare("RETRACT_MEMORY",{"target_id":str(saved.memory_id),"expected_version":1})
            retracted=user.approve(confirmed=True)
            assert retracted["result_status"]=="RETRACTED" and not retracted["erasure_confirmed"]
            assert private_view.read("memory",private=True)["records"][0]["content"] is None
            user.discard()
            assert user.revoke_consent(grant["grant_id"],confirmed=True)["type"]=="inspection_consent_revoked"
            user.discard_consent()
            with pytest.raises(PermissionDenied):
                private_view.read("memory",private=True)
            # The text worker only claims the registered text tool, not this
            # generic test operation. Cancellation still goes through P0.
            resource=pool(dsn)
            op=cmd(iid,resource)
            enqueue(dsn,uid,op)
            user.prepare("CANCEL_OPERATION",{"target_id":str(op.operation_id),"expected_version":0})
            result=user.approve(confirmed=True)
            assert result["result_status"]=="CANCELLED" and result["operation_stop_confirmed"]
            assert user.receipt()==result
            assert operation(dsn,op.operation_id)[0]=="CANCELLED"
            user.discard()
            report["gates"]["consent_and_cancellation"]="PASS"
            stage="worker_recovery"
            command(directory,"stop",on)
            # Tool admission is a trusted existing owner ingress; the
            # application deliberately does not grant durable tool admission.
            turn=incoming(dsn,uid,iid,text="alpha beta beta gamma")
            call(dsn,respond_to_text_analysis,actor(uid),SlowTextToolCommand(turn_id=turn.turn_id,max_words=2),await_seconds=0)
            with psycopg.connect(dsn,autocommit=True) as conn:
                op_id=conn.execute("SELECT operation_id FROM conversation_tool_calls WHERE turn_id=%s",
                                   (turn.turn_id,)).fetchone()[0]
            launch_claimant(dsn,op_id)
            command(directory,"start",on)
            wait_until(lambda:ready(directory))
            def completed():
                with psycopg.connect(dsn,autocommit=True) as conn:
                    row=conn.execute("SELECT status,attempt_count FROM operations WHERE operation_id=%s",
                                     (op_id,)).fetchone()
                    return row if row[0]=="COMPLETED" else None
            assert wait_until(completed)==("COMPLETED",2)
            with psycopg.connect(dsn,autocommit=True) as conn:
                assert conn.execute("SELECT count(*) FROM conversation_tool_results WHERE operation_id=%s",
                                    (op_id,)).fetchone()==(1,)
                assert conn.execute("SELECT active_units FROM execution_resource_pools WHERE resource_key='tool.readonly'").fetchone()==(0,)
            optrace=meta.read("trace-operation",target=str(op_id))
            assert optrace["operation"]["status"]=="COMPLETED"
            report["gates"]["worker_recovery"]="PASS"
            stage="paired_observation"
            # Counterbalance order. Each measured request uses a fresh
            # conversation, the same prompt, same fixed profile, no cloud.
            command(directory,"stop",on)
            for i in range(pairs):
                pair={}
                for name,env in ([("minimal",off),("collected",on)] if i%2==0 else
                                 [("collected",on),("minimal",off)]):
                    command(directory,"start",env)
                    wait_until(lambda:ready(directory))
                    pair[name]=sample(directory,dsn,uid,iid,meta)
                    command(directory,"stop",env)
                report["samples"].append(pair)
            report["summaries"]={name:stats([p[name] for p in report["samples"]]) for name in ("minimal","collected")}
            report["paired_deltas"]={}
            for key in ("response_ms","output_ready_ms","provider_ms","runtime_rss_kib"):
                deltas=sorted(round(p["collected"][key]-p["minimal"][key],2)
                    for p in report["samples"] if p["collected"][key] is not None and p["minimal"][key] is not None)
                report["paired_deltas"][key]={"n":len(deltas),
                    "p50":deltas[math.ceil(.5*len(deltas))-1] if deltas else None,
                    "p95":deltas[math.ceil(.95*len(deltas))-1] if deltas else None}
            report["gates"]["paired_observation"]="PASS"
            stage="budget_and_lifecycle"
            command(directory,"start",on)
            wait_until(lambda:ready(directory))
            # Verify distinct summary policy selects the intended real local
            # profile with synthetic data. This is a probe, not summary work.
            from persona_agent.model_probe import probe_model
            from persona_agent.model_registry_contracts import Workload
            from test_p35_f3a_model_registry import operator
            probe=call(dsn,probe_model,operator(uid),iid,workload=Workload.SHORT_SUMMARY)
            assert probe.outcome=="SUCCESS" and probe.profile_id==summary.profile_id
            config.prepare("REPLACE_BUDGETS",BudgetSpec(rules=(BudgetRule(scope="INSTANCE",target_id=iid,
                metric="REQUESTS",window_seconds=2678400,hard_limit=0),)).model_dump(mode="json"),1)
            assert config.apply(confirmed=True)["owner_revision"]==2
            config.discard()
            denied=request(directory,a,"message",text="Explain an oak tree.",idempotency_key="f7-denied")
            assert denied["code"]=="MODEL_UNAVAILABLE"
            assert dispatch_rows(dsn,uid,iid)[-1]["reason"]=="BUDGET"
            state=user.lifecycle.list()
            assert state["mode"]=="FOREGROUND"
            user.lifecycle.prepare("DEPART")
            assert user.lifecycle.approve(confirmed=True).receipt["mode"]=="BACKGROUND"
            assert request(directory,a,"status")["code"]=="NOT_AUTHORIZED"
            user.lifecycle.discard()
            user.lifecycle.list()
            user.lifecycle.prepare("RETURN")
            assert user.lifecycle.approve(confirmed=True).receipt["mode"]=="FOREGROUND"
            user.lifecycle.discard()
            user.lifecycle.list()
            user.lifecycle.prepare("SWITCH",str(other))
            outcome=user.lifecycle.approve(confirmed=True)
            assert outcome.credential is not None and outcome.receipt["generation"]==2
            assert request(directory,a,"status")["code"]=="NOT_AUTHORIZED"
            assert request(directory,outcome.credential,"status")["type"]=="status"
            assert user.lifecycle.receipt()["status"]=="COMMITTED"
            report["gates"]["budget_and_lifecycle"]="PASS"
            stage="shutdown"
            command(directory,"stop",on)
            # Launcher stop returns only after ownership lock is free.
            fd=_lock(directory)
            os.close(fd)
            assert config.read()["budgets"]["revision"]==2
            # ADM-1C: additionally exercise the exact facade used by the
            # web adapter on this existing disposable live deployment.
            from persona_agent.admin_runtime import RuntimeController
            facade=RuntimeController(directory,env=on)
            assert facade.status().state=="STOPPED"
            assert facade.execute("start").outcome=="COMPLETED"
            wait_until(lambda:ready(directory))
            pid=runtime_pid(directory)
            identity=(pid,start_time(pid))
            assert facade.execute("start").outcome=="COMPLETED"
            assert runtime_pid(directory)==pid and start_time(pid)==identity[1]
            assert facade.health().inference_probe=="NOT_RUN"
            assert facade.execute("restart").outcome=="COMPLETED"
            wait_until(lambda:ready(directory))
            pid=runtime_pid(directory)
            assert (pid,start_time(pid))!=identity
            assert request(directory,outcome.credential,"status")["type"]=="status"
            # ADM-1D: exercise the actual registered text worker, on the
            # same disposable deployment. No new operations or provider calls.
            from persona_agent.worker_control_contracts import WorkerChange

            def text_worker():
                workers=facade.status().worker_control
                return workers,next(row for row in workers.workers if row.role=="text")

            def worker_action(action):
                workers,row=text_worker()
                return facade.execute_worker(WorkerChange(role="text",action=action,
                    expected_epoch=workers.epoch,expected_revision=row.revision))

            assert worker_action("disable").outcome=="ACCEPTED"
            wait_until(lambda:text_worker()[1].state=="DISABLED")
            assert not text_worker()[1].process_alive
            assert worker_action("enable").outcome=="ACCEPTED"
            wait_until(lambda:text_worker()[1].state=="RUNNING")
            old_revision=int(text_worker()[1].revision)
            assert worker_action("restart").outcome=="ACCEPTED"
            wait_until(lambda:text_worker()[1].state=="RUNNING" and
                       int(text_worker()[1].revision)>old_revision+1)
            assert runtime_pid(directory)==pid
            assert request(directory,outcome.credential,"status")["type"]=="status"
            assert facade.execute("stop").outcome=="COMPLETED"
            assert facade.status().state=="STOPPED"
            assert config.read()["budgets"]["revision"]==2
            report["gates"]["shutdown"]="PASS"
            report["passed"]=True
        finally:
            # Only this unique private runtime's control socket; no PID
            # signalling, database deletion, or provider shutdown.
            try:
                try:
                    control(directory,"status",timeout=1)
                except (OSError,LocalUnavailable):
                    # An unresponsive runtime is not proof of process exit.
                    # Refuse to claim cleanup unless the ownership lock is free.
                    fd=_lock(directory)
                    os.close(fd)
                else:
                    command(directory,"stop",on,force=True)
                report["gates"]["cleanup"]="PASS"
            except BaseException:
                report["gates"]["cleanup"]="FAIL"
                if report["passed"]:
                    stage="cleanup"
                report["passed"]=False
                raise
            finally:
                if not report["passed"]:
                    report["failed_stage"]=stage
                write_report(path,report)
