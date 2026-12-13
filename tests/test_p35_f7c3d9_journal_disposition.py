"""Opaque candidate reservations and journal exclusion, using synthetic data only."""
from dataclasses import replace
from uuid import uuid4

import pytest
psycopg=pytest.importorskip("psycopg")
from psycopg.rows import dict_row

import persona_agent.event_delivery as delivery
from persona_agent.memory_journal import read_memory_journal_history,_journal_history
from persona_agent.memory_removal import _audit_activation_guards,_fk_contract
from persona_agent.memory_restore import _snapshot
from persona_agent.runtime import PermissionDenied
from test_p35_f7c3d4_memory_erasure_preparation import fixture,withdraw_all,preview,apply
from test_p35_f7c3d7_memory_audit_restore import cli
from test_p35_f1_inspection import snapshot
from test_phase1_conversation import seed,call,actor
from test_phase2_memory import turn


_EXPLICIT="""INSERT INTO memory_extraction_candidates(candidate_id,user_id,instance_id,
    conversation_id,source_turn_id,source_event_id,memory_kind,subject_key,predicate_key,
    value_text,source_quote,confidence,status)
    VALUES(%s,%s,%s,%s,%s,%s,'PREFERENCE','user','favorite_drink','tea',
           'My favorite drink is tea',0.96,'PENDING')"""
_MODEL="""INSERT INTO memory_model_candidates(candidate_id,user_id,instance_id,
    conversation_id,source_turn_id,source_event_id,model_id,memory_kind,subject_key,
    predicate_key,value_text,source_quote,confidence)
    VALUES(%s,%s,%s,%s,%s,%s,'synthetic-fixture','PREFERENCE','user',
           'enjoys_gardening','yes','My favorite drink is tea.',0.8)"""
_RETIRE="""UPDATE events SET memory_replay_state='RETIRED',memory_replay_target_id=%s,
           memory_replay_disposition_ref=%s WHERE event_id=%s"""


def test_candidate_identity_unique_reservation_survives_content_row_removal(dsn):
    uid,iid=seed(dsn)
    foreign,fid=seed(dsn)
    source=turn(dsn,uid,iid,uuid4(),"My favorite drink is tea.")
    other=turn(dsn,foreign,fid,uuid4(),"My favorite drink is tea.")
    before=snapshot(dsn,uid)
    with psycopg.connect(dsn,autocommit=True,row_factory=dict_row) as conn:
        with conn.transaction(force_rollback=True):
            for origin,table,sql,conflict in (
                ("EXPLICIT_EXTRACTION","memory_extraction_candidates",_EXPLICIT,
                 "source_turn_id,memory_kind,subject_key,predicate_key"),
                ("REVIEWED_MODEL","memory_model_candidates",_MODEL,"source_turn_id"),
            ):
                cid=uuid4()
                args=(cid,uid,iid,source.conversation_id,source.turn_id,source.event_id)
                conn.execute(sql,args)
                assert conn.execute(sql+" ON CONFLICT("+conflict+") DO NOTHING",args).rowcount==0
                assert conn.execute("""SELECT user_id,instance_id FROM memory_candidate_identities
                    WHERE origin=%s AND candidate_id=%s""",(origin,cid)).fetchone()=={
                        "user_id":uid,"instance_id":iid}
                with pytest.raises(psycopg.Error),conn.transaction():
                    conn.execute(f"UPDATE {table} SET candidate_id=%s WHERE candidate_id=%s",(uuid4(),cid))
                # Hypothetical removal of an unlinked synthetic row; the
                # normal prepared-target delete fence is NOT disabled.
                conn.execute(f"DELETE FROM {table} WHERE candidate_id=%s",(cid,))
                for replay in (args,(cid,foreign,fid,other.conversation_id,other.turn_id,other.event_id)):
                    with pytest.raises(psycopg.errors.UniqueViolation) as exc,conn.transaction():
                        conn.execute(sql,replay)
                    assert exc.value.diag.constraint_name=="memory_candidate_identities_pkey"
                with pytest.raises(psycopg.Error),conn.transaction():
                    conn.execute("DELETE FROM memory_candidate_identities WHERE origin=%s AND candidate_id=%s",
                                 (origin,cid))
    assert snapshot(dsn,uid)==before


