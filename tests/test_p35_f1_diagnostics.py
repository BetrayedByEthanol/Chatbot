"""Provider-free diagnostics contracts, also run in the no-driver suite."""
from dataclasses import asdict,replace
from uuid import uuid4

import pytest

from persona_agent.diagnostics import (
    DiagnosticBuffer,DiagnosticCode,DiagnosticDomain,DiagnosticEvent,
    DiagnosticOutcome,DiagnosticReason,Severity,emit_diagnostic,
)


def event(**changes):
    values=dict(user_id=uuid4(),instance_id=uuid4(),trace_id=uuid4(),
        severity=Severity.INFO,domain=DiagnosticDomain.APPLICATION,
        code=DiagnosticCode.TURN_ADMITTED,outcome=DiagnosticOutcome.SUCCESS,
        reason=DiagnosticReason.COMPLETED)
    values.update(changes)
    return DiagnosticEvent(**values)


def test_strict_metadata_and_failure_boundary(monkeypatch):
    secret="sk-do-not-log-private-token"
    e=event()
    for field in ("reason","domain","severity","code","outcome","event_id","profile_id"):
        with pytest.raises(ValueError) as error:
            replace(e,**{field:secret})
        assert secret not in str(error.value)
    with pytest.raises(ValueError):
        replace(e,profile_revision=1)
    with pytest.raises(ValueError):
        replace(e,profile_id=uuid4(),profile_revision=True)
    b=DiagnosticBuffer()
    assert not emit_diagnostic(b,**asdict(e),payload=secret)
    assert not emit_diagnostic(b,**{**asdict(e),"reason":secret})
    assert b.stats().retained==0
    class Failing:
        def emit(self,item):
            raise AssertionError("unapproved sink must not be invoked")
    assert not emit_diagnostic(Failing(),**asdict(e))
    def fail(item):
        raise RuntimeError(secret)
    with monkeypatch.context() as patch:
        patch.setattr(b,"emit",fail)
        assert not emit_diagnostic(b,**asdict(e))
    assert b.emit(e)
    assert secret not in repr(b.read(e.user_id,e.instance_id))


def test_filter_scope_capacity_and_levels():
    b=DiagnosticBuffer(capacity=3,minimum_level=Severity.INFO)
    one=event()
    two=replace(one,domain=DiagnosticDomain.MEMORY,severity=Severity.WARNING)
    other=replace(one,instance_id=uuid4())
    foreign=replace(one,user_id=uuid4())
    assert not b.emit(replace(one,severity=Severity.DEBUG))
    assert b.emit(one)
    assert b.emit(two)
    assert b.emit(other)
    assert b.emit(foreign)
    assert b.stats().retained==3 and b.stats().dropped_capacity==1
    assert b.read(one.user_id,one.instance_id).records[0].event==two
    assert len(b.read(one.user_id,one.instance_id).records)==1
    assert not b.read(one.user_id,one.instance_id,domain=DiagnosticDomain.APPLICATION).records
    assert not b.read(one.user_id,one.instance_id,trace_id=uuid4()).records
    b.set_minimum_level(Severity.TRACE)
    assert b.emit(replace(one,severity=Severity.TRACE))
    assert b.read(one.user_id,one.instance_id,minimum_level=Severity.WARNING).records==()
    assert len(b.read(one.user_id,one.instance_id,limit=1).records)==1
    with pytest.raises(ValueError):
        b.read(one.user_id,one.instance_id,limit=201)


def test_retention_and_nonblocking_busy_drop(monkeypatch):
    import persona_agent.diagnostics as module
    now=[100.0]
    monkeypatch.setattr(module,"monotonic",lambda:now[0])
    b=DiagnosticBuffer(capacity=2,retention_seconds=10)
    e=event()
    assert b.emit(e)
    with b._lock:
        assert not b.emit(e)
    assert b.stats().dropped_busy==1
    now[0]+=10
    assert not b.read(e.user_id,e.instance_id).records
    assert b.stats().expired==1
    assert b.emit(e)
    assert b.emit(e)
    assert b.read(e.user_id,e.instance_id,limit=1).truncated


def test_collection_batch_acknowledges_only_exact_scope_and_preserves_arrivals():
    b=DiagnosticBuffer(capacity=10,retention_seconds=60)
    first=event()
    other=replace(first,instance_id=uuid4())
    assert b.emit(first)
    assert b.emit(other)
    batch=b._collection_batch(first.user_id,first.instance_id,1)
    assert len(batch)==1
    record,expiry=batch[0]
    assert (expiry-record.recorded_at).total_seconds()==60
    assert b.emit(first)
    b._acknowledge_collection([record.record_id])
    assert len(b.read(first.user_id,first.instance_id).records)==1
    assert len(b.read(other.user_id,other.instance_id).records)==1


def test_explicit_consent_contract_rejects_untrusted_scope_and_coercion():
    from pydantic import ValidationError
    from persona_agent.application_contracts import ApplicationEnvelope
    payload=dict(action="approve_inspection",request_id=str(uuid4()),principal_id=str(uuid4()),
                 role="DEVELOPER",content_scope="MODEL_IO",ttl_seconds=900)
    envelope=ApplicationEnvelope.model_validate({"token":"secret","request":payload})
    assert not envelope.request.private_export and not envelope.request.private_capture
    for change in ({"user_id":str(uuid4())},{"instance_id":str(uuid4())},
                   {"ttl_seconds":"900"},{"ttl_seconds":901},{"private_capture":"true"},
                   {"role":"SUPERUSER"},{"content_scope":"ANY"},{"capture_payload":"secret"}):
        with pytest.raises(ValidationError):
            ApplicationEnvelope.model_validate({"token":"secret","request":{**payload,**change}})
