"""F3.3: bounded named reports and real deferred Cognitive recovery.

New regression cases are not independent held-out evidence. No model labels
or additional classifier pass. All learned content comes from actual text
admission and the existing leased Cognitive owner.
"""
from datetime import datetime,timedelta,timezone
import json
import os
from pathlib import Path
import subprocess
from time import perf_counter_ns
from uuid import uuid4

import pytest

from persona_agent.activity_report_language import relative_activity_fields,deferred_body


NOW=datetime(2026,8,20,23,59,tzinfo=timezone.utc)
ACTIVITY="violin rehearsal"


@pytest.mark.parametrize("text,days,completed",[
    ("Today I finished my violin rehearsal.",0,True),
    ("Yesterday, I finally completed my violin rehearsal.",1,True),
    ("I managed to finish my violin rehearsal two days ago.",2,True),
    ("I didn't finish my violin rehearsal yesterday.",1,False),
    ("I never got around to my violin rehearsal 12 days ago.",12,False),
    ("Three days ago I did not complete my violin rehearsal.",3,False),
    ("I got through my violin rehearsal today.",0,True),
    ("I didn’t complete my violin rehearsal today.",0,False),
])
def test_relative_named_reports(text,days,completed):
    assert relative_activity_fields(text,NOW.date())==(
        ACTIVITY,NOW.date()-timedelta(days=days),completed)


@pytest.mark.parametrize("text",[
    "I finished it today.",
    "I finished my violin rehearsal tomorrow.",
    "I finished my violin rehearsal 31 days ago.",
    "Maybe I finished my violin rehearsal today.",
    "I finished my violin rehearsal and homework today.",
    "I finished my violin rehearsal or homework today.",
    "I finished my violin rehearsal today if I had time.",
    "I finished my violin rehearsal yesterday but not really.",
    '"I finished my violin rehearsal today."',
    "I finished my violin rehearsal today?",
    "I finished my violin rehearsal today.\nActually I did not.",
    "My violin rehearsal is done for today.",
    "The violin rehearsal didn't happen yesterday.",
    "Ich habe heute Geige geübt.",
    "I finished my violin rehearsal today. Just kidding.",
])
def test_unsupported_claims_do_not_normalize(text):
    assert relative_activity_fields(text,NOW.date()) is None


def test_explicit_deferred_form_is_bounded():
    assert deferred_body("For later review: I finished my violin rehearsal today.")==(
        "I finished my violin rehearsal today.")
    assert deferred_body("Maybe for later review: I finished it today.") is None
    assert deferred_body("For later review: "+"x"*120) is None


@pytest.mark.parametrize("text,route,reason",[
    ("For later review: I finished my violin rehearsal today.","DEFER","USER_DEFERRED"),
    ("I couldn't finish it.","DEFER","AMBIGUOUS"),
    ("Hello.","SKIP","IRRELEVANT"),
])
def test_defer_and_skip_do_not_query_expectation(text,route,reason):
    pytest.importorskip("psycopg")
    from persona_agent.prediction_lifecycle import compare_incoming_report
    class NoQuery:
        def execute(self,*args,**kwargs):
            raise AssertionError("deferred/irrelevant route must not query")
    result=compare_incoming_report(NoQuery(),uuid4(),uuid4(),uuid4(),text,NOW,local_date=NOW.date())
    assert (result.route,result.reason,result.classification,result.fence)==(route,reason,None,None)


def test_unknown_timezone_does_not_bind_relative_occasion():
    pytest.importorskip("psycopg")
    from persona_agent.contextual_expectations import parse_activity_report
    from persona_agent.prediction_lifecycle import compare_incoming_report
    from persona_agent.activity_report_language import receipt_local_date
    text="I finished my violin rehearsal today."
    assert parse_activity_report(uuid4(),text,NOW) is None
    # The local calendar day can differ from UTC near midnight.
    day=receipt_local_date("2026-08-21T01:59:00+02:00")
    assert parse_activity_report(uuid4(),text,NOW,local_date=day).occasion==day
    class NoQuery:
        def execute(self,*args,**kwargs):
            raise AssertionError("timezone-unknown report must not query")
    read=compare_incoming_report(NoQuery(),uuid4(),uuid4(),uuid4(),text,NOW)
    assert (read.route,read.reason,read.fence)==("DEFER","TIMEZONE_UNKNOWN",None)


