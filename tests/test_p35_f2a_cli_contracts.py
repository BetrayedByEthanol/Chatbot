"""Provider-free CLI and diagnostic envelope contracts; no driver required."""
from dataclasses import replace
from datetime import datetime,timezone
import io
import json
from uuid import uuid4

import pytest

from persona_agent.developer_cli import (
    STATE_VIEWS,UsageError,_goal_tree,_validate,_write,build_parser,main,
)
from persona_agent.diagnostics import (
    DiagnosticBuffer,DiagnosticCode,DiagnosticDomain,DiagnosticEvent,
    DiagnosticOutcome,DiagnosticReason,DiagnosticRoute,DiagnosticSpan,Severity,
)


def test_cli_arguments_and_no_credential_echo():
    secret="secret-never-echo-this"
    for args in (["--token",secret],["trace","--turn",secret],
                 ["inspect","unknown",secret],["debug","--after","-1"],
                 ["debug","--interval","nan"],["debug","--limit","201"]):
        out,err=io.StringIO(),io.StringIO()
        assert main(args,env={},stdout=out,stderr=err)==2
        assert secret not in out.getvalue()+err.getvalue()
    for args in (["inspect","goals","--turn",str(uuid4())],
                 ["inspect","emotions","--limit","20"],["inspect","context"],
                 ["inspect","memory","--tree"],["inspect","events","--before",
                  f"2026-12-09T12:00:00+00:00|{uuid4()}"]):
        with pytest.raises(UsageError):
            _validate(build_parser().parse_args(args))
    parsed=build_parser().parse_args(["debug","--follow","--domain","model","--level","debug"])
    assert parsed.domain=="MODEL" and parsed.level=="DEBUG"
    assert parsed.follow


def test_canonical_output_and_bounded_goal_tree():
    parent,child,orphan,missing=uuid4(),uuid4(),uuid4(),uuid4()
    page={"records":[{"goal_id":child,"parent_goal_id":parent,"depth":1},
                     {"goal_id":orphan,"parent_goal_id":missing,"depth":2},
                     {"goal_id":parent,"parent_goal_id":None,"depth":0}],
          "next_before":None,"truncated":False}
    tree=_goal_tree(page)
    nodes={r["goal_id"]:r for r in tree["records"]}
    assert tree["tree_is_page_only"] and nodes[child]["page_depth"]==1
    assert nodes[orphan]["parent_outside_page"] and nodes[orphan]["depth"]==2
    assert len(nodes)==3
    value={"at":datetime.now(timezone.utc),"id":uuid4(),"label":"a\x1b[2J\n"}
    text,json_out=io.StringIO(),io.StringIO()
    _write(value,"text",text)
    _write(value,"json",json_out)
    assert "\x1b" not in text.getvalue()+json_out.getvalue()
    assert json.loads(json_out.getvalue())["label"]==value["label"]
    assert str(value["id"]) in text.getvalue()


def test_measurement_envelope_and_span_reject_untyped_payload():
    buffer=DiagnosticBuffer(minimum_level=Severity.TRACE)
    span=DiagnosticSpan(buffer,uuid4(),uuid4(),uuid4(),uuid4())
    assert span.matches(span.user_id,span.instance_id,span.turn_id)
    assert not span.matches(span.user_id,uuid4(),span.turn_id)
    assert span.observe(DiagnosticDomain.MODEL,DiagnosticCode.INFERENCE_FINISHED,
        route=DiagnosticRoute.MODEL,duration_ms=12,message_count=3,context_chars=100)
    record=buffer.read(span.user_id,span.instance_id).records[0].event
    assert record.duration_ms==12 and record.message_count==3 and record.context_chars==100
    for changes in ({"route":"private secret"},{"duration_ms":-1},{"message_count":True},
                    {"context_chars":2**31},{"duration_ms":"12"}):
        with pytest.raises(ValueError):
            replace(record,**changes)
    assert not span.observe(DiagnosticDomain.MODEL,DiagnosticCode.INFERENCE_FINISHED,
                            prompt="private content")
    assert buffer.stats().retained==1
