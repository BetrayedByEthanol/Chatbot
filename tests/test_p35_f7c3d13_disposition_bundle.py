"""Actual owner coverage and atomic staging probes; nothing destructive commits."""
from dataclasses import replace
from datetime import datetime,timezone,timedelta
from uuid import uuid4

import pytest
psycopg=pytest.importorskip("psycopg")
from psycopg.rows import dict_row

from persona_agent.memory_disposition_bundle_contracts import DispositionBundleRequest
from persona_agent.memory_disposition_bundle import (
    preview_disposition_bundle,read_bundle_consumption,_assess_bundle,_stage_bundle_consumption)
from persona_agent.memory_disposition_bundle_restore import (
    capture_bundle_governance_checkpoint,_checkpoint_bundle,bundle_activation_guard)
from persona_agent.memory_owner_disposition import (
    preview_owner_disposition,apply_owner_disposition,_receipt,_prior,read_owner_disposition)
from persona_agent.retention_governance_contracts import SetRetentionPolicy,OwnerDispositionReview,PlaceRetentionHold
from persona_agent.retention_governance import _event
from persona_agent.retention_governance_restore import capture_governance_checkpoint
from persona_agent.restore_startup import database_startup_blockers,startup_blockers
from persona_agent.runtime import PermissionDenied,VersionConflict
from test_p35_f7c3d12_governance import prepared,record
from test_p35_f7c3d12_governance_contracts import policy_fields
from test_p35_f7c3d7_memory_audit_restore import cli
from test_phase1_conversation import seed,call


def authorize(dsn,auth,target,obj):
    cmd=OwnerDispositionReview(request_id=uuid4(),target=target,expected_governance_revision=1,
        **obj,owner_approval_ref=uuid4(),metadata_review_ref=uuid4(),
        expires_at=datetime.now(timezone.utc)+timedelta(hours=1))
    draft=call(dsn,preview_owner_disposition,auth,cmd)
    assert draft["review_recordable"],draft
    receipt=call(dsn,apply_owner_disposition,auth,cmd,confirmed_sha256=draft["approval_sha256"])
    assert receipt["review_recorded"] and not receipt["consumed"]
    return cmd.request_id


def direct_insert(cur,auth,request,pin):
    # This intentionally bypasses the Python assessment only in a rollback
    # fixture. DB set equality must still reject incomplete/duplicate coverage.
    event=_event(cur,auth,"memory.owner.bundle.consumption.staged.v1",request.request_id,
        {"governance_revision":1,"approval_sha256":"0"*64,"review_count":len(request.review_ids)})
    cur.execute("""INSERT INTO memory_disposition_bundle_consumptions
        (user_id,instance_id,request_id,principal_id,memory_id,governance_revision,policy_revision,
         review_ids,command_json,manifest_sha256,inventory_sha256,reviews_sha256,approval_sha256,event_id)
        VALUES(%s,%s,%s,%s,%s,1,1,%s::uuid[],%s::jsonb,%s,%s,%s,%s,%s)""",
        (auth.user_id,auth.instance_id,request.request_id,auth.principal_id,request.target.memory_id,
         list(request.review_ids),request.model_dump_json(),pin["manifest_sha256"],
         pin["inventory_sha256"],pin["reviews_sha256"],"0"*64,event))


def staged_events(cur,request_id):
    cur.execute("""SELECT count(*) AS n FROM events WHERE correlation_id=%s
        AND event_type='memory.owner.bundle.consumption.staged.v1'""",(request_id,))
    return cur.fetchone()["n"]


