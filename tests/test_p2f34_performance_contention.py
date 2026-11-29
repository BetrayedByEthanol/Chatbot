"""Opt-in paired performance observations, not latency acceptance thresholds.

The default CI fixed-gateway run isolates host and database costs. The live
run uses actual Ollama requests and a real leased Cognitive operation.
All scopes and transcripts are synthetic; artifacts contain numeric metrics
and bounded diagnostic labels, never SQL parameters, messages or model text.
"""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from functools import wraps
import hashlib
import json
from math import ceil
import os
from pathlib import Path
import platform
import subprocess
from threading import Barrier, local
from time import perf_counter_ns
from urllib.request import urlopen
from uuid import uuid4

import pytest


PROVIDER_KEYS=("total_duration","load_duration","prompt_eval_count",
               "prompt_eval_duration","eval_count","eval_duration")


def provider_metrics(raw):
    """Provider-reported ns and token counts; missing is unknown, not zero."""
    document=json.loads(raw)
    if not isinstance(document,dict):
        return {}
    return {key:document[key] for key in PROVIDER_KEYS
            if type(document.get(key)) is int and document[key]>=0}


def distribution(values):
    ordered=sorted(values)
    n=len(ordered)
    return {"n":n,"p50":ordered[ceil(n*.50)-1] if n else None,
            "p95":ordered[ceil(n*.95)-1] if n else None,
            "min":ordered[0] if n else None,"max":ordered[-1] if n else None}


def overlap_ms(a,b):
    if not a or not b or "ended_ms" not in a or "ended_ms" not in b:
        return None
    return round(max(0,min(a["ended_ms"],b["ended_ms"])-
                     max(a["started_ms"],b["started_ms"])),3)


def paired_summary(pairs,*,require_overlap=False,overlap_key="gateway_overlap_ms"):
    """Retain incomplete pairs in the denominator; no mixed workload percentiles."""
    accepted=[]
    exclusions=Counter()
    for pair in pairs:
        base=pair.get("baseline",{})
        test=pair.get("treatment",{})
        if not base.get("completed") or not test.get("completed"):
            exclusions["INCOMPLETE_FOREGROUND"]+=1
        elif require_overlap and not (pair.get(overlap_key) or 0)>0:
            exclusions["NO_OBSERVED_GATEWAY_OVERLAP" if overlap_key=="gateway_overlap_ms"
                       else "NO_OBSERVED_HTTP_OVERLAP"]+=1
        else:
            accepted.append((base,test))
    metrics=("response_ms","ingress_to_generated_ms","ingress_to_ack_ms",
             "response_without_rendezvous_ms","context_ms","gateway_ms",
             "ack_ms","message_chars","retained_messages","sql_execute_attempts","sql_execute_ms",
             "prompt_eval_count","eval_count","provider_total_ms","provider_load_ms",
             "provider_prompt_eval_ms","provider_eval_ms","output_tokens_per_second")
    result={"attempted_pairs":len(pairs),"matched_pairs":len(accepted),
            "excluded_pairs":dict(exclusions),"metrics":{}}
    for key in metrics:
        matched=[(a[key],b[key]) for a,b in accepted
                 if a.get(key) is not None and b.get(key) is not None]
        result["metrics"][key]={
            "baseline":distribution([a for a,b in matched]),
            "treatment":distribution([b for a,b in matched]),
            "paired_delta":distribution([round(b-a,3) for a,b in matched]),
        }
    return result


def test_percentiles_and_pair_denominators():
    assert distribution([])=={"n":0,"p50":None,"p95":None,"min":None,"max":None}
    assert distribution([20,1,2,3])=={"n":4,"p50":2,"p95":20,"min":1,"max":20}
    pairs=[
        {"baseline":{"completed":True,"response_ms":4},
         "treatment":{"completed":True,"response_ms":7},"gateway_overlap_ms":1},
        {"baseline":{"completed":True,"response_ms":5},
         "treatment":{"completed":True,"response_ms":2},"gateway_overlap_ms":0},
        {"baseline":{"completed":False},"treatment":{"completed":True}},
    ]
    s=paired_summary(pairs,require_overlap=True)
    assert (s["attempted_pairs"],s["matched_pairs"])==(3,1)
    assert s["excluded_pairs"]=={"NO_OBSERVED_GATEWAY_OVERLAP":1,"INCOMPLETE_FOREGROUND":1}
    assert s["metrics"]["response_ms"]["paired_delta"]["p95"]==3
    assert s["metrics"]["gateway_ms"]["baseline"]["n"]==0
    assert paired_summary(pairs)["matched_pairs"]==2
    assert paired_summary(pairs,require_overlap=True,overlap_key="http_overlap_ms")["matched_pairs"]==0
    assert overlap_ms({"started_ms":3,"ended_ms":6},{"started_ms":4,"ended_ms":8})==2
    assert overlap_ms({"started_ms":1,"ended_ms":2},{"started_ms":2,"ended_ms":3})==0
    assert overlap_ms(None,{}) is None