def _incoming(dsn,user,instance,text,conv=None,*,timezone_name="UTC"):
    from test_phase2_cognition import call,actor
    from persona_agent.conversation import ingest_text
    from persona_agent.conversation_contracts import TextInputCommand
    return call(dsn,ingest_text,actor(user),TextInputCommand(
        instance_id=instance,conversation_id=conv or uuid4(),expected_generation=1,
        idempotency_key=uuid4().hex,text=text),timezone_name=timezone_name)


def _setup(dsn,*,completed=False):
    from test_phase2_cognition import seed,call,actor
    from test_p2f11_predictive_admission import set_enabled
    from test_p2f12_contextual_expectations import report,reflect,available_cognitive_slots
    from persona_agent.contextual_expectations import read_expectation
    user,instance,_=seed(dsn)
    set_enabled(dsn,user,instance,0,True)
    with available_cognitive_slots(dsn,user,instance,1):
        reflect(dsn,user,instance,report(7,completed,ACTIVITY),report(6,completed,ACTIVITY))
    prior=call(dsn,read_expectation,actor(user),instance,ACTIVITY)
    assert prior.maturity=="TENTATIVE"
    return user,instance,prior


def _counts(dsn,user,instance,turn_id):
    import psycopg
    with psycopg.connect(dsn,autocommit=True) as conn:
        return conn.execute("""SELECT
            (SELECT count(*) FROM cognitive_expectation_comparisons WHERE user_id=%s
               AND instance_id=%s AND outcome_turn_id=%s),
            (SELECT count(*) FROM events WHERE user_id=%s AND instance_id=%s
               AND event_type='emotion.contextual_reappraisal.recorded.v1'
               AND payload->>'outcome_turn_id'=%s),
            (SELECT count(*) FROM conversation_response_lineage WHERE user_id=%s
               AND instance_id=%s AND subjective_outcome_turn_id=%s)""",
            (user,instance,turn_id,user,instance,str(turn_id),user,instance,turn_id)).fetchone()


@pytest.mark.parametrize("text,prior_completed,classification",[
    ("Yesterday I finished my violin rehearsal.",False,"UNEXPECTED"),
    ("I did not finish my violin rehearsal today.",True,"UNEXPECTED"),
    ("I completed my violin rehearsal yesterday.",True,"EXPECTED"),
])
def test_actual_relative_report_uses_original_receipt_pin(dsn,text,prior_completed,classification):
    import psycopg
    from test_phase2_cognition import actor,call
    from test_p2f14_subjective_projection import prepare,reply
    from persona_agent.conversation import acknowledge_text_delivery
    user,instance,prior=_setup(dsn,completed=prior_completed)
    source=_incoming(dsn,user,instance,text)
    context=prepare(dsn,user,source)
    assert context.prediction_comparison.classification==classification
    assert context.prediction_comparison.expectation_revision_id==prior.revision_id
    assert (context.subjective_projection is not None)==(classification=="UNEXPECTED")
    with psycopg.connect(dsn,autocommit=True) as conn:
        row=conn.execute("""SELECT reported_context,reported_occasion,reported_completion,
                                   reported_at,comparison_expectation_id
                            FROM predictive_input_admissions WHERE turn_id=%s""",
                         (source.turn_id,)).fetchone()
        assert row[0]==ACTIVITY and row[4]==prior.revision_id
        assert row[1]==row[3].astimezone(timezone.utc).date()-timedelta(
            days=1 if "yesterday" in text.lower() else 0)
    generated=reply(dsn,user,context)
    assert call(dsn,acknowledge_text_delivery,actor(user),generated.response_id).delivery_status=="DELIVERED"


