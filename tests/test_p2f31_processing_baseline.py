"""Evaluation-only calibration baseline; not a held-out relevance test.

Use a fresh disposable PostgreSQL database and P2F31_REPORT. The default
gateway is deterministic; optional real Ollama calls use the same foreground
orchestrator. All owner writes are through existing production boundaries.
No response or source prose is included in this metric artifact.
"""
from collections import Counter
from functools import wraps
import json
import os
from pathlib import Path
import platform
import subprocess
from time import perf_counter_ns
from uuid import uuid4

import pytest


def milliseconds(start):
    return round((perf_counter_ns()-start)/1_000_000,3)


def totals(rows):
    """Count attempts, not inferred semantic success; no empty-denominator rates."""
    return {
        "samples":len(rows),
        "completed":sum(row.get("completed",False) for row in rows),
        "response_routes":dict(Counter(
            route for row in rows for route in row.get("response_routes",[]))),
        "comparison_routes":dict(Counter(
            result["route"] for row in rows for result in row.get("comparisons",[]))),
        "comparison_not_visited":sum(not row.get("comparisons") for row in rows),
        "gateway_attempts":sum(len(row.get("gateway_calls",[])) for row in rows),
        "execute_attempts":sum(phase["execute_attempts"]
            for row in rows for phase in row.get("phases",{}).values()),
    }


def test_baseline_counts_attempts_and_missing_routes():
    assert totals([])=={
        "samples":0,"completed":0,"response_routes":{},"comparison_routes":{},
        "comparison_not_visited":0,"gateway_attempts":0,"execute_attempts":0,
    }
    rows=[
        {"completed":True,"response_routes":["MODEL"],"comparisons":[{"route":"SKIP"}],
         "gateway_calls":[{},{}],"phases":{"response":{"execute_attempts":3}}},
        {"completed":False,"response_routes":["CLOCK"],"comparisons":[],
         "gateway_calls":[],"phases":{"response":{"execute_attempts":2}}},
    ]
    assert totals(rows)=={
        "samples":2,"completed":1,"response_routes":{"MODEL":1,"CLOCK":1},
        "comparison_routes":{"SKIP":1},"comparison_not_visited":1,
        "gateway_attempts":2,"execute_attempts":5,
    }


@pytest.mark.skipif(not os.environ.get("P2F31_REPORT"),
                    reason="Set P2F31_REPORT for isolated processing calibration")