def test_candidate_reservation_rejects_reuse_from_older_snapshot(dsn):
    uid,iid=seed(dsn)
    foreign,fid=seed(dsn)
    source=turn(dsn,uid,iid,uuid4(),"My favorite drink is tea.")
    other=turn(dsn,foreign,fid,uuid4(),"My favorite drink is tea.")
    cid=uuid4()
    with psycopg.connect(dsn,autocommit=True) as stale:
        with stale.transaction(force_rollback=True):
            stale.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
            assert stale.execute("SELECT count(*) FROM memory_candidate_identities WHERE candidate_id=%s",
                                 (cid,)).fetchone()==(0,)
            # Real later committed reservation from another scope; only
            # synthetic, unlinked candidate content is removed.
            with psycopg.connect(dsn,autocommit=True) as fresh:
                with fresh.transaction():
                    fresh.execute(_EXPLICIT,(cid,uid,iid,source.conversation_id,source.turn_id,source.event_id))
                    fresh.execute("DELETE FROM memory_extraction_candidates WHERE candidate_id=%s",(cid,))
            assert stale.execute("SELECT count(*) FROM memory_candidate_identities WHERE candidate_id=%s",
                                 (cid,)).fetchone()==(0,)
            with pytest.raises((psycopg.errors.UniqueViolation,psycopg.errors.SerializationFailure)),stale.transaction():
                stale.execute(_EXPLICIT,(cid,foreign,fid,other.conversation_id,other.turn_id,other.event_id))
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT user_id,instance_id FROM memory_candidate_identities WHERE candidate_id=%s",
                            (cid,)).fetchone()==(uid,iid)
        assert conn.execute("SELECT count(*) FROM memory_extraction_candidates WHERE candidate_id=%s",
                            (cid,)).fetchone()==(0,)