def _observe_recovery(dsn,case,monkeypatch):
    """One normal default-policy range after four delivered turns.

    The report is recorded before the batch is eligible. No per-report job,
    no special scheduler threshold, no later foreground appraisal.
    """
    import psycopg
    from persona_agent import contextual_expectations
    from persona_agent.cognitive_engine import schedule_cognition,run_cognition
    from persona_agent.contextual_expectations import read_expectation
    from persona_agent.conversation import respond_to_text,acknowledge_text_delivery
    from persona_agent.conversation_contracts import ModelReply
    from persona_agent.emotion_state import read_emotion_state
    from test_phase2_cognition import actor,call,platform,claim
    from test_p2f11_predictive_admission import set_enabled,reset
    from test_p2f12_contextual_expectations import available_cognitive_slots,EmptyModel
    from workflow_evidence_helpers import link_memory,invalidate

    eligible=case in ("RECOVERED","RECOVERED_SETBACK","RECOVERED_ABSOLUTE","PENDING")
    user,instance,prior=_setup(dsn,completed=case=="RECOVERED_SETBACK")
    conv=uuid4()
    text="For later review: I finished my violin rehearsal yesterday."
    if case=="RECOVERED_SETBACK":
        text="For later review: I didn't complete my violin rehearsal today."
    if case=="RECOVERED_ABSOLUTE":
        from test_p2f12_contextual_expectations import report
        text="For later review: "+report(2,True,ACTIVITY)
    if case=="AMBIGUOUS":
        text="I couldn't finish it."
    zone=None if case in ("UNKNOWN_ZONE","RECOVERED_ABSOLUTE") else "UTC"
    if case=="DISABLED":
        set_enabled(dsn,user,instance,1,False)
    started=perf_counter_ns()
    if case=="LEGACY_GENERIC":
        # Reproduce pre-upgrade generic stamp using the original ingress
        # contract; restore parser before foreground preparation/worker.
        original=contextual_expectations.parse_activity_report
        with monkeypatch.context() as mp:
            mp.setattr(contextual_expectations,"parse_activity_report",
                       lambda turn_id,text,at,**kwargs: None)
            source=_incoming(dsn,user,instance,text,conv)
        assert contextual_expectations.parse_activity_report is original
    else:
        source=_incoming(dsn,user,instance,text,conv,timezone_name=zone)
    if case=="DISABLED":
        set_enabled(dsn,user,instance,2,True)
    class Gateway:
        calls=0
        prompts=[]
        def generate(self,messages):
            self.calls+=1
            self.prompts.append(messages[0].content)
            return ModelReply(model_id="f33-fixture",text="Noted. Thank you for the update.")
    gateway=Gateway()
    def deliver(source):
        result=call(dsn,respond_to_text,actor(user),source.turn_id,gateway)
        assert call(dsn,acknowledge_text_delivery,actor(user),result.response_id).delivery_status=="DELIVERED"
        return result
    initial=deliver(source)
    assert gateway.calls==1
    assert "Optional subjective presentation" not in gateway.prompts[0]
    assert _counts(dsn,user,instance,source.turn_id)==(0,0,0)
    with psycopg.connect(dsn,autocommit=True) as conn:
        admission=conn.execute("""SELECT reported_context,comparison_expectation_id
                                FROM predictive_input_admissions WHERE turn_id=%s""",
                             (source.turn_id,)).fetchone()
        if case in ("AMBIGUOUS","LEGACY_GENERIC","UNKNOWN_ZONE"):
            assert admission==(None,None)
        elif case=="DISABLED":
            assert admission is None
        else:
            assert admission==(ACTIVITY,prior.revision_id)
    # Default foreground range requires three closed turns plus retained tail.
    with available_cognitive_slots(dsn,user,instance,1):
        assert call(dsn,schedule_cognition,platform(user),conv,instance,1) is None
        if case=="PENDING":
            return dict(case=case,status="PENDING",eligible=True,horizon_elapsed=False,
                        elapsed_ms=None,foreground_calls=1,cognitive_calls=0)
        if case=="RESET":
            reset(dsn,user,instance,1)
        if case=="WITHDRAWN_SOURCE":
            saved=link_memory(dsn,user,instance,conv,source.turn_id)
            invalidate(dsn,user,instance,saved,"RETRACT")
        for text in ("Tell me about clouds.","Explain how a compass works.","How are you?"):
            deliver(_incoming(dsn,user,instance,text,conv))
        before=call(dsn,read_emotion_state,actor(user),instance)
        scheduled=call(dsn,schedule_cognition,platform(user),conv,instance,1)
        assert scheduled is not None
        lease=claim(dsn)
        assert lease.operation_id==scheduled.operation_id
        model=EmptyModel()
        result=call(dsn,run_cognition,lease,model)
        assert not result.replayed and result.end_sequence==3 and model.calls==1
        elapsed=round((perf_counter_ns()-started)/1_000_000,3)
        after=call(dsn,read_emotion_state,actor(user),instance)
        assert after.version==before.version
        current=call(dsn,read_expectation,actor(user),instance,ACTIVITY)
        counts=_counts(dsn,user,instance,source.turn_id)
        if eligible:
            recovered=(counts==(1,1,0) and current is not None
                       and current.version==prior.version+1 and source.turn_id in current.source_turn_ids)
            assert counts in ((0,0,0),(1,1,0))
            with psycopg.connect(dsn,autocommit=True) as conn:
                comparison=conn.execute("""SELECT classification,expectation_revision_id
                              FROM cognitive_expectation_comparisons WHERE outcome_turn_id=%s""",
                            (source.turn_id,)).fetchone()
                if counts[0]:
                    assert comparison==("UNEXPECTED",prior.revision_id)
                assert conn.execute("""SELECT count(*) FROM conversation_responses
                            WHERE turn_id=%s AND delivery_status='DELIVERED'""",
                            (source.turn_id,)).fetchone()==(1,)
            status="RECOVERED" if recovered else "NOT_RECOVERED"
        else:
            assert counts==(0,0,0)
            assert current is None or source.turn_id not in current.source_turn_ids
            status="INCONCLUSIVE" if case in ("AMBIGUOUS","UNKNOWN_ZONE") else "INELIGIBLE"
        return dict(case=case,status=status,eligible=eligible,
                    horizon_elapsed=True,elapsed_ms=elapsed,
                    foreground_calls=gateway.calls,cognitive_calls=model.calls,
                    comparison_count=counts[0],diagnostic_count=counts[1],
                    subjective_output_count=counts[2])


