"""Real scoped owner preparation, source gate, and late transaction regressions."""
from dataclasses import replace
from io import StringIO
import json
from types import SimpleNamespace
from uuid import UUID,uuid4

import pytest
psycopg=pytest.importorskip("psycopg")
from persona_agent.admin_configuration import LocalConfigurationAuthority
from persona_agent.admin_cli import main
from persona_agent.application_host import AuthenticatedTextApplication
from persona_agent.memory_erasure_contracts import MemoryErasurePlanRequest
from persona_agent.memory_erasure_planning import preview_memory_erasure_plan
from persona_agent.memory_erasure_preparation import (
    preview_memory_erasure_preparation,apply_memory_erasure_preparation,read_memory_erasure_preparation_receipt)
from persona_agent.memory_erasure_preparation_contracts import PrepareMemoryErasure
from persona_agent.operator_retention import preview_retention_review,apply_retention_review
from persona_agent.retention_contracts import RetentionReview
from persona_agent.runtime import PermissionDenied,VersionConflict,IdempotencyConflict
from test_p35_f7c3_retention_review import pending
from test_p35_f7c3d3_source_withdrawal import command,commit,revision
from test_phase1_conversation import seed,call,actor,FakeGateway
from test_phase2_memory import turn,candidate
from persona_agent.memory import admit_memory
from test_p35_f1_inspection import snapshot
from test_mvp07a_application import invoke


def fixture(dsn,uid,iid):
    app=AuthenticatedTextApplication(dsn,FakeGateway())
    cred,source,saved,p=pending(dsn,uid,iid,app)
    auth=LocalConfigurationAuthority(uid,iid,uuid4())
    rid=UUID(p["request_id"])
    review=RetentionReview(request_id=uuid4(),memory_id=saved.memory_id,erasure_request_id=rid,
        requested_version=2,expected_review_revision=0,blocker="OWNER_ERASURE_CONTRACT_MISSING",
        policy_ref=uuid4(),inventory_ref=uuid4())
    draft=call(dsn,preview_retention_review,auth,review)
    assert call(dsn,apply_retention_review,auth,review,confirmed_sha256=draft["approval_sha256"])["review_revision"]==1
    change=PrepareMemoryErasure(request_id=uuid4(),memory_id=saved.memory_id,erasure_request_id=rid,
        requested_version=2,expected_review_revision=1,expected_historical_revision=revision(dsn,uid,iid),
        policy_ref=review.policy_ref,inventory_ref=review.inventory_ref,authorization_ref=uuid4(),
        action="PREPARE_MEMORY_ERASURE",identity_disposition="RESERVE_EXISTING_IDENTITY")
    return app,cred,auth,source,saved,change


def withdraw_all(dsn,auth,saved,change):
    with psycopg.connect(dsn,autocommit=True) as conn:
        rows=conn.execute("""SELECT DISTINCT source_conversation_id,source_turn_id FROM memory_revisions
                            WHERE user_id=%s AND instance_id=%s AND memory_id=%s""",
                          (auth.user_id,auth.instance_id,saved.memory_id)).fetchall()
    for conv,sid in rows:
        source=SimpleNamespace(conversation_id=conv,turn_id=sid)
        assert commit(dsn,auth,command(dsn,auth.user_id,auth.instance_id,saved,
            change.erasure_request_id,source))["source_withdrawn"]
    return change.model_copy(update={"expected_historical_revision":revision(dsn,auth.user_id,auth.instance_id)})


def preview(dsn,auth,change):
    return call(dsn,preview_memory_erasure_preparation,auth,change)


def apply(dsn,auth,change,draft):
    return call(dsn,apply_memory_erasure_preparation,auth,change,confirmed_sha256=draft["approval_sha256"])


