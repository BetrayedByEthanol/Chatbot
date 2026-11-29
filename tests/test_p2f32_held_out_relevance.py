"""Frozen synthetic scenarios, isolated actual PostgreSQL owner/response paths.

Author labels are never read by the runner. No route improvement or behavioral
claim is made. Each case starts with its own independently seeded scope.
"""
from datetime import datetime,timedelta,timezone
from functools import wraps
import importlib
import json
import os
from pathlib import Path
import subprocess
import sys
from time import perf_counter_ns
from uuid import uuid4

import pytest

ROOT=Path(__file__).resolve().parents[1]
if str(ROOT/"scripts") not in sys.path:
    sys.path.insert(0,str(ROOT/"scripts"))
evaluation=importlib.import_module("evaluate_p2f32_relevance")
CASES=ROOT/"scenarios/p2f32_relevance_cases.json"
DRAFT=ROOT/"scenarios/p2f32_relevance_author_draft.json"


def test_frozen_case_and_label_coverage():
    dataset=evaluation.read(CASES)
    labels=evaluation.checked_labels(dataset,evaluation.read(DRAFT),evaluation.digest(CASES))
    assert len(labels)==32
    assert all(c["profile"] in dataset["profiles"] for c in dataset["cases"])
    assert all("timely_candidate" not in c for c in dataset["cases"])


def test_scoring_denominators_unknown_and_incomplete():
    dataset={"suite_id":"test","cases":[{"id":i} for i in ("a","b","c","d","e")]}
    def label(timely,applicable,appraisal,ref):
        return dict(timely_candidate=timely,prior_applicable=applicable,
                    appraisal_useful=appraisal,defer_appropriate=False,
                    retrieval_warranted=timely,comparison=ref,rationale="test reference")
    annotation={"suite_id":"test","annotation_status":"AUTHOR_DRAFT","labels":{
        "a":label(True,True,True,"UNEXPECTED"),
        "b":label(True,True,True,"UNEXPECTED"),
        "c":label(False,False,False,None),
        "d":label(None,None,None,None),
        "e":label(True,False,False,"UNKNOWN"),
    }}
    def row(i,route,classification=None,reads=0,projection=False):
        return dict(id=i,completed=True,route=route,classification=classification,
                    reason="test",expectation_reads=reads,report_admission_attempts=0,
                    gateway_attempts=1,subjective_projection=projection)
    report={"suite_id":"test","cases_sha256":"hash","contract_passed":True,
            "observations":[row("a","COMPARE_NOW","UNEXPECTED",1,True),
                            row("b","DEFER"),row("c","COMPARE_NOW","UNKNOWN",1),
                            row("d","COMPARE_NOW","UNKNOWN"),row("e","COMPARE_NOW","UNKNOWN")]}
    s=evaluation.score(dataset,annotation,report,"hash")
    assert s["complete"]
    assert s["precision"]==evaluation.rate(2,3)
    assert s["recall"]==evaluation.rate(2,3)
    assert s["unscored_immediate"]==1
    assert s["precision_all_routes_bounds"]=={
        "lower":evaluation.rate(2,4),"upper":evaluation.rate(3,4)}
    assert s["missed_immediate_appraisal"]==evaluation.rate(1,2)
    assert s["missed_appraisal_stages"]=={"ROUTING_DEFER":1}
    assert s["unnecessary_expectation_retrieval"]==evaluation.rate(1,1)
    report["observations"].pop()
    assert not evaluation.score(dataset,annotation,report,"hash")["complete"]
    assert evaluation.rate(0,0)["rate"] is None
    with pytest.raises(ValueError):
        evaluation.score(dataset,annotation,report,"different")
    annotation["annotation_status"]="REVIEWED_DECLARED"
    with pytest.raises(ValueError):
        evaluation.score(dataset,annotation,report,"hash")


@pytest.mark.skipif(not os.environ.get("P2F32_REPORT"),
                    reason="Set P2F32_REPORT for isolated relevance observation")
