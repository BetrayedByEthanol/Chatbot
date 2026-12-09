"""PostgreSQL collection tests using independent bounded producer buffers."""
from datetime import datetime,timedelta,timezone
from uuid import uuid4

import pytest

psycopg=pytest.importorskip("psycopg")

from persona_agent.diagnostic_collection import (
    collect_diagnostics,inspect_collected_diagnostics,prune_collected_diagnostics,
)
from persona_agent.diagnostics import (
    DiagnosticBuffer,DiagnosticCode,DiagnosticDomain,DiagnosticEvent,
    DiagnosticOutcome,DiagnosticReason,Severity,
)
from persona_agent.inspection import InspectionRole,issue_inspection_session
from persona_agent.runtime import PermissionDenied
from test_p35_f1_inspection import operator,snapshot
from test_phase1_conversation import actor,call,seed


def event(user,instance,**changes):
    values=dict(user_id=user,instance_id=instance,trace_id=uuid4(),
        severity=Severity.INFO,domain=DiagnosticDomain.APPLICATION,
        code=DiagnosticCode.TURN_ADMITTED,outcome=DiagnosticOutcome.SUCCESS,
        reason=DiagnosticReason.COMPLETED)
    values.update(changes)
    return DiagnosticEvent(**values)


def credential(dsn,user,instance):
    return call(dsn,issue_inspection_session,operator(user),instance,
                principal_id=uuid4(),role=InspectionRole.DEVELOPER)


def collect(dsn,user,instance,buffer,**kwargs):
    return call(dsn,collect_diagnostics,operator(user),instance,buffer,**kwargs)


def test_shared_collection_scope_filters_cap_and_no_runtime_mutation(dsn,monkeypatch):
    import persona_agent.diagnostic_collection as module
    monkeypatch.setattr(module,"SCOPE_CAPACITY",3)
    import persona_agent.diagnostics as diagnostics
    class Clock:
        current=datetime.now(timezone.utc)
        @classmethod
        def now(cls,zone):
            cls.current+=timedelta(milliseconds=1)
            return cls.current
    monkeypatch.setattr(diagnostics,"datetime",Clock)
    user,instance,alternate=seed(dsn,two=True)
    foreign,other=seed(dsn)
    token=credential(dsn,user,instance)
    before=snapshot(dsn,user)
    a=DiagnosticBuffer(minimum_level=Severity.TRACE)
    b=DiagnosticBuffer()
    first=event(user,instance)
    trace=uuid4()
    second=event(user,instance,severity=Severity.WARNING,domain=DiagnosticDomain.MEMORY,trace_id=trace)
    third=event(user,instance,domain=DiagnosticDomain.COGNITION)
    fourth=event(user,instance,domain=DiagnosticDomain.MODEL)
    for e in (first,second,event(user,alternate),event(foreign,other)):
        assert a.emit(e)
    assert b.emit(third)
    assert b.emit(fourth)
    one=collect(dsn,user,instance,a)
    assert (one.offered,one.inserted,one.capacity_removed)==(2,2,0)
    assert a.stats().retained==2  # other scopes not acknowledged
    two=collect(dsn,user,instance,b)
    assert (two.offered,two.inserted,two.capacity_removed)==(2,2,1)
    page=call(dsn,inspect_collected_diagnostics,token.token,instance)
    assert {r.event for r in page.records}=={second,third,fourth}
    assert call(dsn,inspect_collected_diagnostics,token.token,instance,limit=1).truncated
    filtered=call(dsn,inspect_collected_diagnostics,token.token,instance,
                  minimum_level=Severity.WARNING,domain=DiagnosticDomain.MEMORY,trace_id=trace)
    assert tuple(r.event for r in filtered.records)==(second,)
    assert not call(dsn,inspect_collected_diagnostics,token.token,instance,trace_id=uuid4()).records
    with pytest.raises(PermissionDenied):
        call(dsn,inspect_collected_diagnostics,token.token,alternate)
    with pytest.raises(PermissionDenied):
        collect(dsn,user,other,a)
    with pytest.raises(PermissionDenied):
        call(dsn,collect_diagnostics,actor(user),instance,a)
    assert snapshot(dsn,user)==before


def test_commit_before_acknowledge_retry_and_expiry(dsn,monkeypatch):
    user,instance=seed(dsn)
    token=credential(dsn,user,instance)
    buffer=DiagnosticBuffer()
    assert buffer.emit(event(user,instance))
    def crash(ids):
        raise RuntimeError("synthetic post-commit interruption")
    with monkeypatch.context() as patch:
        patch.setattr(buffer,"_acknowledge_collection",crash)
        with pytest.raises(RuntimeError,match="synthetic post-commit interruption"):
            collect(dsn,user,instance,buffer)
    assert buffer.stats().retained==1
    assert len(call(dsn,inspect_collected_diagnostics,token.token,instance).records)==1
    result=collect(dsn,user,instance,buffer)
    assert (result.offered,result.inserted,result.skipped)==(1,0,1)
    assert buffer.stats().retained==0
    with psycopg.connect(dsn,autocommit=True) as conn:
        conn.execute("""UPDATE collected_diagnostics SET
            recorded_at=clock_timestamp()-interval '20 minutes',
            expires_at=clock_timestamp()-interval '10 minutes'
            WHERE user_id=%s AND instance_id=%s""",(user,instance))
    assert not call(dsn,inspect_collected_diagnostics,token.token,instance).records
    foreign,other=seed(dsn)
    foreign_buffer=DiagnosticBuffer()
    assert foreign_buffer.emit(event(foreign,other))
    collect(dsn,foreign,other,foreign_buffer)
    with psycopg.connect(dsn,autocommit=True) as conn:
        conn.execute("""UPDATE collected_diagnostics SET
            recorded_at=clock_timestamp()-interval '20 minutes',
            expires_at=clock_timestamp()-interval '10 minutes' WHERE user_id=%s""",(foreign,))
    assert call(dsn,prune_collected_diagnostics,operator(user),limit=1)==1
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT count(*) FROM collected_diagnostics WHERE user_id=%s",(foreign,)).fetchone()==(1,)


def test_failed_transfer_preserves_local_batch(dsn):
    user,instance=seed(dsn)
    buffer=DiagnosticBuffer()
    assert buffer.emit(event(user,instance))
    collect(dsn,user,instance,buffer)
    assert buffer.emit(event(user,instance))
    # A deliberately contended collector lock cannot consume the buffer or
    # become a persona transaction. The maintenance path has a lock timeout.
    with psycopg.connect(dsn,autocommit=True) as conn:
        with conn.transaction():
            conn.execute("SELECT 1 FROM diagnostic_collection_scopes WHERE user_id=%s AND instance_id=%s FOR UPDATE",
                         (user,instance))
            with pytest.raises(psycopg.errors.LockNotAvailable):
                collect(dsn,user,instance,buffer)
            assert buffer.stats().retained==1
    assert collect(dsn,user,instance,buffer).inserted==1