def test_journal_history_and_reserved_replay_block(dsn,monkeypatch):
    uid,iid,sibling=seed(dsn,two=True)
    foreign,fid=seed(dsn)
    _,_,auth,source,saved,change=fixture(dsn,uid,iid)
    with pytest.raises(PermissionDenied):
        call(dsn,read_memory_journal_history,auth,saved.memory_id,saved.event_id)
    change=withdraw_all(dsn,auth,saved,change)
    assert apply(dsn,auth,change,preview(dsn,auth,change))["identity_reserved"]
    history=call(dsn,read_memory_journal_history,auth,saved.memory_id,saved.event_id)
    assert history.replay_state=="LIVE" and history.payload_present
    assert not history.execution_authorized and not history.content_deleted
    assert "favorite_drink" not in history.model_dump_json()
    source_history=call(dsn,read_memory_journal_history,auth,saved.memory_id,source.event_id)
    assert source_history.event_type=="conversation.user_text.received.v1"
    for wrong in (actor(uid),replace(auth,instance_id=sibling),replace(auth,user_id=foreign,instance_id=fid)):
        with pytest.raises(PermissionDenied):
            call(dsn,read_memory_journal_history,wrong,saved.memory_id,saved.event_id)
    with pytest.raises(PermissionDenied):
        call(dsn,read_memory_journal_history,auth,saved.memory_id,uuid4())
    code,body,err=cli(dsn,auth,["memory-journal-history","--memory",str(saved.memory_id),"--event",str(saved.event_id)])
    assert code==0,err
    assert body==history.model_dump(mode="json")
    independent=turn(dsn,foreign,fid,uuid4(),"A separate source.")
    before=snapshot(dsn,uid)
    first,parked,late=("f7c3d9-"+uuid4().hex for _ in range(3))
    did,later_id,parked_id=uuid4(),uuid4(),uuid4()
    retirement=(saved.memory_id,uuid4(),saved.event_id)
    with psycopg.connect(dsn,autocommit=True,row_factory=dict_row) as conn:
        with conn.transaction(force_rollback=True):
            conn.execute("SET LOCAL lock_timeout='2s'")
            with conn.cursor() as cur:
                assert _audit_activation_guards(cur)
                assert _fk_contract(cur)["matches"]
            later=conn.execute("""SELECT event_id FROM memory_revisions
                WHERE memory_id=%s AND version=2""",(saved.memory_id,)).fetchone()["event_id"]
            for name in (first,parked,late):
                conn.execute("INSERT INTO event_consumers(consumer_id) VALUES(%s)",(name,))
            conn.execute("INSERT INTO event_subscriptions(consumer_id,event_type) VALUES(%s,%s)",
                         (late,history.event_type))
            for ident,event,consumer,status in ((did,saved.event_id,first,"PENDING"),
                    (later_id,later,first,"PENDING"),(parked_id,saved.event_id,parked,"DEFERRED")):
                conn.execute("""INSERT INTO event_deliveries(delivery_id,event_id,consumer_id,status)
                    VALUES(%s,%s,%s,%s)""",(ident,event,consumer,status))
            # Ensure the exact synthetic outbox would be first if replay
            # eligibility were ignored. All effects of dispatch roll back.
            conn.execute("""UPDATE outbox SET dispatched_at=NULL,created_at='-infinity'::timestamptz
                            WHERE event_id=%s""",(saved.event_id,))
            with pytest.raises(psycopg.errors.CheckViolation) as exc,conn.transaction():
                conn.execute(_RETIRE,retirement)
            assert exc.value.diag.constraint_name=="memory_journal_retirement_activation_disabled"
            # Reserved behavior only: temporarily remove the single new
            # activation CHECK inside a rollback-only transaction.
            conn.execute("ALTER TABLE events DROP CONSTRAINT memory_journal_retirement_activation_disabled")
            with conn.cursor() as cur:
                _,blockers=_snapshot(cur,auth)
                assert "AUDIT_ACTIVATION_GUARDS_NOT_VERIFIED" in blockers
            # Exercise the actual delivery functions in nested savepoints,
            # without changing their production idle-connection contract.
            monkeypatch.setattr(delivery,"_boundary",lambda connection: None)
            lease=delivery.claim_delivery(conn,consumer_id=first,worker_id="retirement-test")
            assert lease.delivery_id==did
            with pytest.raises(psycopg.Error,match="quiesced"),conn.transaction():
                conn.execute(_RETIRE,retirement)
            delivery.defer_delivery(conn,lease)
            assert delivery.resume_deferred(conn,consumer_id=first,delivery_id=did)
            conn.execute(_RETIRE,retirement)
            with conn.cursor() as cur:
                retired=_journal_history(cur,uid,iid,saved.memory_id,saved.event_id)
            assert retired.replay_state=="RETIRED" and retired.disposition_ref==retirement[1]
            assert retired.payload_present and not retired.content_deleted
            assert retired.deliveries.pending>=1 and retired.deliveries.deferred>=1
            assert delivery.claim_delivery(conn,consumer_id=first,worker_id="retirement-test") is None
            assert not delivery.resume_deferred(conn,consumer_id=parked,delivery_id=parked_id)
            assert delivery.backfill_subscription(conn,actor(uid),instance_id=iid,
                consumer_id=late,event_type=history.event_type)==0
            delivery.dispatch_outbox(conn,limit=1)
            assert conn.execute("SELECT dispatched_at FROM outbox WHERE event_id=%s",
                                (saved.event_id,)).fetchone()["dispatched_at"] is None
            assert conn.execute("SELECT count(*) AS n FROM event_deliveries WHERE event_id=%s AND consumer_id=%s",
                                (saved.event_id,late)).fetchone()["n"]==0
            independent_id=uuid4()
            conn.execute("INSERT INTO event_deliveries(delivery_id,event_id,consumer_id) VALUES(%s,%s,%s)",
                         (independent_id,independent.event_id,first))
            free=delivery.claim_delivery(conn,consumer_id=first,worker_id="retirement-test")
            assert free.delivery_id==independent_id
            seen=[]
            delivery.process_delivery(conn,free,lambda cur,event: seen.append(event.event_id))
            assert seen==[independent.event_id]
            with pytest.raises(delivery.StaleDelivery):
                delivery.process_delivery(conn,lease,lambda *_: pytest.fail("retired handler ran"))
            for sql,args in (
                ("UPDATE event_deliveries SET status='PROCESSED',processed_at=clock_timestamp() WHERE delivery_id=%s",(did,)),
                ("DELETE FROM event_deliveries WHERE delivery_id=%s",(did,)),
                ("INSERT INTO event_deliveries(delivery_id,event_id,consumer_id) VALUES(%s,%s,%s)",(uuid4(),saved.event_id,late)),
                ("UPDATE outbox SET dispatched_at=clock_timestamp() WHERE event_id=%s",(saved.event_id,)),
                ("UPDATE events SET payload=NULL WHERE event_id=%s",(saved.event_id,)),
            ):
                with pytest.raises(psycopg.Error),conn.transaction():
                    conn.execute(sql,args)
            assert conn.execute("SELECT status FROM event_deliveries WHERE delivery_id=%s",
                                (later_id,)).fetchone()["status"]=="PENDING"
        assert conn.execute("SELECT memory_replay_state FROM events WHERE event_id=%s",
                            (saved.event_id,)).fetchone()["memory_replay_state"]=="LIVE"
        with conn.cursor() as cur:
            assert _audit_activation_guards(cur)
    assert call(dsn,read_memory_journal_history,auth,saved.memory_id,saved.event_id)==history
    assert snapshot(dsn,uid)==before