@pytest.mark.parametrize("case",["RECOVERED","RECOVERED_SETBACK","RECOVERED_ABSOLUTE","LEGACY_GENERIC","DISABLED","RESET","WITHDRAWN_SOURCE","AMBIGUOUS","UNKNOWN_ZONE"])
def test_deferred_recovery_and_nonadmission(dsn,case,monkeypatch):
    result=_observe_recovery(dsn,case,monkeypatch)
    assert result["horizon_elapsed"]
    assert result["cognitive_calls"]==1
    if result["eligible"]:
        assert result["status"]=="RECOVERED"


@pytest.mark.skipif(not os.environ.get("P2F33_REPORT"),reason="Set P2F33_REPORT for isolated recovery calibration")
def test_deferred_recovery_report(dsn,monkeypatch):
    """Report a bounded workload, not an accepted recovery rate for F3.2."""
    output=Path(os.environ["P2F33_REPORT"])
    report={
        "schema_version":1,"model_mode":"FIXED_GATEWAY",
        "tested_checkout_sha":subprocess.run(["git","rev-parse","HEAD"],check=True,
                            capture_output=True,text=True).stdout.strip(),
        "horizon":"four delivered turns in one conversation, then one default-policy leased range completes",
        "scope":"author-defined recovery contracts; not independently labeled F3.2 cases",
        "contract_passed":False,"observations":[],
    }
    try:
        for case in ("RECOVERED","RECOVERED_SETBACK","RECOVERED_ABSOLUTE","PENDING","AMBIGUOUS","UNKNOWN_ZONE","LEGACY_GENERIC","DISABLED","RESET","WITHDRAWN_SOURCE"):
            report["observations"].append(_observe_recovery(dsn,case,monkeypatch))
        assert all(r["status"]=="RECOVERED" for r in report["observations"]
                   if r["eligible"] and r["horizon_elapsed"])
        report["contract_passed"]=True
    finally:
        rows=report["observations"]
        eligible=[r for r in rows if r["eligible"] and r["horizon_elapsed"]]
        recovered=sum(r["status"]=="RECOVERED" for r in eligible)
        report["recovery"]={"numerator":recovered,"denominator":len(eligible),
                            "rate":recovered/len(eligible) if eligible else None,
                            "not_recovered":sum(r["status"]=="NOT_RECOVERED" for r in rows),
                            "pending":sum(r["status"]=="PENDING" for r in rows),
                            "inconclusive":sum(r["status"]=="INCONCLUSIVE" for r in rows),
                            "ineligible":sum(r["status"]=="INELIGIBLE" for r in rows)}
        output.parent.mkdir(parents=True,exist_ok=True)
        output.write_text(json.dumps(report,indent=2)+"\n",encoding="utf-8")