def test_processing_baseline(dsn,monkeypatch):
    psycopg=pytest.importorskip("psycopg")
    from persona_agent import conversation,prediction_lifecycle,response_orchestrator
    from persona_agent import affect_context,approach_suitability,subjective_context
    from persona_agent import memory,summary_memory,memory_retrieval,historical_user_turns
    from persona_agent.conversation_contracts import ModelReply,TextInputCommand
    from persona_agent.model_gateway import OllamaChatGateway
    from test_phase2_affect import actor,seed
    from test_phase2_cognition import seed as cognitive_seed
    from test_p2f11_predictive_admission import set_enabled
    from test_p2f12_contextual_expectations import available_cognitive_slots,reflect,report
    from test_p2f25_reversible_adaptation import learned

    # Setup excluded from foreground timing: supported owner paths build
    # a real expectation and two independent delivered feedback reports.
    disabled_user,disabled_instance,_=seed(dsn)
    cold_user,cold_instance,_=seed(dsn)
    set_enabled(dsn,cold_user,cold_instance,0,True)
    prior_user,prior_instance,_=cognitive_seed(dsn)
    set_enabled(dsn,prior_user,prior_instance,0,True)
    with available_cognitive_slots(dsn,prior_user,prior_instance,1):
        reflect(dsn,prior_user,prior_instance,report(4,False),report(3,False))
    _,learned_user,learned_instance,_,_,_,_=learned(dsn)

    live_model=os.environ.get("P2F31_MODEL")
    output=Path(os.environ["P2F31_REPORT"])
    checked_out=subprocess.run(["git","rev-parse","HEAD"],check=True,
                               capture_output=True,text=True).stdout.strip()
    with psycopg.connect(dsn,autocommit=True) as conn:
        server=conn.execute("SHOW server_version").fetchone()[0]
    result={
        "schema_version":1,
        "tested_checkout_sha":checked_out,
        "workload":"synthetic calibration v1; not held-out or independently labeled",
        "model_mode":"OLLAMA" if live_model else "FIXED_GATEWAY",
        "model":live_model or "p2f31-fixture",
        "environment":{"python":platform.python_version(),"machine":platform.machine(),
                       "system":platform.system(),"cpu_count":os.cpu_count(),
                       "postgres":server,"psycopg":psycopg.__version__},
        "context_limits":{"max_turns":12,"max_context_chars":12000},
        "measurement":{
            "wall_clock":"client perf_counter_ns; connection establishment and setup excluded",
            "execute_attempts":"explicit client Cursor.execute calls; not internal SQL, rows scanned, or transaction protocol",
            "helper_calls":"invocation counts, not query counts; helpers may abstain",
            "gateway":"attempt duration and characters; fixed mode is not inference latency",
            "tokens":None,"provider_compute_time":None,"first_content_latency":None,
            "note":"No percentiles or quality claims from one observation per heterogeneous case.",
        },
        "contract_passed":False,"observations":[],
    }
    active=None
    phase=None

    class CountedCursor(psycopg.Cursor):
        def execute(self,*args,**kwargs):
            if active is not None and phase is not None:
                active["phases"][phase]["execute_attempts"]+=1
            return super().execute(*args,**kwargs)

    def measured(name,fn,*args,**kwargs):
        nonlocal phase
        phase=name
        started=perf_counter_ns()
        active["phases"][name]={"execute_attempts":0}
        try:
            return fn(*args,**kwargs)
        finally:
            active["phases"][name]["elapsed_ms"]=milliseconds(started)
            phase=None

    def observe(module,name,*,after=None):
        original=getattr(module,name)
        key=module.__name__.rsplit(".",1)[-1]+"."+name

        @wraps(original)
        def wrapper(*args,**kwargs):
            if active is not None:
                stage=phase or "outside_measured_phase"
                counts=active["helper_calls"].setdefault(stage,{})
                counts[key]=counts.get(key,0)+1
            started=perf_counter_ns()
            value=original(*args,**kwargs)
            if active is not None and after is not None:
                after(value,milliseconds(started))
            return value

        monkeypatch.setattr(module,name,wrapper)

    def context_seen(context,elapsed):
        active["context_preparations"].append({
            "elapsed_ms":elapsed,
            "messages":len(context.messages),
            "message_chars":sum(len(message.content) for message in context.messages),
            "historical_fence":context.historical_fence is not None,
            "presentation_fence":context.presentation_fence is not None,
            "predictive_fence":context.predictive_fence is not None,
            "subjective_projection":context.subjective_projection is not None,
            "approach_projection":context.approach_projection is not None,
            "goal_direct":bool(context.goal_dialogue_action),
            "procedure_direct":bool(context.procedure_guidance_action),
            "meaning_direct":context.meaning_change_action is not None,
        })

    def comparison_seen(value,elapsed):
        active["comparisons"].append({
            "route":value.route,"classification":value.classification,
            "reason":value.reason,"fenced":value.fence is not None,"elapsed_ms":elapsed,
        })

    observe(response_orchestrator,"decide_response",
            after=lambda value,elapsed:active["response_routes"].append(value.route))
    observe(conversation,"prepare_text_context",after=context_seen)
    observe(prediction_lifecycle,"compare_incoming_report",after=comparison_seen)
    # Exact expectation row read and latest-revision checks, separate from
    # the dated ingress admission join. No SQL-text heuristic or duplicate query.
    for name in ("stamp_report","_admission","_expectation","_latest_id"):
        observe(prediction_lifecycle,name)
    for module,name in (
        (affect_context,"prepare_affect_context"),
        (subjective_context,"prepare_subjective_projection"),
        (approach_suitability,"prepare_approach_projection"),
        (memory,"contextual_memory_block"),
        (summary_memory,"summary_context_block"),
        (summary_memory,"episode_context_block"),
        (memory_retrieval,"topic_recall_block"),
        (historical_user_turns,"historical_user_turn_context_block"),
    ):
        observe(module,name)

    def actual_request(payload):
        # Encoded provider request is observed by the existing gateway hook.
        # Store only size and mode, not input or output text.
        if active is not None:
            active["provider_requests"].append({
                "message_chars":sum(len(m["content"]) for m in payload["messages"]),
                "json_mode":payload.get("format")=="json",
            })

    real=OllamaChatGateway(
        model=live_model,
        base_url=os.environ.get("ACCEPTANCE_OLLAMA_URL","http://127.0.0.1:11434"),
        timeout_seconds=180,request_observer=actual_request,
    ) if live_model else None

    class Gateway:
        def _call(self,method,messages):
            row={"method":method,"message_chars":sum(len(m.content) for m in messages),
                 "messages":len(messages),"completed":False}
            active["gateway_calls"].append(row)
            started=perf_counter_ns()
            try:
                reply=(getattr(real,method)(messages) if real is not None else
                       ModelReply(model_id="p2f31-fixture",text="Here is a short fixture reply."))
                row["reply_chars"]=len(reply.text)
                row["completed"]=True
                return reply
            finally:
                row["elapsed_ms"]=milliseconds(started)

        def generate(self,messages):
            return self._call("generate",messages)

        def generate_interpreted(self,messages):
            return self._call("generate_interpreted",messages)

    gateway=Gateway()
    # Known calibration cases; not independently labeled examples and
    # not a measure of relevance precision/recall. One fresh session each.
    outcome=report(0,True)
    cases=[
        ("clock",cold_user,cold_instance,"What time is it in UTC?"),
        ("canonical_fact_unknown",cold_user,cold_instance,"What car do I drive?"),
        ("greeting",cold_user,cold_instance,"Hello."),
        ("generic_explanation",cold_user,cold_instance,"Explain rain."),
        ("implicit_intent",cold_user,cold_instance,"Lately I've been thinking about walking more."),
        ("direct_affect",cold_user,cold_instance,"I'm sad."),
        ("affect_correction",cold_user,cold_instance,"Actually, I'm not sad."),
        ("cold_report",cold_user,cold_instance,report(0,True,"reading practice")),
        ("disabled_report",disabled_user,disabled_instance,report(0,True,"reading practice")),
        ("ambiguous_report",prior_user,prior_instance,"I did it!"),
        ("unrelated_with_prior",prior_user,prior_instance,"Explain soil drainage."),
        ("prior_mismatch",prior_user,prior_instance,outcome),
        ("duplicate_occasion",prior_user,prior_instance,outcome),
        ("learned_approach",learned_user,learned_instance,"Explain rain."),
        ("explicit_goal_proposal",cold_user,cold_instance,"Set a goal to read twice a week."),
    ]

    try:
        for label,user,instance,text in cases:
            active={
                "case":label,"input_chars":len(text),"completed":False,
                "phases":{},"helper_calls":{},"response_routes":[],"comparisons":[],
                "context_preparations":[],"gateway_calls":[],"provider_requests":[],
            }
            result["observations"].append(active)
            try:
                with psycopg.connect(dsn,autocommit=True,cursor_factory=CountedCursor) as conn:
                    entered=measured("ingress",conversation.ingest_text,conn,actor(user),
                        TextInputCommand(instance_id=instance,conversation_id=uuid4(),
                            expected_generation=1,idempotency_key=uuid4().hex,text=text))
                    reply=measured("response",response_orchestrator.respond_to_user_text,
                                   conn,actor(user),entered.turn_id,gateway)
                    active["response_model_id"]=reply.model_id
                    active["response_chars"]=len(reply.text)
                    ack=measured("delivery_ack",conversation.acknowledge_text_delivery,
                                 conn,actor(user),reply.response_id)
                    assert ack.delivery_status=="DELIVERED"
                    if label=="greeting":
                        before=len(active["gateway_calls"])
                        replay=measured("replay",conversation.respond_to_text,
                                        conn,actor(user),entered.turn_id,gateway)
                        assert replay.replayed and replay.response_id==reply.response_id
                        assert len(active["gateway_calls"])==before
                    active["completed"]=True
                    # No model call for known direct routes; no extra inference
                    # for the generic path on this uncontended fixed workload.
                    assert len(active["gateway_calls"])<=1
                    if label in ("clock","canonical_fact_unknown","explicit_goal_proposal"):
                        assert not active["gateway_calls"]
                    else:
                        assert len(active["gateway_calls"])==1
                    if label=="implicit_intent":
                        assert [call["method"] for call in active["gateway_calls"]]==["generate_interpreted"]
                    if label in ("cold_report","disabled_report"):
                        assert [c["classification"] for c in active["comparisons"]]==["UNKNOWN"]
                    if label=="ambiguous_report":
                        assert [c["route"] for c in active["comparisons"]]==["DEFER"]
                    if label=="prior_mismatch":
                        assert [c["classification"] for c in active["comparisons"]]==["UNEXPECTED"]
                        assert any(c["subjective_projection"] for c in active["context_preparations"])
                    if label=="duplicate_occasion":
                        assert [c["reason"] for c in active["comparisons"]]==["DUPLICATE_OCCASION"]
                    if label=="learned_approach":
                        assert any(c["approach_projection"] for c in active["context_preparations"])
                    if label in ("greeting","ambiguous_report","unrelated_with_prior"):
                        counts=active["helper_calls"].get("response",{})
                        assert counts.get("prediction_lifecycle._expectation",0)==0
            except Exception as exc:
                active["error_type"]=type(exc).__name__
                raise
            finally:
                active=None
        result["contract_passed"]=True
    finally:
        result["totals"]=totals(result["observations"])
        output.parent.mkdir(parents=True,exist_ok=True)
        output.write_text(json.dumps(result,indent=2)+"\n",encoding="utf-8")
