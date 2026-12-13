"""Real scoped governance, holds, exact owner review and restoration regressions."""
from dataclasses import replace
from datetime import datetime,timezone,timedelta
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

import pytest
psycopg=pytest.importorskip("psycopg")

from persona_agent.retention_governance_contracts import (
    SetRetentionPolicy,PlaceRetentionHold,ReleaseRetentionHold,InvalidateOwnerApprovals,
    OwnerDispositionReview)
from persona_agent.retention_governance import (
    preview_governance_change,apply_governance_change,read_effective_governance,read_governance_receipt)
from persona_agent.memory_owner_disposition import (
    preview_owner_disposition,apply_owner_disposition,read_owner_disposition)
from persona_agent.retention_governance_restore import capture_governance_checkpoint
from persona_agent.memory_removal_contracts import MemoryRemovalPlanRequest
from persona_agent.runtime import PermissionDenied,VersionConflict,IdempotencyConflict
from persona_agent.admin_configuration import LocalConfigurationAuthority
from test_p35_f7c3d12_governance_contracts import metadata,policy_fields
from test_p35_f7c3d4_memory_erasure_preparation import fixture,withdraw_all,preview,apply
from test_p35_f7c3d7_memory_audit_restore import cli
from test_p35_f7c3d3_source_withdrawal import revision
from test_phase1_conversation import seed,call


def record(dsn,auth,change):
    draft=call(dsn,preview_governance_change,auth,change)
    assert draft["review_recordable"],draft
    return call(dsn,apply_governance_change,auth,change,confirmed_sha256=draft["approval_sha256"])


def prepared(dsn,uid,iid):
    _,_,auth,source,saved,change=fixture(dsn,uid,iid)
    cid=uuid4()
    with psycopg.connect(dsn,autocommit=True) as conn:
        conn.execute("""INSERT INTO memory_extraction_candidates(candidate_id,user_id,instance_id,
            conversation_id,source_turn_id,source_event_id,memory_kind,subject_key,predicate_key,
            value_text,source_quote,confidence,status,target_memory_id,target_version)
            VALUES(%s,%s,%s,%s,%s,%s,'PREFERENCE','user','favorite_drink','tea',
                   'My favorite drink is tea',0.96,'ADMITTED',%s,1)""",
            (cid,uid,iid,source.conversation_id,source.turn_id,source.event_id,saved.memory_id))
        rid=conn.execute("""SELECT receipt_id FROM command_receipts
            WHERE user_id=%s AND instance_id=%s AND command_type='memory.admit.v1'
              AND result_json->>'memory_id'=%s""",(uid,iid,str(saved.memory_id))).fetchone()[0]
    change=withdraw_all(dsn,auth,saved,change)
    assert apply(dsn,auth,change,preview(dsn,auth,change))["identity_reserved"]
    target=MemoryRemovalPlanRequest(memory_id=saved.memory_id,
        erasure_request_id=change.erasure_request_id,requested_version=change.requested_version,
        preparation_request_id=change.request_id,expected_review_revision=1,
        expected_historical_revision=revision(dsn,uid,iid))
    return auth,target,change.policy_ref,saved.event_id,cid,rid


