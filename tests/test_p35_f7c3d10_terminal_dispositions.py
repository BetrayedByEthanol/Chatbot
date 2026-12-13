"""Reserved payload/terminal behavior only; every activation probe rolls back."""
from uuid import uuid4

import pytest
psycopg=pytest.importorskip("psycopg")
from psycopg.rows import dict_row

import persona_agent.event_delivery as delivery
from persona_agent.memory_journal import read_memory_journal_history,_journal_history,_retired_delivery_history
from persona_agent.memory_removal import _audit_activation_guards,_fk_contract
from persona_agent.memory_restore import _snapshot
from persona_agent.runtime import PermissionDenied
from test_p35_f7c3d4_memory_erasure_preparation import fixture,withdraw_all,preview,apply
from test_p35_f7c3d9_journal_disposition import _RETIRE
from test_p35_f1_inspection import snapshot
from test_phase1_conversation import seed,call,actor


_CLEAR="""UPDATE events SET memory_payload_state='CLEARED',payload=NULL,payload_ref=NULL,
    memory_payload_disposition_ref=%s WHERE event_id=%s"""
_TERMINAL="""UPDATE event_deliveries SET status='RETIRED',retired_from_status=status,
    retirement_disposition_ref=%s WHERE delivery_id=%s"""
_OUTBOX="""UPDATE outbox SET retirement_disposition_ref=%s WHERE event_id=%s"""


def check_violation(conn,sql,args,name):
    with pytest.raises(psycopg.errors.CheckViolation) as exc,conn.transaction():
        conn.execute(sql,args)
    assert exc.value.diag.constraint_name==name


