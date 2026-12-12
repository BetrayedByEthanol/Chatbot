"""Real scoped live-store retention, late collector fences and operator controls."""
from dataclasses import replace
from datetime import datetime,timedelta,timezone
from io import StringIO
from uuid import UUID,uuid4
import json

import pytest
psycopg=pytest.importorskip("psycopg")

from persona_agent.admin_configuration import LocalConfigurationAuthority
from persona_agent.diagnostic_retention import (read_diagnostic_retention,preview_diagnostic_retention,
    apply_diagnostic_retention,read_diagnostic_retention_receipt)
from persona_agent.diagnostic_retention_contracts import ApproveDiagnosticRetention,EraseCollectedDiagnostics
from persona_agent.diagnostic_collection import inspect_collected_diagnostics,prune_collected_diagnostics,tail_collected_diagnostics
from persona_agent.diagnostics import DiagnosticBuffer
from persona_agent.local_admin_core import DiagnosticRetentionAdmin,ClientError
from persona_agent.runtime import PermissionDenied,VersionConflict,IdempotencyConflict
from persona_agent.admin_cli import main
from persona_agent.application_host import AuthenticatedTextApplication
from test_p35_f1b_collection import event,credential,collect
from test_p35_f1_inspection import operator,snapshot
from test_phase1_conversation import seed,call,actor,FakeGateway
from test_mvp07a_application import provision,invoke

def approved_policy():
    return ApproveDiagnosticRetention(action="APPROVE_DIAGNOSTIC_RETENTION",request_id=uuid4(),
        expected_revision=0,max_age_seconds=120,policy_ref=uuid4(),inventory_ref=uuid4(),authorization_ref=uuid4())

def erase(policy,through,*,revision=1):
    return EraseCollectedDiagnostics(action="ERASE_COLLECTED_DIAGNOSTICS",request_id=uuid4(),
        expected_revision=revision,policy_ref=policy.policy_ref,inventory_ref=policy.inventory_ref,
        authorization_ref=uuid4(),through=through)

def confirm(dsn,auth,cmd):
    p=call(dsn,preview_diagnostic_retention,auth,cmd)
    assert p["eligible"],p
    return call(dsn,apply_diagnostic_retention,auth,cmd,confirmed_sha256=p["approval_sha256"])

def clock(dsn):
    with psycopg.connect(dsn,autocommit=True) as conn:
        return conn.execute("SELECT clock_timestamp()").fetchone()[0]

def row_count(dsn,user,instance):
    with psycopg.connect(dsn,autocommit=True) as conn:
        return conn.execute("SELECT count(*) FROM collected_diagnostics WHERE user_id=%s AND instance_id=%s",
                            (user,instance)).fetchone()[0]