def test_exact_preparation_freezes_linked_rows_and_retains_content(dsn):
    uid,iid,sibling=seed(dsn,two=True)
    foreign,fid=seed(dsn)
    app,cred,auth,source,saved,change=fixture(dsn,uid,iid)
    assert "DIRECT_SOURCE_WITHDRAWALS_INCOMPLETE" in preview(dsn,auth,change)["blockers"]
    bad=preview(dsn,auth,change)
    with pytest.raises(VersionConflict):
        apply(dsn,auth,change,bad)
    change=withdraw_all(dsn,auth,saved,change)
    # Independent evidence is not withdrawn or frozen by an exact identity marker.
    independent=turn(dsn,uid,iid,uuid4(),"I planted a rose.")
    change=change.model_copy(update={"expected_historical_revision":revision(dsn,uid,iid)})
    draft=preview(dsn,auth,change)
    assert draft["eligible"],draft
    assert draft["owner_counts"]["memory_records"]==1 and draft["owner_counts"]["memory_revisions"]==2
    assert all(r["withdrawn"] for r in draft["direct_sources"])
    assert "tea" not in json.dumps(draft)
    for wrong in (actor(uid),replace(auth,instance_id=sibling),replace(auth,user_id=foreign,instance_id=fid)):
        with pytest.raises(PermissionDenied):
            preview(dsn,wrong,change)
    with pytest.raises(VersionConflict):
        apply(dsn,replace(auth,principal_id=uuid4()),change,draft)
    invalid=change.model_copy(update={"inventory_ref":uuid4()})
    assert "EXACT_RETENTION_REVIEW_REFERENCES_REQUIRED" in preview(dsn,auth,invalid)["blockers"]
    before=snapshot(dsn,uid)
    with psycopg.connect(dsn,autocommit=True) as conn:
        record=conn.execute("SELECT * FROM memory_records WHERE memory_id=%s",(saved.memory_id,)).fetchone()
        revisions=conn.execute("SELECT * FROM memory_revisions WHERE memory_id=%s ORDER BY version",(saved.memory_id,)).fetchall()
    r=apply(dsn,auth,change,draft)
    assert r["state"]=="PREPARED_NOT_ERASED" and r["identity_reserved"] and r["linked_owner_copies_frozen"]
    assert r["fence_revision"]==change.expected_historical_revision+1==revision(dsn,uid,iid)
    for flag in ("erasure_authorized","erasure_confirmed","propagation_complete","content_deleted","identity_erased",
                 "execution_authorized","selection_changed","policy_enforced","inventory_complete"):
        assert r[flag] is False
    after=snapshot(dsn,uid)
    assert after[:2]==before[:2] and after[3:]==before[3:] and after[2][0]==before[2][0]+1
    assert apply(dsn,auth,change,draft)["replayed"]
    assert call(dsn,read_memory_erasure_preparation_receipt,auth,change.request_id)["event_id"]==r["event_id"]
    assert revision(dsn,uid,iid)==r["fence_revision"]
    # Replaying the original Memory admission returns its metadata receipt
    # before the withdrawn-source admission guard; it does not recreate it.
    with psycopg.connect(dsn,autocommit=True) as conn:
        key=conn.execute("""SELECT c.idempotency_key FROM command_receipts c JOIN memory_revisions v
                           ON v.event_id=c.event_id AND v.user_id=c.user_id AND v.instance_id=c.instance_id
                           WHERE v.memory_id=%s AND v.version=1 AND v.user_id=%s AND v.instance_id=%s""",
                         (saved.memory_id,uid,iid)).fetchone()[0]
    prior=call(dsn,admit_memory,actor(uid),candidate(iid,source.conversation_id,source,key=key))
    assert prior.replayed and prior.memory_id==saved.memory_id and prior.version==1
    assert snapshot(dsn,uid)==after
    with pytest.raises(PermissionDenied):
        call(dsn,read_memory_erasure_preparation_receipt,replace(auth,principal_id=uuid4()),change.request_id)
    changed=change.model_copy(update={"authorization_ref":uuid4()})
    with pytest.raises(IdempotencyConflict):
        apply(dsn,auth,changed,preview(dsn,auth,changed))
    assert "IDENTITY_ALREADY_PREPARED" in preview(dsn,auth,change.model_copy(update={"request_id":uuid4()}))["blockers"]
    with psycopg.connect(dsn,autocommit=True) as conn:
        assert conn.execute("SELECT * FROM memory_records WHERE memory_id=%s",(saved.memory_id,)).fetchone()==record
        assert conn.execute("SELECT * FROM memory_revisions WHERE memory_id=%s ORDER BY version",(saved.memory_id,)).fetchall()==revisions
        assert conn.execute("SELECT status FROM memory_erasure_requests WHERE memory_id=%s",(saved.memory_id,)).fetchone()==("PENDING_RETENTION_REVIEW",)
        assert conn.execute("SELECT count(*) FROM outbox WHERE event_id=%s",(UUID(r["event_id"]),)).fetchone()==(1,)
        assert conn.execute("SELECT source_not_withdrawn(%s,%s,%s)",(uid,iid,independent.turn_id)).fetchone()==(True,)
        with pytest.raises(psycopg.Error,match="prepared Memory copy"):
            conn.execute("""INSERT INTO memory_claim_support(memory_id,version,conversation_id,source_turn_id,
                user_id,instance_id,source_quote) VALUES(%s,2,%s,%s,%s,%s,'I planted a rose.')""",
                (saved.memory_id,independent.conversation_id,independent.turn_id,uid,iid))
        with pytest.raises(psycopg.Error,match="prepared Memory copy"):
            conn.execute("UPDATE memory_revisions SET value_text='changed' WHERE memory_id=%s AND version=1",(saved.memory_id,))
        with pytest.raises(psycopg.Error,match="prepared Memory copy"):
            conn.execute("DELETE FROM memory_revisions WHERE memory_id=%s AND version=1",(saved.memory_id,))
        with pytest.raises(psycopg.Error):
            conn.execute("DELETE FROM memory_erasure_preparations WHERE request_id=%s",(change.request_id,))
    plan=call(dsn,preview_memory_erasure_plan,auth,MemoryErasurePlanRequest(memory_id=saved.memory_id,
        erasure_request_id=change.erasure_request_id,requested_version=2))
    assert plan["owner_preparation"]["state"]=="PREPARED_NOT_ERASED"
    assert plan["owner_preparation"]["historical_only"]
    assert not plan["erasure_authorized"] and not plan["inventory_complete"]
    assert invoke(app,cred,"memory-erasure-prepare-apply")["code"]=="INVALID_REQUEST"