def test_provider_metrics_allowlist_and_missing_values():
    raw=json.dumps({"message":{"content":"private fixture"},"total_duration":42,
                    "eval_count":3,"load_duration":None,"prompt_eval_count":True,
                    "eval_duration":-1,"extra":123})
    assert provider_metrics(raw)=={"total_duration":42,"eval_count":3}
    assert provider_metrics("{}")=={}


@pytest.mark.skipif(not os.environ.get("P2F34_REPORT"),
                    reason="Set P2F34_REPORT for isolated paired performance observations")
def test_paired_performance_and_contention(dsn,monkeypatch):
    psycopg=pytest.importorskip("psycopg")
    from persona_agent import conversation,model_gateway
    from persona_agent.conversation_contracts import ModelReply,TextInputCommand,ModelUnavailable
    from persona_agent.response_orchestrator import respond_to_user_text
    from persona_agent.model_gateway import OllamaChatGateway
    from persona_agent.cognitive_engine import schedule_cognition,run_cognition
    from persona_agent.cognitive_contracts import (
        COGNITIVE_CAPABILITY,COGNITIVE_OPERATION,InvalidCognitiveProposal,
    )
    from persona_agent.operation_scheduler import claim_operation
    from test_phase2_affect import actor,seed
    from test_phase2_cognition import seed as cognitive_seed,platform as platform_actor
    from test_p2f12_contextual_expectations import available_cognitive_slots
    from test_p2f25_reversible_adaptation import learned,REQUEST
    from test_p2f11_predictive_admission import set_enabled

    output=Path(os.environ["P2F34_REPORT"])
    model=os.environ.get("P2F34_MODEL")
    pairs=int(os.environ.get("P2F34_PAIRS","4" if model else "6"))
    if not 2<=pairs<=30:
        raise ValueError("P2F34_PAIRS must be 2..30")
    endpoint=os.environ.get("ACCEPTANCE_OLLAMA_URL","http://127.0.0.1:11434")
    origin=perf_counter_ns()
    thread=local()
    captured_projection=[]
    report={
        "schema_version":1,
        "tested_checkout_sha":subprocess.run(
            ["git","rev-parse","HEAD"],check=True,capture_output=True,text=True).stdout.strip(),
        "model_mode":"OLLAMA" if model else "FIXED_GATEWAY",
        "model":model or "p2f34-fixture","pairs_requested_per_workload":pairs,
        "environment":{"python":platform.python_version(),"machine":platform.machine(),
                       "system":platform.system(),"cpu_count":os.cpu_count(),
                       "psycopg":psycopg.__version__},
        "measurement":{
            "percentile":"nearest rank, per condition and paired delta, descriptive only",
            "clock":"monotonic client wall time; connection setup and fixture construction excluded",
            "sql":"explicit Cursor.execute wall time includes driver/transport/server; nested SQL not isolated",
            "first_content_latency":None,
            "first_content_reason":"existing nonstreaming gateway, only completed response is observable",
            "provider_metrics":"Ollama response allowlisted ns/token counters, absent means unknown",
            "pair_order":"alternating AB/BA; warmups excluded; fresh conversation each foreground sample",
            "contention":"different authenticated scopes, same provider; simultaneous gateway rendezvous; actual HTTP interval overlap for live subset, not proof of parallel compute",
        },
        "contract_passed":False,"warmups":[],"approach_pairs":[],
        "contention_pairs":[],"context_budget_pairs":[],"sql_diagnostics":[],
    }

    def now():
        return (perf_counter_ns()-origin)/1_000_000

    def elapsed(start):
        return round(now()-start,3)

    def state():
        return getattr(thread,"row",None)

    def sql_group(statement):
        text=str(statement).lower()
        for name in ("approach_projection_current","approach_suitability_usable",
                     "approach_suitability_basis_current","response_lineage_current",
                     "predictive_sources_current","predictive_fence_current"):
            if name in text:
                return name
        return "other"

    class Cursor(psycopg.Cursor):
        def execute(self,statement,params=None,*args,**kwargs):
            row=state()
            phase=getattr(thread,"phase",None)
            if row is None or phase is None:
                return super().execute(statement,params,*args,**kwargs)
            stats=row["phases"][phase]
            group=sql_group(statement)
            begin=now()
            try:
                result=super().execute(statement,params,*args,**kwargs)
                if (not model and row["workload"]=="approach"
                        and row["condition"]=="enabled" and
                        str(statement).strip().lower().startswith("select approach_projection_current(")):
                    # Keep one read-only actual invocation in memory for
                    # the separate JIT experiment. Never export its params.
                    if not captured_projection:
                        captured_projection.append((statement,params))
                return result
            finally:
                duration=elapsed(begin)
                stats["execute_attempts"]+=1
                stats["execute_ms"]+=duration
                bucket=stats["sql_groups"].setdefault(group,{"calls":0,"ms":0.0,"max_ms":0.0})
                bucket["calls"]+=1
                bucket["ms"]+=duration
                bucket["max_ms"]=max(bucket["max_ms"],duration)

    def measure(name,fn,*args,**kwargs):
        row=state()
        assert row is not None
        thread.phase=name
        row["phases"][name]={"execute_attempts":0,"execute_ms":0.0,"sql_groups":{}}
        begin=now()
        try:
            return fn(*args,**kwargs)
        finally:
            row["phases"][name]["elapsed_ms"]=elapsed(begin)
            thread.phase=None

    def observe_context(original):
        @wraps(original)
        def wrapper(*args,**kwargs):
            begin=now()
            result=original(*args,**kwargs)
            if state() is not None:
                state()["contexts"].append({
                    "elapsed_ms":elapsed(begin),
                    "chars":sum(len(m.content) for m in result.messages),
                    "messages":len(result.messages),
                    "approach":result.approach_projection is not None,
                    "subjective":result.subjective_projection is not None,
                })
            return result
        return wrapper
    monkeypatch.setattr(conversation,"prepare_text_context",
                        observe_context(conversation.prepare_text_context))

    # Capture the validated adapter's actual wire response without changing
    # bytes, issuing another request, storing text, or modifying production.
    original_open=model_gateway.urlopen
    class ObservedResponse:
        def __init__(self,inner):
            self.inner=inner
        def __enter__(self):
            self.response=self.inner.__enter__()
            return self
        def __exit__(self,*args):
            return self.inner.__exit__(*args)
        def read(self,*args,**kwargs):
            raw=self.response.read(*args,**kwargs)
            call=getattr(thread,"gateway_call",None)
            if call is not None:
                call["http_ended_ms"]=now()
            if call is not None and len(raw)<=256_000:
                try:
                    call["provider_metrics"]=provider_metrics(raw)
                except (ValueError,TypeError):
                    call["provider_metrics"]={}
            return raw
    if model:
        monkeypatch.setattr(model_gateway,"urlopen",
                            lambda *a,**kw:ObservedResponse(original_open(*a,**kw)))

    def request_observer(payload):
        call=getattr(thread,"gateway_call",None)
        if call is not None:
            call["http_started_ms"]=now()
            call["wire_message_chars"]=sum(len(m["content"]) for m in payload["messages"])
            call["json_mode"]=payload.get("format")=="json"
            call["schema_constrained"]=isinstance(payload.get("format"),dict)

    class Fixture:
        def generate(self,messages):
            return ModelReply(model_id="p2f34-fixture",text="Here is a short fixture reply.")
        generate_interpreted=generate

    class Gateway:
        def __init__(self,conn,*,cognitive=False,rendezvous=None):
            self.conn=conn
            self.cognitive=cognitive
            self.rendezvous=rendezvous
            self.inner=OllamaChatGateway(model=model,base_url=endpoint,timeout_seconds=180,
                          request_observer=request_observer) if model else None

        def invoke(self,method,messages,**kwargs):
            assert self.conn.info.transaction_status==psycopg.pq.TransactionStatus.IDLE
            row=state()
            call={"method":method,"message_chars":sum(len(m.content) for m in messages),
                  "messages":len(messages),"completed":False,"provider_metrics":{}}
            row["gateway_calls"].append(call)
            begin=now()
            if self.rendezvous is not None and len(row["gateway_calls"])==1:
                self.rendezvous.wait(timeout=90)
            call["rendezvous_wait_ms"]=elapsed(begin)
            call["started_ms"]=now()
            thread.gateway_call=call
            try:
                if self.inner:
                    reply=getattr(self.inner,method)(messages,**kwargs)
                elif self.cognitive:
                    reply=ModelReply(model_id="p2f34-fixture",text='{"proposals":[]}')
                else:
                    reply=Fixture().generate(messages)
                call["reply_chars"]=len(reply.text)
                call["completed"]=True
                return reply
            finally:
                call["ended_ms"]=now()
                call["elapsed_ms"]=round(call["ended_ms"]-call["started_ms"],3)
                thread.gateway_call=None

        def generate(self,messages):
            return self.invoke("generate",messages)
        def generate_interpreted(self,messages):
            return self.invoke("generate_interpreted",messages)
        @property
        def generate_structured(self):
            if self.inner is None:
                return None
            def invoke(messages,*,schema,max_tokens):
                return self.invoke("generate_structured",messages,
                                   schema=schema,max_tokens=max_tokens)
            return invoke

    def enter(conn,user,instance,conv,text):
        return conversation.ingest_text(conn,actor(user),TextInputCommand(
            instance_id=instance,conversation_id=conv,expected_generation=1,
            idempotency_key=uuid4().hex,text=text),timezone_name="UTC")

    def fresh_row(workload,condition):
        return {"workload":workload,"condition":condition,"completed":False,
                "phases":{},"contexts":[],"gateway_calls":[]}

    def attach_provider_metrics(row,call):
        raw=call["provider_metrics"]
        for key in ("prompt_eval_count","eval_count"):
            if key in raw:
                row[key]=raw[key]
        for source,target in (("total_duration","provider_total_ms"),
                              ("load_duration","provider_load_ms"),
                              ("prompt_eval_duration","provider_prompt_eval_ms"),
                              ("eval_duration","provider_eval_ms")):
            if source in raw:
                row[target]=round(raw[source]/1_000_000,3)
        if "eval_count" in raw and raw.get("eval_duration",0)>0:
            row["output_tokens_per_second"]=round(raw["eval_count"]*1_000_000_000/raw["eval_duration"],3)

    def foreground(row,user,instance,text,*,rendezvous=None,expected_approach=None):
        thread.row=row
        try:
            with psycopg.connect(dsn,autocommit=True,cursor_factory=Cursor) as conn:
                begin=now()
                source=measure("ingress",enter,conn,user,instance,uuid4(),text)
                generated=measure("response",respond_to_user_text,conn,actor(user),
                                  source.turn_id,Gateway(conn,rendezvous=rendezvous))
                row["ingress_to_generated_ms"]=elapsed(begin)
                ack=measure("delivery_ack",conversation.acknowledge_text_delivery,
                            conn,actor(user),generated.response_id)
                row["ingress_to_ack_ms"]=elapsed(begin)
                assert ack.delivery_status=="DELIVERED"
                assert len(row["gateway_calls"])==1 and len(row["contexts"])==1
                assert not row["contexts"][0]["subjective"]
                if expected_approach is not None:
                    assert row["contexts"][0]["approach"] is expected_approach
                call=row["gateway_calls"][0]
                row.update(response_ms=row["phases"]["response"]["elapsed_ms"],
                           ack_ms=row["phases"]["delivery_ack"]["elapsed_ms"],
                           context_ms=row["contexts"][0]["elapsed_ms"],
                           retained_messages=row["contexts"][0]["messages"],
                           gateway_ms=call["elapsed_ms"],message_chars=call.get(
                               "wire_message_chars",call["message_chars"]),
                           sql_execute_attempts=sum(p["execute_attempts"] for p in row["phases"].values()),
                           sql_execute_ms=round(sum(p["execute_ms"] for p in row["phases"].values()),3))
                row["response_without_rendezvous_ms"]=round(
                    row["response_ms"]-call["rendezvous_wait_ms"],3)
                attach_provider_metrics(row,call)
                row["completed"]=True
        except Exception as exc:
            row["error_type"]=type(exc).__name__
            raise
        finally:
            if rendezvous is not None and not row["gateway_calls"]:
                rendezvous.abort()
            thread.row=None
        return row

    def worker(row,lease,gate):
        thread.row=row
        try:
            with psycopg.connect(dsn,autocommit=True,cursor_factory=Cursor) as conn:
                result=measure("cognition",run_cognition,conn,lease,
                               Gateway(conn,cognitive=True,rendezvous=gate))
                assert result.end_sequence==3 and not result.replayed
                assert len(row["gateway_calls"])==1
                row["completed"]=True
                row["owner_result"]="COMMITTED"
        except (InvalidCognitiveProposal,ModelUnavailable) as exc:
            # Small-model structured-output failures are actual observations,
            # not successful owner commits. Never replace the output with a
            # synthetic valid draft or retry merely for benchmark statistics.
            row["error_type"]=type(exc).__name__
            code=getattr(exc,"code",None)
            row["failure_code"]=code.value if code is not None else None
            row["owner_result"]="MODEL_REJECTED"
            if not model:
                raise
        except Exception as exc:
            row["error_type"]=type(exc).__name__
            raise
        finally:
            if not row["gateway_calls"]:
                gate.abort()
            else:
                attach_provider_metrics(row,row["gateway_calls"][0])
            thread.row=None
        return row

    def queued_range(user,instance):
        conv=uuid4()
        with psycopg.connect(dsn,autocommit=True) as conn:
            for text in ("I practiced drawing.","The lines are more even.",
                         "I am trying a different pencil.","Continue discussing."):
                source=enter(conn,user,instance,conv,text)
                reply=respond_to_user_text(conn,actor(user),source.turn_id,Fixture())
                assert conversation.acknowledge_text_delivery(
                    conn,actor(user),reply.response_id).delivery_status=="DELIVERED"
            queued=now()
            scheduled=schedule_cognition(conn,platform_actor(user),conv,instance,1)
            assert scheduled is not None and scheduled.end_sequence==3
            lease=claim_operation(conn,worker_id="p2f34-benchmark",
                                  capabilities=(COGNITIVE_CAPABILITY,),
                                  operation_types=(COGNITIVE_OPERATION,),lease_seconds=600)
            assert lease is not None and lease.operation_id==scheduled.operation_id
        return lease,elapsed(queued)

    def profile_sql(user,instance,revision):
        # Read-only exact predicate probes. JIT settings are transaction-local
        # and never change application sessions or the database configuration.
        assert captured_projection
        stmt,params=captured_projection[0]
        queries=[
            ("basis","SELECT approach_suitability_basis_current(%s,%s,%s)",
             (user,instance,revision)),
            ("usable","SELECT approach_suitability_usable(%s,%s,%s)",
             (user,instance,revision)),
            ("projection",stmt,params),
        ]
        with psycopg.connect(dsn,autocommit=True) as conn:
            for name,query,args in queries:
                record={"predicate":name,"samples":[],"outer_explain":{}}
                report["sql_diagnostics"].append(record)
                for i in range(4):
                    for mode in (("default","off") if i%2==0 else ("off","default")):
                        with conn.transaction():
                            conn.execute("SET TRANSACTION READ ONLY")
                            conn.execute("SET LOCAL statement_timeout='30s'")
                            if mode=="off":
                                conn.execute("SET LOCAL jit=off")
                            begin=now()
                            valid=conn.execute(query,args).fetchone()[0]
                            sample={"pair":i,"mode":mode,"elapsed_ms":elapsed(begin),"current":valid}
                            record["samples"].append(sample)
                            assert valid is True
                            if i==0:
                                plan=conn.execute(
                                    "EXPLAIN (ANALYZE, BUFFERS, SETTINGS, FORMAT JSON) "+query,
                                    args).fetchone()[0][0]
                                # Top-level plan can hide nested SQL/JIT.
                                # Export only numeric fields, never SQL/plans.
                                record["outer_explain"][mode]={
                                    "planning_ms":plan.get("Planning Time"),
                                    "execution_ms":plan.get("Execution Time"),
                                    "jit_timing":plan.get("JIT",{}).get("Timing"),
                                    "shared_hit_blocks":plan["Plan"].get("Shared Hit Blocks"),
                                    "shared_read_blocks":plan["Plan"].get("Shared Read Blocks"),
                                }
                record["summary"]={mode:distribution([s["elapsed_ms"] for s in record["samples"]
                                      if s["mode"]==mode]) for mode in ("default","off")}

    def context_budget_probe():
        # Same immutable pending input and prior delivered history for both
        # budgets. No inference and no extra response commit in this probe.
        user,instance,_=seed(dsn)
        conv=uuid4()
        with psycopg.connect(dsn,autocommit=True,cursor_factory=Cursor) as conn:
            for i in range(14):
                text=f"Garden observation {i}: "+"The soil is moist and the leaves are green. "*12
                source=enter(conn,user,instance,conv,text)
                reply=respond_to_user_text(conn,actor(user),source.turn_id,Fixture())
                assert conversation.acknowledge_text_delivery(
                    conn,actor(user),reply.response_id).delivery_status=="DELIVERED"
            source=enter(conn,user,instance,conv,"Explain soil drainage.")
            def prepare(row,budget):
                thread.row=row
                try:
                    context=measure("context",conversation.prepare_text_context,
                                    conn,actor(user),source.turn_id,
                                    max_turns=12,max_context_chars=budget)
                    chars=sum(len(m.content) for m in context.messages)
                    assert context.messages[-1].role=="user"
                    assert context.messages[-1].content=="Explain soil drainage."
                    assert chars<=budget
                    row.update(context_ms=row["phases"]["context"]["elapsed_ms"],
                               message_chars=chars,retained_messages=len(context.messages),
                               budget_chars=budget,
                               sql_execute_attempts=row["phases"]["context"]["execute_attempts"],
                               sql_execute_ms=round(row["phases"]["context"]["execute_ms"],3),
                               completed=True)
                finally:
                    thread.row=None
            for condition,budget in (("default",12000),("tight",2048)):
                row=fresh_row("context_budget",condition)
                report["warmups"].append(row)
                prepare(row,budget)
            for i in range(pairs):
                pair={"pair":i}
                report["context_budget_pairs"].append(pair)
                for condition,budget in ((("default",12000),("tight",2048)) if i%2==0
                                         else (("tight",2048),("default",12000))):
                    row=fresh_row("context_budget",condition)
                    pair["baseline" if condition=="default" else "treatment"]=row
                    prepare(row,budget)

    def metadata(path):
        with urlopen(endpoint.rstrip("/")+path,timeout=10) as response:
            return json.loads(response.read(256_001))

    try:
        with psycopg.connect(dsn,autocommit=True) as conn:
            for setting in ("server_version","jit","jit_above_cost","jit_inline_above_cost",
                            "jit_optimize_above_cost","shared_buffers","work_mem","geqo_threshold"):
                report["environment"][setting]=conn.execute("SHOW "+setting).fetchone()[0]
        if model:
            tags=metadata("/api/tags")
            resolved=next(m for m in tags["models"] if m.get("name")==model or m.get("model")==model)
            report["environment"]["model_digest"]=resolved["digest"]
            report["environment"]["model_size_bytes"]=resolved.get("size")
            report["environment"]["ollama_version"]=metadata("/api/version").get("version")
        # Host-only metadata, no environment dump or connection URLs.
        if hasattr(os,"sysconf"):
            report["environment"]["memory_bytes"]=os.sysconf("SC_PHYS_PAGES")*os.sysconf("SC_PAGE_SIZE")
        report["environment"]["migration_sha256"]=hashlib.sha256(
            b"".join(p.read_bytes() for p in sorted(Path("migrations").glob("*.sql")))).hexdigest()

        _,enabled_user,enabled_instance,_,_,_,revision=learned(dsn)
        _,disabled_user,disabled_instance,_,_,_,_=learned(dsn)
        set_enabled(dsn,disabled_user,disabled_instance,1,False)
        scopes={"enabled":(enabled_user,enabled_instance),"disabled":(disabled_user,disabled_instance)}
        for condition in ("disabled","enabled"):
            row=fresh_row("approach",condition)
            report["warmups"].append(row)
            foreground(row,*scopes[condition],REQUEST,expected_approach=condition=="enabled")
        for i in range(pairs):
            pair={"pair":i}
            report["approach_pairs"].append(pair)
            for condition in (("disabled","enabled") if i%2==0 else ("enabled","disabled")):
                row=fresh_row("approach",condition)
                pair["treatment" if condition=="enabled" else "baseline"]=row
                foreground(row,*scopes[condition],REQUEST,expected_approach=condition=="enabled")
        if not model:
            profile_sql(enabled_user,enabled_instance,revision["revision_id"])
            context_budget_probe()

        fg_user,fg_instance,_=seed(dsn)
        bg_user,bg_instance,_=cognitive_seed(dsn)
        text="Explain why leaves change color."
        warm=fresh_row("contention","idle")
        report["warmups"].append(warm)
        foreground(warm,fg_user,fg_instance,text,expected_approach=False)
        with available_cognitive_slots(dsn,bg_user,bg_instance,1):
            for i in range(pairs):
                pair={"pair":i}
                report["contention_pairs"].append(pair)
                for condition in (("idle","loaded") if i%2==0 else ("loaded","idle")):
                    row=fresh_row("contention",condition)
                    pair["treatment" if condition=="loaded" else "baseline"]=row
                    if condition=="idle":
                        foreground(row,fg_user,fg_instance,text,expected_approach=False)
                    else:
                        lease,queue_ms=queued_range(bg_user,bg_instance)
                        background=fresh_row("cognition","loaded")
                        background["schedule_to_claim_ms"]=queue_ms
                        pair["background"]=background
                        gate=Barrier(2)
                        with ThreadPoolExecutor(max_workers=2) as pool:
                            pending=pool.submit(worker,background,lease,gate)
                            foreground(row,fg_user,fg_instance,text,rendezvous=gate,
                                       expected_approach=False)
                            pending.result()
                        a=row["gateway_calls"][0] if row["gateway_calls"] else None
                        b=background["gateway_calls"][0] if background["gateway_calls"] else None
                        pair["gateway_overlap_ms"]=overlap_ms(a,b)
                        if model:
                            def http_interval(call):
                                if call is not None and "http_ended_ms" in call and "http_started_ms" in call:
                                    return {"started_ms":call["http_started_ms"],"ended_ms":call["http_ended_ms"]}
                                return None
                            pair["http_overlap_ms"]=overlap_ms(http_interval(a),http_interval(b))
                        # Finish/inspect operation outside timed workload.
                        with psycopg.connect(dsn,autocommit=True) as conn:
                            background["operation_status"]=conn.execute(
                                "SELECT status FROM operations WHERE operation_id=%s",
                                (lease.operation_id,)).fetchone()[0]
                        if background["completed"]:
                            assert background["operation_status"]=="COMPLETED"
                        else:
                            # Failed model attempt must not advance watermark.
                            with psycopg.connect(dsn,autocommit=True) as conn:
                                assert conn.execute("""SELECT c.cognitive_watermark
                                      FROM cognitive_jobs j JOIN conversations c
                                        ON c.conversation_id=j.conversation_id
                                        AND c.user_id=j.user_id AND c.instance_id=j.instance_id
                                      WHERE j.operation_id=%s""",
                                    (lease.operation_id,)).fetchone()[0]==0
                            from test_phase2_cognition import cancel_pending
                            cancel_pending(dsn,bg_user,lease.operation_id)
        if model:
            # Alias must still resolve to the original model bytes. Reject
            # runs without any measured overlapping HTTP request intervals.
            resolved_after=next(m for m in metadata("/api/tags")["models"]
                                if m.get("name")==model or m.get("model")==model)
            assert resolved_after["digest"]==report["environment"]["model_digest"]
            assert any((p.get("http_overlap_ms") or 0)>0 for p in report["contention_pairs"])
        report["contract_passed"]=True
    finally:
        report["context_budget_summary"]=paired_summary(report["context_budget_pairs"])
        report["approach_summary"]=paired_summary(report["approach_pairs"])
        # Fixed calls can finish without interval overlap; report that
        # honestly. Only actual overlapping gateway pairs enter this view.
        report["contention_summary"]=paired_summary(report["contention_pairs"],require_overlap=True,
            overlap_key="http_overlap_ms" if model else "gateway_overlap_ms")
        report["contention_all_foreground_summary"]=paired_summary(report["contention_pairs"])
        report["cognitive_owner_results"]=dict(Counter(
            p.get("background",{}).get("owner_result","NOT_OBSERVED")
            for p in report["contention_pairs"]))
        output.parent.mkdir(parents=True,exist_ok=True)
        output.write_text(json.dumps(report,indent=2)+"\n",encoding="utf-8")