def test_reviewed_payload_and_terminal_disposition_guards(dsn,monkeypatch):
    uid,iid=seed(dsn)
    _,_,auth,source,saved,change=fixture(dsn,uid,iid)
    change=withdraw_all(dsn,auth,saved,change)
    assert apply(dsn,auth,change,preview(dsn,auth,change))["identity_reserved"]
    mid,eid=saved.memory_id,saved.event_id
    original=call(dsn,read_memory_journal_history,auth,mid,eid)
    assert original.replay_state=="LIVE" and original.payload_state=="PRESENT"
    assert original.payload_shape_matches and original.payload_present
    assert call(dsn,read_memory_journal_history,auth,mid,source.event_id).payload_shape_matches
    with pytest.raises(PermissionDenied):
        call(dsn,read_memory_journal_history,auth,mid,eid,delivery_id=uuid4())
    before=snapshot(dsn,uid)
    with psycopg.connect(dsn,autocommit=True,row_factory=dict_row) as conn:
        with conn.transaction(force_rollback=True):
            conn.execute("SET LOCAL lock_timeout='2s'")
            with conn.cursor() as cur:
                assert _audit_activation_guards(cur) and _fk_contract(cur)["matches"]
            later=conn.execute("SELECT event_id FROM memory_revisions WHERE memory_id=%s AND version=2",
                               (mid,)).fetchone()["event_id"]
            with conn.cursor() as cur:
                assert _journal_history(cur,uid,iid,mid,later).payload_shape_matches
            # Reconcile the synthetic outbox to pending before retiring,
            # and pin both dispatch candidates ahead of unrelated streams.
            conn.execute("""UPDATE outbox SET dispatched_at=NULL,created_at='-infinity'::timestamptz
                            WHERE event_id=ANY(%s::uuid[])""",([eid,later],))
            consumers=["f7c3d10-"+uuid4().hex for _ in range(5)]
            ids=[uuid4() for _ in consumers]
            later_ids=[uuid4() for _ in consumers[:2]]
            statuses=("PENDING","DEFERRED","FAILED","RETRY_PENDING","PROCESSED")
            for name,did,status in zip(consumers,ids,statuses):
                conn.execute("INSERT INTO event_consumers(consumer_id) VALUES(%s)",(name,))
                conn.execute("""INSERT INTO event_deliveries(delivery_id,event_id,consumer_id,status,processed_at)
                    VALUES(%s,%s,%s,%s,CASE WHEN %s='PROCESSED' THEN clock_timestamp() END)""",
                    (did,eid,name,status,status))
            for name,did in zip(consumers[:2],later_ids):
                conn.execute("INSERT INTO event_deliveries(delivery_id,event_id,consumer_id) VALUES(%s,%s,%s)",
                             (did,later,name))
            event_ref,payload_ref,outbox_ref=uuid4(),uuid4(),uuid4()
            # Prior retirement guard remains active independently.
            check_violation(conn,_RETIRE,(mid,event_ref,eid),"memory_journal_retirement_activation_disabled")
            conn.execute("ALTER TABLE events DROP CONSTRAINT memory_journal_retirement_activation_disabled")
            # Unsupported extra field is not silently discarded even on a
            # known event type; use a nested rollback-only synthetic probe.
            with conn.transaction(force_rollback=True):
                conn.execute("""UPDATE events SET payload=payload||'{"unknown_field":"synthetic"}'::jsonb
                                WHERE event_id=%s""",(eid,))
                conn.execute(_RETIRE,(mid,event_ref,eid))
                with conn.cursor() as cur:
                    assert not _journal_history(cur,uid,iid,mid,eid).payload_shape_matches
                conn.execute("ALTER TABLE events DROP CONSTRAINT memory_journal_payload_activation_disabled")
                with pytest.raises(psycopg.Error,match="reviewed payload"),conn.transaction():
                    conn.execute(_CLEAR,(payload_ref,eid))
            conn.execute(_RETIRE,(mid,event_ref,eid))
            check_violation(conn,_CLEAR,(payload_ref,eid),"memory_journal_payload_activation_disabled")
            check_violation(conn,_TERMINAL,(uuid4(),ids[0]),"memory_delivery_terminal_activation_disabled")
            check_violation(conn,_OUTBOX,(outbox_ref,eid),"memory_outbox_terminal_activation_disabled")
            # Explicitly drop only the three independent guards in this
            # rollback fixture; all shape and lineage triggers stay on.
            for table,guard in (
                ("events","memory_journal_payload_activation_disabled"),
                ("event_deliveries","memory_delivery_terminal_activation_disabled"),
                ("outbox","memory_outbox_terminal_activation_disabled"),
            ):
                conn.execute(f"ALTER TABLE {table} DROP CONSTRAINT {guard}")
            with conn.cursor() as cur:
                _,blockers=_snapshot(cur,auth)
                assert "AUDIT_ACTIVATION_GUARDS_NOT_VERIFIED" in blockers
            # No partial clearing, rewrite of original event identity,
            # reuse of the parent disposition, or clearing a LIVE event.
            for sql,args in (
                ("UPDATE events SET memory_payload_state='CLEARED',memory_payload_disposition_ref=%s WHERE event_id=%s",
                 (payload_ref,eid)),
                (_CLEAR,(event_ref,eid)),
                (_CLEAR,(uuid4(),later)),
                ("UPDATE events SET payload=NULL WHERE event_id=%s",(eid,)),
            ):
                with pytest.raises(psycopg.Error),conn.transaction():
                    conn.execute(sql,args)
            conn.execute(_CLEAR,(payload_ref,eid))
            with conn.cursor() as cur:
                cleared=_journal_history(cur,uid,iid,mid,eid)
            assert cleared.payload_state=="CLEARED" and cleared.payload_disposition_ref==payload_ref
            assert not cleared.payload_present and not cleared.payload_ref_present and not cleared.payload_shape_matches
            assert not cleared.content_deleted and not cleared.disposition_complete
            with pytest.raises(psycopg.Error),conn.transaction():
                conn.execute("UPDATE events SET payload='{}'::jsonb WHERE event_id=%s",(eid,))
            # Exercise the source input schema separately. Raw turn remains.
            conn.execute(_RETIRE,(mid,uuid4(),source.event_id))
            conn.execute(_CLEAR,(uuid4(),source.event_id))
            with conn.cursor() as cur:
                assert _journal_history(cur,uid,iid,mid,source.event_id).payload_state=="CLEARED"
            assert conn.execute("SELECT input_text FROM conversation_turns WHERE turn_id=%s",
                                (source.turn_id,)).fetchone()["input_text"]
            # Admin retraction schema also clears only via its own lineage.
            with conn.transaction(force_rollback=True):
                conn.execute(_RETIRE,(mid,uuid4(),later))
                conn.execute(_CLEAR,(uuid4(),later))
                with conn.cursor() as cur:
                    assert _journal_history(cur,uid,iid,mid,later).payload_state=="CLEARED"
            monkeypatch.setattr(delivery,"_boundary",lambda connection: None)
            assert delivery.claim_delivery(conn,consumer_id=consumers[0],worker_id="terminal-test") is None
            assert delivery.claim_delivery(conn,consumer_id=consumers[1],worker_id="terminal-test") is None
            delivery.dispatch_outbox(conn,limit=1)
            assert conn.execute("SELECT dispatched_at FROM outbox WHERE event_id=%s",
                                (later,)).fetchone()["dispatched_at"] is None
            for sql,args in (
                (_TERMINAL,(uuid4(),ids[-1])), # real processed evidence
                (_TERMINAL,(uuid4(),later_ids[0])), # live event
                (_TERMINAL,(event_ref,ids[0])),
                ("UPDATE event_deliveries SET status='RETIRED',retired_from_status=status,"
                 "retirement_disposition_ref=%s,attempt_count=attempt_count+1 WHERE delivery_id=%s",
                 (uuid4(),ids[0])),
                (_OUTBOX,(event_ref,eid)),(_OUTBOX,(uuid4(),later)),
            ):
                with pytest.raises(psycopg.Error),conn.transaction():
                    conn.execute(sql,args)
            first_ref=uuid4()
            conn.execute(_TERMINAL,(first_ref,ids[0]))
            with conn.cursor() as cur:
                now=_journal_history(cur,uid,iid,mid,eid)
                exact=_retired_delivery_history(cur,now,ids[0])
                assert exact.retirement_disposition_ref==first_ref
                assert exact.retired_from_status=="PENDING" and not exact.processing_confirmed
                with pytest.raises(PermissionDenied):
                    _retired_delivery_history(cur,now,uuid4())
            assert delivery.claim_delivery(conn,consumer_id=consumers[1],worker_id="terminal-test") is None
            next_lease=delivery.claim_delivery(conn,consumer_id=consumers[0],worker_id="terminal-test")
            assert next_lease.delivery_id==later_ids[0]
            seen=[]
            delivery.process_delivery(conn,next_lease,lambda cur,event: seen.append(event.event_id))
            assert seen==[later]
            for did in ids[1:4]:
                conn.execute(_TERMINAL,(uuid4(),did))
            conn.execute(_OUTBOX,(outbox_ref,eid))
            delivery.dispatch_outbox(conn,limit=1)
            assert conn.execute("SELECT dispatched_at FROM outbox WHERE event_id=%s",
                                (later,)).fetchone()["dispatched_at"] is not None
            with conn.cursor() as cur:
                final=_journal_history(cur,uid,iid,mid,eid)
            assert final.deliveries.retired==4 and final.deliveries.processed==original.deliveries.processed+1
            assert final.outbox_state=="RETIRED" and final.outbox_disposition_ref==outbox_ref
            assert conn.execute("SELECT dispatched_at FROM outbox WHERE event_id=%s",
                                (eid,)).fetchone()["dispatched_at"] is None
            for did in ids[:4]:
                row=conn.execute("SELECT status,processed_at,worker_id,lease_until FROM event_deliveries WHERE delivery_id=%s",
                                 (did,)).fetchone()
                assert row==dict(status="RETIRED",processed_at=None,worker_id=None,lease_until=None)
                with pytest.raises(psycopg.Error,match="immutable"),conn.transaction():
                    conn.execute("DELETE FROM event_deliveries WHERE delivery_id=%s",(did,))
                with pytest.raises(psycopg.Error,match="immutable"),conn.transaction():
                    conn.execute("UPDATE event_deliveries SET status='PENDING' WHERE delivery_id=%s",(did,))
            with pytest.raises(psycopg.Error,match="immutable"),conn.transaction():
                conn.execute("UPDATE outbox SET dispatched_at=clock_timestamp() WHERE event_id=%s",(eid,))
            assert not delivery.resume_deferred(conn,consumer_id=consumers[1],delivery_id=ids[1])
        with conn.cursor() as cur:
            assert _audit_activation_guards(cur)
    assert call(dsn,read_memory_journal_history,auth,mid,eid)==original
    assert snapshot(dsn,uid)==before