def test_policy_shortens_expiry_and_exact_cutoff_blocks_replayed_and_late_collection(dsn,monkeypatch):
    import persona_agent.diagnostics as diagnostics
    uid,iid,sibling=seed(dsn,two=True)
    other,other_iid=seed(dsn)
    token=credential(dsn,uid,iid)
    auth=LocalConfigurationAuthority(uid,iid,uuid4())
    base=clock(dsn)
    class Clock:
        current=base
        @classmethod
        def now(cls,zone):
            return cls.current.astimezone(zone)
    monkeypatch.setattr(diagnostics,"datetime",Clock)
    def emit(buffer,user,instance,age):
        Clock.current=base-timedelta(seconds=age)
        assert buffer.emit(event(user,instance))
    original=DiagnosticBuffer()
    late=DiagnosticBuffer()
    emit(original,uid,iid,240)
    emit(original,uid,iid,30)
    # Commit then lose the local acknowledgment, so both original records
    # will be retried after policy/erasure. The owner must fence the replay.
    def interrupted(ids):
        raise RuntimeError("synthetic acknowledgment loss")
    with monkeypatch.context() as patch:
        patch.setattr(original,"_acknowledge_collection",interrupted)
        with pytest.raises(RuntimeError,match="acknowledgment loss"):
            collect(dsn,uid,iid,original)
    emit(late,uid,iid,20)
    emit(late,uid,iid,5)
    for u,i in ((uid,sibling),(other,other_iid)):
        independent=DiagnosticBuffer()
        emit(independent,u,i,240)
        assert collect(dsn,u,i,independent).inserted==1
    assert row_count(dsn,uid,iid)==2
    initial=call(dsn,read_diagnostic_retention,auth)
    assert initial["head"]["retention_revision"]==0 and initial["head"]["retention_max_age_seconds"] is None
    policy=approved_policy()
    preview=call(dsn,preview_diagnostic_retention,auth,policy)
    assert preview["observed_affected_count"]==2 and preview["eligible"]
    assert row_count(dsn,uid,iid)==2
    assert not preview["propagation_complete"] and not preview["external_references_verified"]
    assert not preview["memory_erasure_confirmed"]
    for wrong in (actor(uid),replace(auth,instance_id=other_iid)):
        with pytest.raises(PermissionDenied):
            call(dsn,preview_diagnostic_retention,wrong,policy)
    with pytest.raises(PermissionDenied):
        call(dsn,apply_diagnostic_retention,replace(auth,instance_id=sibling),policy,
             confirmed_sha256=preview["approval_sha256"])
    with pytest.raises(PermissionDenied):
        call(dsn,apply_diagnostic_retention,auth,policy,confirmed_sha256="0"*64)
    before=snapshot(dsn,uid)
    r=confirm(dsn,auth,policy)
    assert r["revision"]==1 and r["shortened_count"]==2 and r["deleted_count"]==0
    assert r["policy_enforced_in_live_store"] and not r["live_store_erasure_committed"]
    after=snapshot(dsn,uid)
    assert after[:2]==before[:2] and after[3:]==before[3:] and after[2][0]==before[2][0]+1
    assert call(dsn,apply_diagnostic_retention,auth,policy,confirmed_sha256=preview["approval_sha256"])["replayed"]
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("""SELECT extract(epoch FROM expires_at-recorded_at)::int
                    FROM collected_diagnostics WHERE user_id=%s AND instance_id=%s ORDER BY recorded_at""",
                    (uid,iid)).fetchall()==[(120,),(120,)]
    page=call(dsn,inspect_collected_diagnostics,token.token,iid)
    assert len(page.records)==1
    assert call(dsn,prune_collected_diagnostics,operator(uid),limit=10)==1
    assert row_count(dsn,uid,iid)==1
    cutoff=base-timedelta(seconds=10)
    command=erase(policy,cutoff)
    bad=command.model_copy(update={"policy_ref":uuid4()})
    bad_preview=call(dsn,preview_diagnostic_retention,auth,bad)
    assert bad_preview["blocker"]=="APPROVED_POLICY_AND_INVENTORY_REQUIRED"
    with pytest.raises(VersionConflict):
        call(dsn,apply_diagnostic_retention,auth,bad,confirmed_sha256=bad_preview["approval_sha256"])
    future=command.model_copy(update={"through":base+timedelta(days=1)})
    assert call(dsn,preview_diagnostic_retention,auth,future)["blocker"]=="CUTOFF_IN_FUTURE"
    r2=confirm(dsn,auth,command)
    assert r2["deleted_count"]==1 and r2["revision"]==2 and r2["live_store_erasure_committed"]
    assert not r2["memory_erasure_confirmed"] and not r2["propagation_complete"]
    assert row_count(dsn,uid,iid)==0
    assert row_count(dsn,uid,sibling)==row_count(dsn,other,other_iid)==1
    assert original.stats().retained==2  # no process-buffer erasure claim
    replayed=collect(dsn,uid,iid,original)
    assert (replayed.offered,replayed.inserted,replayed.skipped)==(2,0,2)
    delayed=collect(dsn,uid,iid,late)
    assert (delayed.offered,delayed.inserted,delayed.skipped)==(2,1,1)
    assert row_count(dsn,uid,iid)==1
    tail=call(dsn,tail_collected_diagnostics,token.token,iid,after=0)
    assert tail.high_watermark==3 and tail.unavailable_collected==2 and len(tail.records)==1
    assert tail.records[0]["recorded_at"]>cutoff
    assert call(dsn,read_diagnostic_retention_receipt,auth,policy.request_id)["current_revision"]==2
    with pytest.raises(PermissionDenied):
        call(dsn,read_diagnostic_retention_receipt,replace(auth,principal_id=uuid4()),command.request_id)
    changed=command.model_copy(update={"authorization_ref":uuid4()})
    changed_preview=call(dsn,preview_diagnostic_retention,auth,changed)
    with pytest.raises(IdempotencyConflict):
        call(dsn,apply_diagnostic_retention,auth,changed,confirmed_sha256=changed_preview["approval_sha256"])
    stale=command.model_copy(update={"request_id":uuid4()})
    stale_preview=call(dsn,preview_diagnostic_retention,auth,stale)
    assert stale_preview["blocker"]=="REVISION_CHANGED"
    with pytest.raises(VersionConflict):
        call(dsn,apply_diagnostic_retention,auth,stale,confirmed_sha256=stale_preview["approval_sha256"])
    extend=policy.model_copy(update={"request_id":uuid4(),"expected_revision":2,"max_age_seconds":180})
    assert call(dsn,preview_diagnostic_retention,auth,extend)["blocker"]=="RETENTION_EXTENSION_NOT_SUPPORTED"
    retreat=erase(policy,cutoff-timedelta(seconds=1),revision=2)
    assert call(dsn,preview_diagnostic_retention,auth,retreat)["blocker"]=="CUTOFF_NOT_ADVANCING"
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("""SELECT e.event_type FROM events e JOIN outbox o USING(event_id)
                    WHERE e.event_id=%s""",(UUID(r2["event_id"]),)).fetchone()==("diagnostic.retention.changed.v1",)
        with pytest.raises(psycopg.Error):
            conn.execute("DELETE FROM diagnostic_retention_receipts WHERE user_id=%s AND instance_id=%s",(uid,iid))
        with pytest.raises(psycopg.Error):
            conn.execute("""UPDATE diagnostic_collection_scopes SET retention_revision=0,
                retention_max_age_seconds=NULL,erased_through=NULL WHERE user_id=%s AND instance_id=%s""",(uid,iid))
        with pytest.raises(psycopg.Error):
            conn.execute("""UPDATE diagnostic_collection_scopes SET retention_revision=3
                    WHERE user_id=%s AND instance_id=%s""",(uid,iid))
    assert call(dsn,read_diagnostic_retention,auth)["head"]["retention_revision"]==2