@pytest.mark.parametrize("repeatable",[False,True])
def test_preparation_fences_old_snapshot_or_delayed_support(dsn,repeatable):
    uid,iid=seed(dsn)
    _,_,auth,_,saved,change=fixture(dsn,uid,iid)
    change=withdraw_all(dsn,auth,saved,change)
    independent=turn(dsn,uid,iid,uuid4(),"I planted a rose.")
    change=change.model_copy(update={"expected_historical_revision":revision(dsn,uid,iid)})
    draft=preview(dsn,auth,change)
    assert draft["eligible"],draft
    with psycopg.connect(dsn,autocommit=True) as conn:
        expected=psycopg.errors.SerializationFailure if repeatable else psycopg.Error
        with pytest.raises(expected) as caught:
            with conn.transaction():
                if repeatable:
                    conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
                conn.execute("""INSERT INTO memory_claim_support(memory_id,version,conversation_id,source_turn_id,
                    user_id,instance_id,source_quote) VALUES(%s,2,%s,%s,%s,%s,'I planted a rose.')""",
                    (saved.memory_id,independent.conversation_id,independent.turn_id,uid,iid))
                assert apply(dsn,auth,change,draft)["linked_owner_copies_frozen"]
        if not repeatable:
            assert "prepared Memory copy" in str(caught.value)
        assert conn.execute("SELECT count(*) FROM memory_claim_support WHERE memory_id=%s AND source_turn_id=%s",
                            (saved.memory_id,independent.turn_id)).fetchone()==(0,)
    assert apply(dsn,auth,change,draft)["replayed"]


def test_bounded_preview_and_cli_receipt(dsn,monkeypatch):
    import persona_agent.memory_erasure_preparation as owner
    uid,iid=seed(dsn)
    _,_,auth,_,saved,change=fixture(dsn,uid,iid)
    change=withdraw_all(dsn,auth,saved,change)
    with monkeypatch.context() as patch:
        patch.setattr(owner,"ROW_LIMIT",1)
        p=preview(dsn,auth,change)
        assert "OWNER_MANIFEST_BOUNDS_REACHED" in p["blockers"]
        assert "memory_revisions" in p["truncated_surfaces"] and not p["eligible"]
        with pytest.raises(VersionConflict):
            apply(dsn,auth,change,p)
    env={"PERSONA_ADMIN_DSN":dsn,"PERSONA_ADMIN_USER_ID":str(uid),
         "PERSONA_ADMIN_INSTANCE_ID":str(iid),"PERSONA_ADMIN_PRINCIPAL_ID":str(auth.principal_id)}
    def cli(args,body=""):
        out,err=StringIO(),StringIO()
        assert main(args,env=env,stdin=StringIO(body),stdout=out,stderr=err)==0,err.getvalue()
        return json.loads(out.getvalue())
    draft=cli(["memory-erasure-prepare-preview"],change.model_dump_json())
    assert draft["eligible"]
    r=cli(["memory-erasure-prepare-apply","--confirm",draft["approval_sha256"]],change.model_dump_json())
    assert cli(["memory-erasure-prepare-receipt","--request",str(change.request_id)])["event_id"]==r["event_id"]