def test_effective_policy_hold_expiry_and_exact_owner_reviews(dsn):
    uid,iid,sibling=seed(dsn,two=True)
    auth,target,policy_ref,eid,cid,rid=prepared(dsn,uid,iid)
    mid=target.memory_id
    did,processed=uuid4(),uuid4()
    consumer="f7c3d12-"+uuid4().hex
    with psycopg.connect(dsn,autocommit=True) as conn:
        conn.execute("INSERT INTO event_consumers(consumer_id) VALUES(%s),(%s)",(consumer,consumer+"-done"))
        conn.execute("""INSERT INTO event_deliveries(delivery_id,event_id,consumer_id) VALUES(%s,%s,%s)""",
                     (did,eid,consumer))
        conn.execute("""INSERT INTO event_deliveries(delivery_id,event_id,consumer_id,status,processed_at)
                      VALUES(%s,%s,%s,'PROCESSED',clock_timestamp())""",(processed,eid,consumer+"-done"))
        oid=conn.execute("UPDATE outbox SET dispatched_at=NULL WHERE event_id=%s RETURNING outbox_id",
                         (eid,)).fetchone()[0]

    def review(kind="DIRECT_MEMORY_REMOVE",obj=mid,epoch=1,**extra):
        return OwnerDispositionReview(**{**dict(request_id=uuid4(),target=target,
            expected_governance_revision=epoch,kind=kind,object_id=obj,
            owner_approval_ref=uuid4(),metadata_review_ref=uuid4(),
            expires_at=datetime.now(timezone.utc)+timedelta(hours=1)),**extra})

    first=review()
    empty=call(dsn,read_effective_governance,auth)
    assert empty["governance_revision"]==0 and empty["policy"] is None
    blocked=call(dsn,preview_owner_disposition,auth,first)
    assert "DEPLOYMENT_POLICY_MISSING" in blocked["blockers"] and blocked["approval_sha256"] is None
    fields=policy_fields()
    policy=SetRetentionPolicy(**{**fields,"policy_ref":policy_ref})
    saved=record(dsn,auth,policy)
    assert saved["revision"]==1 and not saved["execution_authorized"]
    assert call(dsn,apply_governance_change,auth,policy,
                confirmed_sha256=saved["approval_sha256"])["replayed"]
    with pytest.raises(PermissionDenied):
        call(dsn,read_governance_receipt,replace(auth,principal_id=uuid4()),policy.request_id)
    for wrong in (replace(auth,instance_id=sibling),):
        with pytest.raises(PermissionDenied):
            call(dsn,preview_owner_disposition,wrong,first)

    approvals=[]
    for kind,obj,extra in (
        ("DIRECT_MEMORY_REMOVE",mid,{}),("CANDIDATE_ARCHIVE",cid,{"candidate_origin":"EXPLICIT_EXTRACTION"}),
        ("RECEIPT_RETIRE",rid,{}),("EVENT_RETIRE",eid,{}),("EVENT_CLEAR_PAYLOAD",eid,{}),
        ("DELIVERY_RETIRE",did,{}),("OUTBOX_RETIRE",oid,{})):
        cmd=review(kind,obj,**extra)
        draft=call(dsn,preview_owner_disposition,auth,cmd)
        assert draft["review_recordable"],draft
        assert draft["pin"]["governance_revision"]==1 and draft["pin"]["policy_revision"]==1
        assert not draft["execution_authorized"] and "tea" not in str(draft) and consumer not in str(draft)
        with pytest.raises(PermissionDenied):
            call(dsn,apply_owner_disposition,replace(auth,principal_id=uuid4()),cmd,
                 confirmed_sha256=draft["approval_sha256"])
        result=call(dsn,apply_owner_disposition,auth,cmd,confirmed_sha256=draft["approval_sha256"])
        assert result["review_recorded"] and not result["consumed"] and not result["erasure_authorized"]
        assert call(dsn,read_owner_disposition,auth,cmd.request_id,check_current=True)["review_matches_current"]
        approvals.append((cmd,draft,result))
    denied=call(dsn,preview_owner_disposition,auth,review("DELIVERY_RETIRE",processed))
    assert "DELIVERY_NOT_ELIGIBLE_FOR_TERMINAL_REVIEW" in denied["blockers"]
    expired=review(expires_at=datetime.now(timezone.utc)-timedelta(seconds=1))
    assert "POLICY_OR_OWNER_REVIEW_EXPIRY_INVALID" in call(dsn,preview_owner_disposition,auth,expired)["blockers"]
    with pytest.raises(PermissionDenied):
        call(dsn,preview_owner_disposition,auth,review("EVENT_RETIRE",uuid4()))
    # Exact metadata drift invalidates a prior reviewed object, not just its ID.
    stale=review("DELIVERY_RETIRE",did)
    draft=call(dsn,preview_owner_disposition,auth,stale)
    with psycopg.connect(dsn,autocommit=True) as conn:
        conn.execute("UPDATE event_deliveries SET status='DEFERRED' WHERE delivery_id=%s",(did,))
        assert conn.execute("SELECT content_state FROM memory_records WHERE memory_id=%s",(mid,)).fetchone()==("PRESENT",)
        assert conn.execute("SELECT memory_replay_state,memory_payload_state FROM events WHERE event_id=%s",
                            (eid,)).fetchone()==("LIVE","PRESENT")
        with pytest.raises(psycopg.Error):
            conn.execute("DELETE FROM memory_owner_disposition_authorizations WHERE request_id=%s",
                         (approvals[0][0].request_id,))
    with pytest.raises(PermissionDenied):
        call(dsn,apply_owner_disposition,auth,stale,confirmed_sha256=draft["approval_sha256"])
    assert not call(dsn,read_owner_disposition,auth,approvals[-2][0].request_id,
                    check_current=True)["review_matches_current"]
    baseline=call(dsn,capture_governance_checkpoint,auth)
    assert baseline["owner_review_count"]==7 and baseline["governance_count"]==1
    assert call(dsn,capture_governance_checkpoint,auth,
                expected_sha256=baseline["checkpoint_sha256"])["checkpoint_matches"]

    # Hold takes precedence over policy and invalidates every older review.
    hold=PlaceRetentionHold(action="PLACE_HOLD",request_id=uuid4(),expected_revision=1,
                            hold_id=uuid4(),memory_id=None,basis_ref=uuid4())
    record(dsn,auth,hold)
    # The database append trigger also rejects a stale review, even if a
    # trusted test connection bypasses the Python owner adapter.
    with psycopg.connect(dsn,autocommit=True) as conn:
        with pytest.raises(psycopg.Error,match="owner review governance boundary changed"):
            conn.execute("""INSERT INTO memory_owner_disposition_authorizations
                         SELECT * FROM memory_owner_disposition_authorizations WHERE request_id=%s""",
                         (approvals[0][0].request_id,))
        with pytest.raises(psycopg.Error,match="retention governance revision changed"):
            conn.execute("""INSERT INTO memory_retention_governance_revisions
                         SELECT * FROM memory_retention_governance_revisions WHERE request_id=%s""",
                         (policy.request_id,))
    assert len(call(dsn,read_effective_governance,auth)["active_holds"])==1
    assert "ACTIVE_RETENTION_HOLD" in call(dsn,preview_owner_disposition,auth,review(epoch=2))["blockers"]
    cmd,draft,_=approvals[0]
    assert call(dsn,apply_owner_disposition,auth,cmd,confirmed_sha256=draft["approval_sha256"])["replayed"]
    current=call(dsn,read_owner_disposition,auth,cmd.request_id,check_current=True)
    assert not current["review_matches_current"] and "GOVERNANCE_REVISION_CHANGED" in current["blockers"]
    assert not call(dsn,capture_governance_checkpoint,auth,
                    expected_sha256=baseline["checkpoint_sha256"])["checkpoint_matches"]
    wrong=ReleaseRetentionHold(action="RELEASE_HOLD",request_id=uuid4(),expected_revision=2,
                               hold_id=hold.hold_id,memory_id=mid,basis_ref=uuid4())
    assert "EXACT_ACTIVE_HOLD_REQUIRED" in call(dsn,preview_governance_change,auth,wrong)["blockers"]
    release=wrong.model_copy(update={"memory_id":None})
    record(dsn,auth,release)
    assert "HOLD_ASSESSMENT_STALE" in call(dsn,preview_owner_disposition,auth,review(epoch=3))["blockers"]
    # Deployment-selected minimum age and sensitive metadata remain explicit.
    later=policy.model_copy(update={"request_id":uuid4(),"expected_revision":3,
        "hold_inventory_ref":uuid4(),"minimum_request_age_seconds":86400,
        "residual_metadata":metadata().model_copy(update={"source_labels":"BLOCK_PENDING_REMEDIATION"})})
    record(dsn,auth,later)
    blockers=call(dsn,preview_owner_disposition,auth,review(epoch=4))["blockers"]
    assert {"MINIMUM_RETENTION_AGE_NOT_REACHED","SENSITIVE_METADATA_REMEDIATION_REQUIRED"}<=set(blockers)
    final=policy.model_copy(update={"request_id":uuid4(),"expected_revision":4,"hold_inventory_ref":uuid4()})
    record(dsn,auth,final)
    assert call(dsn,preview_owner_disposition,auth,review(epoch=5))["review_recordable"]
    revoke=InvalidateOwnerApprovals(action="INVALIDATE_OWNER_APPROVALS",request_id=uuid4(),
                                    expected_revision=5,basis_ref=uuid4())
    record(dsn,auth,revoke)
    assert "GOVERNANCE_REVISION_CHANGED" in call(dsn,preview_owner_disposition,auth,review(epoch=5))["blockers"]
    code,body,err=cli(dsn,auth,["memory-owner-disposition-check","--request",str(cmd.request_id)])
    assert code==3 and not body["review_matches_current"],err
    code,body,err=cli(dsn,auth,["memory-governance-verify","--expected-sha256",baseline["checkpoint_sha256"]])
    assert code==3 and not body["checkpoint_matches"],err
    code,body,err=cli(dsn,auth,["retention-governance-show"])
    assert code==0 and body["governance_revision"]==6,err
    exact_hold=PlaceRetentionHold(action="PLACE_HOLD",request_id=uuid4(),expected_revision=6,
                                  hold_id=uuid4(),memory_id=mid,basis_ref=uuid4())
    record(dsn,auth,exact_hold)
    assert "ACTIVE_RETENTION_HOLD" in call(dsn,preview_owner_disposition,auth,review(epoch=7))["blockers"]
    record(dsn,auth,ReleaseRetentionHold(action="RELEASE_HOLD",request_id=uuid4(),expected_revision=7,
        hold_id=exact_hold.hold_id,memory_id=mid,basis_ref=uuid4()))
    reuse=exact_hold.model_copy(update={"request_id":uuid4(),"expected_revision":8})
    assert "HOLD_IDENTITY_ALREADY_RESERVED" in call(dsn,preview_governance_change,auth,reuse)["blockers"]
    different_policy=policy.model_copy(update={"request_id":uuid4(),"expected_revision":8,
        "policy_ref":uuid4(),"hold_inventory_reviewed":False})
    record(dsn,auth,different_policy)
    blockers=call(dsn,preview_owner_disposition,auth,review(epoch=9))["blockers"]
    assert {"PREPARED_POLICY_REFERENCE_CHANGED","HOLD_INVENTORY_NOT_REVIEWED"}<=set(blockers)
    # Both original owner and journal activation guards remain enforced.
    with psycopg.connect(dsn,autocommit=True) as conn:
        with pytest.raises(psycopg.Error):
            conn.execute("UPDATE memory_retention_governance_revisions SET recorded_at=clock_timestamp() WHERE request_id=%s",
                         (policy.request_id,))