def test_native_and_cli_exact_scoped_policy_and_memory_pending(dsn):
    from test_p35_f7c3_retention_review import pending
    uid,iid=seed(dsn)
    app=AuthenticatedTextApplication(dsn,FakeGateway())
    cred,_,saved,_=pending(dsn,uid,iid,app)
    assert invoke(app,cred,"diagnostic-retention-apply")["code"]=="INVALID_REQUEST"
    auth=LocalConfigurationAuthority(uid,iid,uuid4())
    env={"PERSONA_ADMIN_DSN":dsn,"PERSONA_ADMIN_USER_ID":str(uid),
         "PERSONA_ADMIN_INSTANCE_ID":str(iid),"PERSONA_ADMIN_PRINCIPAL_ID":str(auth.principal_id)}
    client=DiagnosticRetentionAdmin(env)
    assert client.read()["head"]["retention_revision"]==0
    policy=approved_policy()
    p=client.prepare(policy.action,0,policy.policy_ref,policy.inventory_ref,policy.authorization_ref,value=policy.max_age_seconds)
    assert client.pending.digest==p["approval_sha256"]
    request_id=client.pending.request_id
    detached=client.pending.change
    detached["max_age_seconds"]=900
    assert client.pending.change["max_age_seconds"]==120
    with pytest.raises(ClientError):
        client.apply()
    receipt=client.apply(confirmed=True)
    assert client.apply(confirmed=True)["replayed"]
    client.discard()
    assert client.receipt(request_id)["event_id"]==receipt["event_id"]
    def cli(args,body=""):
        out,err=StringIO(),StringIO()
        assert main(args,env=env,stdin=StringIO(body),stdout=out,stderr=err)==0,err.getvalue()
        return json.loads(out.getvalue())
    assert cli(["diagnostic-retention-show"])["head"]["retention_revision"]==1
    command=erase(policy,clock(dsn))
    draft=cli(["diagnostic-retention-preview"],command.model_dump_json())
    assert draft["eligible"]
    result=cli(["diagnostic-retention-apply","--confirm",draft["approval_sha256"]],command.model_dump_json())
    assert result["revision"]==2 and result["deleted_count"]==0
    assert cli(["diagnostic-retention-receipt","--request",str(command.request_id)])["event_id"]==result["event_id"]
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT status FROM memory_erasure_requests WHERE memory_id=%s",
                            (saved.memory_id,)).fetchone()==("PENDING_RETENTION_REVIEW",)
        assert conn.execute("SELECT count(*) FROM memory_revisions WHERE memory_id=%s",
                            (saved.memory_id,)).fetchone()==(2,)

def test_collector_after_concurrent_erasure_cannot_reinsert(dsn,monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    import persona_agent.diagnostic_retention as owner
    uid,iid=seed(dsn)
    auth=LocalConfigurationAuthority(uid,iid,uuid4())
    policy=approved_policy()
    confirm(dsn,auth,policy)
    pending=DiagnosticBuffer()
    assert pending.emit(event(uid,iid))
    cutoff=clock(dsn)
    # Source time is genuine buffer time; use exact source-record timestamp
    # if clocks differ, never manufacture a future cutoff.
    record,_=pending._collection_batch(uid,iid,1)[0]
    assert record.recorded_at<=cutoff
    command=erase(policy,cutoff)
    preview=call(dsn,preview_diagnostic_retention,auth,command)
    held,release,started=Event(),Event(),Event()
    original=owner._event
    def pause(*args,**kwargs):
        held.set()
        if not release.wait(5):
            raise AssertionError("test erasure barrier expired")
        return original(*args,**kwargs)
    monkeypatch.setattr(owner,"_event",pause)
    def collect_late():
        started.set()
        return collect(dsn,uid,iid,pending)
    with ThreadPoolExecutor(max_workers=2) as pool:
        applying=pool.submit(call,dsn,apply_diagnostic_retention,auth,command,
                             confirmed_sha256=preview["approval_sha256"])
        try:
            assert held.wait(3)
            collecting=pool.submit(collect_late)
            assert started.wait(1)
        finally:
            release.set()
        assert applying.result(timeout=5)["live_store_erasure_committed"]
        result=collecting.result(timeout=5)
        assert (result.offered,result.inserted,result.skipped)==(1,0,1)
    assert row_count(dsn,uid,iid)==0