def test_linked_candidate_manifest_drift_and_relink_denial(dsn):
    uid,iid=seed(dsn)
    _,_,auth,source,saved,change=fixture(dsn,uid,iid)
    linked=uuid4()
    with psycopg.connect(dsn,autocommit=True) as conn:
        # Seed the actual deterministic candidate relation for an original
        # exact source. No worker/queue is created by this fixture.
        conn.execute("""INSERT INTO memory_extraction_candidates(candidate_id,user_id,instance_id,
            conversation_id,source_turn_id,source_event_id,memory_kind,subject_key,predicate_key,
            value_text,source_quote,confidence,status,target_memory_id,target_version)
            VALUES(%s,%s,%s,%s,%s,%s,'PREFERENCE','user','favorite_drink','tea',
                   'My favorite drink is tea',0.96,'ADMITTED',%s,1)""",
            (linked,uid,iid,source.conversation_id,source.turn_id,source.event_id,saved.memory_id))
    change=withdraw_all(dsn,auth,saved,change)
    fresh=turn(dsn,uid,iid,uuid4(),"My favorite drink is coffee.")
    unlinked=uuid4()
    with psycopg.connect(dsn,autocommit=True) as conn:
        conn.execute("""INSERT INTO memory_extraction_candidates(candidate_id,user_id,instance_id,
            conversation_id,source_turn_id,source_event_id,memory_kind,subject_key,predicate_key,
            value_text,source_quote,confidence,status)
            VALUES(%s,%s,%s,%s,%s,%s,'PREFERENCE','user','favorite_drink','coffee',
                   'My favorite drink is coffee',0.96,'PENDING')""",
            (unlinked,uid,iid,fresh.conversation_id,fresh.turn_id,fresh.event_id))
    change=change.model_copy(update={"expected_historical_revision":revision(dsn,uid,iid)})
    draft=preview(dsn,auth,change)
    assert draft["eligible"] and draft["owner_counts"]["memory_extraction_candidates"]==1
    with psycopg.connect(dsn,autocommit=True) as conn:
        conn.execute("UPDATE memory_extraction_candidates SET status='STALE' WHERE candidate_id=%s",(linked,))
    changed=preview(dsn,auth,change)
    assert changed["manifest_sha256"]!=draft["manifest_sha256"]
    assert "HISTORICAL_REVISION_CHANGED" in changed["blockers"]
    with pytest.raises(VersionConflict):
        apply(dsn,auth,change,draft)
    change=change.model_copy(update={"expected_historical_revision":revision(dsn,uid,iid)})
    ready=preview(dsn,auth,change)
    assert ready["eligible"]
    assert apply(dsn,auth,change,ready)["linked_owner_copies_frozen"]
    with psycopg.connect(dsn,autocommit=True) as conn:
        with pytest.raises(psycopg.Error,match="prepared Memory copy"):
            conn.execute("""UPDATE memory_extraction_candidates SET target_memory_id=NULL,target_version=NULL
                            WHERE candidate_id=%s""",(linked,))
        with pytest.raises(psycopg.Error,match="prepared Memory copy"):
            conn.execute("""UPDATE memory_extraction_candidates SET target_memory_id=%s,target_version=2,status='CONFLICT'
                            WHERE candidate_id=%s""",(saved.memory_id,unlinked))
        assert conn.execute("SELECT target_memory_id,target_version,status FROM memory_extraction_candidates WHERE candidate_id=%s",
                            (linked,)).fetchone()==(saved.memory_id,1,"STALE")
        # A same-slot but unlinked candidate remains independent and editable.
        conn.execute("UPDATE memory_extraction_candidates SET status='STALE' WHERE candidate_id=%s",(unlinked,))
        assert conn.execute("SELECT target_memory_id,status FROM memory_extraction_candidates WHERE candidate_id=%s",
                            (unlinked,)).fetchone()==(None,"STALE")
    assert apply(dsn,auth,change,ready)["replayed"]