def test_concurrent_governance_revisions_and_targeted_scope(dsn):
    uid,iid=seed(dsn)
    foreign,fid=seed(dsn)
    auth=LocalConfigurationAuthority(uid,iid,uuid4())
    _,target,_,_,_,_=prepared(dsn,foreign,fid)
    with pytest.raises(PermissionDenied):
        call(dsn,preview_governance_change,auth,PlaceRetentionHold(action="PLACE_HOLD",request_id=uuid4(),
            expected_revision=0,hold_id=uuid4(),memory_id=target.memory_id,basis_ref=uuid4()))
    policy=SetRetentionPolicy(**policy_fields())
    first=call(dsn,preview_governance_change,auth,policy)
    hold=PlaceRetentionHold(action="PLACE_HOLD",request_id=uuid4(),expected_revision=0,
                            hold_id=uuid4(),memory_id=None,basis_ref=uuid4())
    second=call(dsn,preview_governance_change,auth,hold)
    barrier=Barrier(2)
    def commit(change,draft):
        barrier.wait(timeout=5)
        try:
            return call(dsn,apply_governance_change,auth,change,confirmed_sha256=draft["approval_sha256"])
        except VersionConflict:
            return None
    with ThreadPoolExecutor(max_workers=2) as pool:
        a=pool.submit(commit,policy,first)
        b=pool.submit(commit,hold,second)
        results=[a.result(timeout=10),b.result(timeout=10)]
    assert sum(x is not None for x in results)==1
    assert call(dsn,read_effective_governance,auth)["governance_revision"]==1