def test_exact_bundle_and_reserved_atomic_consumption(dsn):
    uid,iid,sibling=seed(dsn,two=True)
    auth,target,policy_ref,eid,cid,rid=prepared(dsn,uid,iid)
    mid=target.memory_id
    did,processed=uuid4(),uuid4()
    consumer="f7c3d13-"+uuid4().hex
    with psycopg.connect(dsn,autocommit=True) as conn:
        conn.execute("INSERT INTO event_consumers(consumer_id) VALUES(%s),(%s)",(consumer,consumer+"-done"))
        conn.execute("INSERT INTO event_deliveries(delivery_id,event_id,consumer_id) VALUES(%s,%s,%s)",
                     (did,eid,consumer))
        conn.execute("""INSERT INTO event_deliveries(delivery_id,event_id,consumer_id,status,processed_at)
                      VALUES(%s,%s,%s,'PROCESSED',clock_timestamp())""",(processed,eid,consumer+"-done"))
        oid=conn.execute("""UPDATE outbox SET dispatched_at=NULL WHERE event_id=%s RETURNING outbox_id""",
                         (eid,)).fetchone()[0]
        # At least one successful historical outbox must remain distinct.
        conn.execute("""UPDATE outbox SET dispatched_at=clock_timestamp()
            WHERE event_id IN (SELECT event_id FROM memory_disposition_bundle_events(%s,%s,%s))
              AND event_id<>%s""",(uid,iid,mid,eid))
    record(dsn,auth,SetRetentionPolicy(**{**policy_fields(),"policy_ref":policy_ref}))
    request=DispositionBundleRequest(request_id=uuid4(),target=target,expected_governance_revision=1,review_ids=[])
    inventory=call(dsn,preview_disposition_bundle,auth,request)
    assert not inventory["direct_bundle_matches"] and inventory["approval_sha256"] is None
    assert inventory["missing"]==inventory["required"]
    assert inventory["inventory_counts"]["processed_deliveries"]>=1
    assert inventory["inventory_counts"]["dispatched_outbox"]>=1
    required=inventory["required"]
    keys={(r["kind"],r["object_id"]) for r in required}
    assert {("DIRECT_MEMORY_REMOVE",str(mid)),("CANDIDATE_ARCHIVE",str(cid)),
        ("RECEIPT_RETIRE",str(rid)),("EVENT_RETIRE",str(eid)),("EVENT_CLEAR_PAYLOAD",str(eid)),
        ("DELIVERY_RETIRE",str(did)),("OUTBOX_RETIRE",str(oid))}<=keys
    assert ("DELIVERY_RETIRE",str(processed)) not in keys
    assert sum(r["kind"]=="EVENT_RETIRE" for r in required)==inventory["inventory_counts"]["events"]
    assert sum(r["kind"]=="EVENT_CLEAR_PAYLOAD" for r in required)==inventory["inventory_counts"]["events"]
    assert consumer not in str(inventory)
    ids=[authorize(dsn,auth,target,obj) for obj in required]
    complete=DispositionBundleRequest(**{**request.model_dump(),"review_ids":ids})
    partial=DispositionBundleRequest(**{**request.model_dump(),"review_ids":ids[:-1]})
    assert "BUNDLE_REQUIRED_REVIEWS_MISSING" in call(dsn,preview_disposition_bundle,auth,partial)["blockers"]
    duplicate=authorize(dsn,auth,target,required[0])
    duplicate_bundle=DispositionBundleRequest(**{**request.model_dump(),"review_ids":[*ids[:-1],duplicate]})
    bad=call(dsn,preview_disposition_bundle,auth,duplicate_bundle)
    assert {"BUNDLE_DUPLICATE_OBJECT_REVIEWS","BUNDLE_REQUIRED_REVIEWS_MISSING"}<=set(bad["blockers"])
    with pytest.raises(PermissionDenied):
        call(dsn,preview_disposition_bundle,replace(auth,principal_id=uuid4()),complete)
    with pytest.raises(PermissionDenied):
        call(dsn,preview_disposition_bundle,replace(auth,instance_id=sibling),complete)
    match=call(dsn,preview_disposition_bundle,auth,complete)
    assert match["direct_bundle_matches"],match
    assert match["pin"]["required_count"]==len(ids)
    assert not match["execution_authorized"] and not match["inventory_complete"] and not match["consumed"]
    digest=match["approval_sha256"]
    code,body,err=cli(dsn,auth,["memory-disposition-bundle-preview"],complete.model_dump_json())
    assert code==0 and body["approval_sha256"]==digest,err
    baseline=call(dsn,capture_bundle_governance_checkpoint,auth)
    legacy=call(dsn,capture_governance_checkpoint,auth)
    assert baseline["governance_v1_sha256"]==legacy["checkpoint_sha256"] and baseline["bundle_count"]==0
    code,body,err=cli(dsn,auth,["memory-governance-verify-v2","--expected-sha256",baseline["checkpoint_sha256"]])
    assert code==0 and body["checkpoint_matches"] and not body["startup_authorized"],err
    with pytest.raises(PermissionDenied):
        call(dsn,read_bundle_consumption,auth,complete.request_id)

    # Parent event and exact child row locking must fail closed under
    # contention, rather than pretending the reviewed snapshot is stable.
    with psycopg.connect(dsn,autocommit=True,row_factory=dict_row) as held:
        with held.transaction(force_rollback=True):
            held.execute("SELECT delivery_id FROM event_deliveries WHERE delivery_id=%s FOR UPDATE",(did,))
            with psycopg.connect(dsn,autocommit=True,row_factory=dict_row) as conn:
                with conn.transaction(force_rollback=True),conn.cursor() as cur:
                    with pytest.raises(psycopg.errors.LockNotAvailable):
                        _stage_bundle_consumption(cur,auth,complete,confirmed_sha256=digest)
                    assert staged_events(cur,complete.request_id)==0

    with psycopg.connect(dsn,autocommit=True,row_factory=dict_row) as conn:
        with conn.transaction(force_rollback=True),conn.cursor() as cur:
            cur.execute("SET LOCAL TIME ZONE 'UTC'")
            # Same required identities but changed state must invalidate a
            # member pin. A new delivery changes exact coverage.
            with conn.transaction(force_rollback=True):
                cur.execute("UPDATE event_deliveries SET status='DEFERRED' WHERE delivery_id=%s",(did,))
                drift=_assess_bundle(cur,auth,complete)
                assert "OWNER_REVIEW_OBJECT_OR_MANIFEST_CHANGED" in drift["blockers"]
            with conn.transaction(force_rollback=True):
                new_consumer=consumer+"-new"
                cur.execute("INSERT INTO event_consumers(consumer_id) VALUES(%s)",(new_consumer,))
                fresh=uuid4()
                cur.execute("INSERT INTO event_deliveries(delivery_id,event_id,consumer_id) VALUES(%s,%s,%s)",
                            (fresh,eid,new_consumer))
                drift=_assess_bundle(cur,auth,complete)
                assert "BUNDLE_REQUIRED_REVIEWS_MISSING" in drift["blockers"]
                assert any(o["object_id"]==str(fresh) for o in drift["missing"])
            with conn.transaction(force_rollback=True):
                # Equal aggregate counts do not permit substituting another
                # delivery identity for an already reviewed delivery.
                cur.execute("DELETE FROM event_deliveries WHERE delivery_id=%s",(did,))
                replacement=uuid4()
                cur.execute("INSERT INTO event_deliveries(delivery_id,event_id,consumer_id) VALUES(%s,%s,%s)",
                            (replacement,eid,consumer))
                drift=_assess_bundle(cur,auth,complete)
                assert drift["inventory_counts"]==match["inventory_counts"]
                assert {"BUNDLE_REQUIRED_REVIEWS_MISSING","BUNDLE_UNEXPECTED_REVIEWS"}<=set(drift["blockers"])
            with pytest.raises(PermissionDenied):
                _stage_bundle_consumption(cur,auth,complete,confirmed_sha256="0"*64)
            assert bundle_activation_guard(cur)
            with pytest.raises(psycopg.errors.CheckViolation) as exc:
                _stage_bundle_consumption(cur,auth,complete,confirmed_sha256=digest)
            assert exc.value.diag.constraint_name=="memory_bundle_consumption_activation_disabled"
            assert staged_events(cur,complete.request_id)==0
            cur.execute("SELECT count(*) AS n FROM memory_disposition_bundle_consumptions")
            assert cur.fetchone()["n"]==0
            # Reserved shape only. Even removal of this CHECK does not
            # permit independent commit; the deferred effect barrier stays.
            cur.execute("ALTER TABLE memory_disposition_bundle_consumptions DROP CONSTRAINT memory_bundle_consumption_activation_disabled")
            assert "BUNDLE_CONSUMPTION_ACTIVATION_GUARD_NOT_VERIFIED" in database_startup_blockers(cur)
            with pytest.raises(psycopg.Error,match="bundle disposition coverage incomplete"),conn.transaction():
                direct_insert(cur,auth,partial,match["pin"])
            with pytest.raises(psycopg.Error,match="bundle exact owner review coverage denied"),conn.transaction():
                direct_insert(cur,auth,duplicate_bundle,match["pin"])
            assert staged_events(cur,complete.request_id)==0
            staged=_stage_bundle_consumption(cur,auth,complete,confirmed_sha256=digest)
            assert staged["consumed"] and not staged["logical_owner_removal_committed"]
            assert not staged["execution_authorized"] and not staged["transaction_commit_authorized"]
            cur.execute("""SELECT review_ids FROM memory_disposition_bundle_consumptions
                WHERE user_id=%s AND instance_id=%s AND memory_id=%s""",(uid,iid,mid))
            assert cur.fetchone()["review_ids"]==sorted(ids)
            member=_receipt(cur,_prior(cur,auth,ids[0]),1,replayed=True)
            assert member["consumed"] and member["consumption_bundle_id"]==str(complete.request_id)
            with pytest.raises(VersionConflict,match="BUNDLE_OR_OWNER_REVIEW_ALREADY_CONSUMED"):
                _stage_bundle_consumption(cur,auth,complete,confirmed_sha256=digest)
            new=DispositionBundleRequest(**{**complete.model_dump(),"request_id":uuid4()})
            with pytest.raises(VersionConflict,match="BUNDLE_OR_OWNER_REVIEW_ALREADY_CONSUMED"):
                _stage_bundle_consumption(cur,auth,new,confirmed_sha256=digest)
            with pytest.raises(psycopg.Error,match="immutable"),conn.transaction():
                cur.execute("DELETE FROM memory_disposition_bundle_consumptions WHERE request_id=%s",
                            (complete.request_id,))
            restored=_checkpoint_bundle(cur,auth)
            assert restored["bundle_count"]==1 and restored["checkpoint_sha256"]!=baseline["checkpoint_sha256"]
            with pytest.raises(psycopg.Error,match="cannot commit without atomic owner effect contract"),conn.transaction():
                cur.execute("SET CONSTRAINTS memory_bundle_effect_commit_disabled IMMEDIATE")
            assert staged_events(cur,complete.request_id)==1
            cur.execute("SELECT content_state FROM memory_records WHERE memory_id=%s",(mid,))
            assert cur.fetchone()["content_state"]=="PRESENT"
            cur.execute("SELECT memory_replay_state,memory_payload_state FROM events WHERE event_id=%s",(eid,))
            assert cur.fetchone()=={"memory_replay_state":"LIVE","memory_payload_state":"PRESENT"}
        assert startup_blockers(conn,full=True)==[]
    # Force rollback removes every staged receipt and event. Original
    # owner approvals remain unconsumed and original data unchanged.
    assert not call(dsn,read_owner_disposition,auth,ids[0])["consumed"]
    assert call(dsn,preview_disposition_bundle,auth,complete)["approval_sha256"]==digest
    assert call(dsn,capture_bundle_governance_checkpoint,auth,
                expected_sha256=baseline["checkpoint_sha256"])["checkpoint_matches"]
    record(dsn,auth,PlaceRetentionHold(action="PLACE_HOLD",request_id=uuid4(),expected_revision=1,
        hold_id=uuid4(),memory_id=mid,basis_ref=uuid4()))
    blocked=call(dsn,preview_disposition_bundle,auth,complete)
    assert {"ACTIVE_RETENTION_HOLD","GOVERNANCE_REVISION_CHANGED"}<=set(blocked["blockers"])
    assert blocked["approval_sha256"] is None
    assert not call(dsn,capture_bundle_governance_checkpoint,auth,
                    expected_sha256=baseline["checkpoint_sha256"])["checkpoint_matches"]