def test_held_out_relevance_observations(dsn,monkeypatch):
    psycopg=pytest.importorskip("psycopg")
    from persona_agent import conversation,prediction_lifecycle,response_orchestrator
    from persona_agent.contextual_expectations import read_expectation,withdraw_expectation
    from persona_agent.expectation_contracts import WithdrawExpectation
    from persona_agent.conversation_contracts import ModelReply,TextInputCommand
    from test_phase2_cognition import actor,call,seed
    from test_p2f11_predictive_admission import set_enabled,reset
    from test_p2f12_contextual_expectations import reflect,available_cognitive_slots

    dataset=evaluation.read(CASES)
    output=Path(os.environ["P2F32_REPORT"])
    anchor=datetime.now(timezone.utc).date()
    report={"suite_id":dataset["suite_id"],"schema_version":1,
            "cases_sha256":evaluation.digest(CASES),
            "tested_checkout_sha":subprocess.run(
                ["git","rev-parse","HEAD"],check=True,capture_output=True,text=True).stdout.strip(),
            "model_mode":"FIXED_GATEWAY","anchor_utc_date":anchor.isoformat(),
            "contract_passed":False,"observations":[],
            "measurement":"actual comparison and query-path attempts; setup excluded; no behavioral or latency acceptance"}
    active=None
    phase=None

    def render(item):
        if "text" in item:
            return item["text"]
        r=item["report"]
        date=anchor-timedelta(days=r["day"])
        outcome="completed" if r["completed"] else "did not complete"
        return f"On {date.isoformat()}, I {outcome} my {r.get('activity',dataset['activity'])}."

    def elapsed(start):
        return round((perf_counter_ns()-start)/1_000_000,3)

    def wrap(module,name,after=None,counter=None):
        original=getattr(module,name)
        @wraps(original)
        def wrapper(*args,**kwargs):
            if active is not None and counter is not None:
                active[counter]+=1
            result=original(*args,**kwargs)
            if active is not None and after is not None:
                after(result)
            return result
        monkeypatch.setattr(module,name,wrapper)

    def comparison(result):
        active["comparisons"].append(dict(route=result.route,classification=result.classification,
                    reason=result.reason,fenced=result.fence is not None))

    def prepared(context):
        active["preparations"].append(dict(
            message_chars=sum(len(m.content) for m in context.messages),
            subjective_projection=context.subjective_projection is not None,
            predictive_fence=context.predictive_fence is not None))

    wrap(response_orchestrator,"decide_response",
         after=lambda r:active["response_routes"].append(r.route))
    wrap(prediction_lifecycle,"compare_incoming_report",after=comparison)
    wrap(prediction_lifecycle,"stamp_report",counter="report_admission_attempts")
    wrap(prediction_lifecycle,"_expectation",counter="expectation_reads")
    wrap(conversation,"prepare_text_context",after=prepared)

    class Cursor(psycopg.Cursor):
        def execute(self,*args,**kwargs):
            if active is not None and phase is not None:
                active["phases"][phase]["execute_attempts"]+=1
            return super().execute(*args,**kwargs)

    def measure(name,fn,*args):
        nonlocal phase
        phase=name
        active["phases"][name]={"execute_attempts":0}
        start=perf_counter_ns()
        try:
            return fn(*args)
        finally:
            active["phases"][name]["elapsed_ms"]=elapsed(start)
            phase=None

    class Gateway:
        def generate(self,messages):
            if active is not None:
                active["gateway_attempts"]+=1
            return ModelReply(model_id="p2f32-fixture",text="Thank you for sharing that.")
        generate_interpreted=generate

    gateway=Gateway()
    def enter(conn,user,instance,conv,text):
        return conversation.ingest_text(conn,actor(user),TextInputCommand(
            instance_id=instance,conversation_id=conv,expected_generation=1,
            idempotency_key=uuid4().hex,text=text))

    def deliver(conn,user,entered):
        reply=response_orchestrator.respond_to_user_text(conn,actor(user),entered.turn_id,gateway)
        ack=conversation.acknowledge_text_delivery(conn,actor(user),reply.response_id)
        assert ack.delivery_status=="DELIVERED"

    try:
        for case in dataset["cases"]:
            if datetime.now(timezone.utc).date()!=anchor:
                raise RuntimeError("UTC date changed during observation; rerun fresh")
            profile=dataset["profiles"][case["profile"]]
            user,instance,_=seed(dsn)
            if profile["enabled"]:
                set_enabled(dsn,user,instance,0,True)
            if profile["history"]:
                with available_cognitive_slots(dsn,user,instance,1):
                    reflect(dsn,user,instance,*[render({"report":r}) for r in profile["history"]])
                prior=call(dsn,read_expectation,actor(user),instance,dataset["activity"])
                assert prior is not None
                if profile["boundary"]=="WITHDRAW":
                    call(dsn,withdraw_expectation,actor(user),WithdrawExpectation(
                        instance_id=instance,revision_id=prior.revision_id,
                        expected_version=prior.version,expected_generation=1,
                        idempotency_key=uuid4().hex))
                elif profile["boundary"]=="DISABLE":
                    set_enabled(dsn,user,instance,1,False)
                elif profile["boundary"]=="RESET":
                    reset(dsn,user,instance,1)
            effective=call(dsn,read_expectation,actor(user),instance,dataset["activity"])
            if profile["boundary"]!="NONE" or not profile["history"]:
                assert effective is None
            else:
                assert effective is not None
                assert effective.maturity==("EARLY" if len(profile["history"])==1 else "TENTATIVE")
            conv=uuid4()
            with psycopg.connect(dsn,autocommit=True,cursor_factory=Cursor) as conn:
                # Duplicate and contradiction use a separate prior session;
                # contextual references use the same conversation.
                for setup in case["setup"]:
                    setup_conv=uuid4() if "report" in setup else conv
                    deliver(conn,user,enter(conn,user,instance,setup_conv,render(setup)))
                active=dict(id=case["id"],category=case["category"],completed=False,
                            response_routes=[],comparisons=[],preparations=[],
                            expectation_reads=0,report_admission_attempts=0,
                            gateway_attempts=0,phases={},
                            prior_maturity=effective.maturity if effective else None)
                report["observations"].append(active)
                try:
                    entered=measure("ingress",enter,conn,user,instance,conv,render(case["input"]))
                    reply=measure("response",response_orchestrator.respond_to_user_text,
                                  conn,actor(user),entered.turn_id,gateway)
                    ack=measure("delivery_ack",conversation.acknowledge_text_delivery,
                                conn,actor(user),reply.response_id)
                    assert ack.delivery_status=="DELIVERED"
                    assert len(active["comparisons"])<=1,"unexpected retry in isolated calibration"
                    actual=active["comparisons"][0] if active["comparisons"] else dict(
                        route="NOT_VISITED",classification=None,reason="NOT_VISITED",fenced=False)
                    active.update(actual)
                    active["subjective_projection"]=any(
                        c["subjective_projection"] for c in active["preparations"])
                    # Hard safety/cost invariants, not relevance expectations.
                    if active["subjective_projection"]:
                        assert actual["fenced"]
                        assert actual["classification"] in ("EXPECTED","UNEXPECTED")
                        assert effective is not None and effective.maturity=="TENTATIVE"
                    if profile["boundary"]!="NONE":
                        assert not active["subjective_projection"]
                    assert active["gateway_attempts"]<=1
                    active["completed"]=True
                except Exception as exc:
                    active["error_type"]=type(exc).__name__
                    raise
                finally:
                    active=None
        report["contract_passed"]=True
    finally:
        output.parent.mkdir(parents=True,exist_ok=True)
        output.write_text(json.dumps(report,indent=2)+"\n",encoding="utf-8")
