"""Scoped v2 checkpoint and actual supported startup paths, synthetic fixtures only."""
from dataclasses import replace
import json
import threading
from uuid import uuid4

import pytest
psycopg=pytest.importorskip("psycopg")
from psycopg.rows import dict_row

from persona_agent.memory_post_restore import (capture_post_activation_checkpoint,
    verify_post_activation_checkpoint,_post_snapshot,_compare_post_checkpoint)
from persona_agent.memory_post_restore_contracts import PostActivationRestoreCheckpoint,post_checkpoint_digest
from persona_agent.restore_startup import (database_startup_blockers,startup_blockers,
    require_service_startup,RestoreStartupBlocked)
from persona_agent.memory_restore_schema import retention_schema_evidence
from persona_agent.memory_restore import _snapshot
from persona_agent.local_runtime import Settings,check_dependencies,_ready
from persona_agent.local_worker import run
from persona_agent.application_host import AuthenticatedTextApplication
from persona_agent.runtime import PermissionDenied
from test_p35_f7c3d4_memory_erasure_preparation import fixture,withdraw_all,preview,apply
from test_p35_f7c3d7_memory_audit_restore import cli
from test_p35_f7c3d8_audit_persistence import _ARCHIVE,_RETIRE as RETIRE_RECEIPT
from test_p35_f7c3d9_journal_disposition import _RETIRE as RETIRE_EVENT
from test_p35_f7c3d10_terminal_dispositions import _CLEAR,_TERMINAL,_OUTBOX
from test_phase1_conversation import seed,call,FakeGateway
from test_p35_f1_inspection import snapshot


def test_v2_offline_checkpoint_detects_post_activation_drift(dsn):
    uid,iid,sibling=seed(dsn,two=True)
    _,_,auth,source,saved,change=fixture(dsn,uid,iid)
    mid,eid=saved.memory_id,saved.event_id
    cid=uuid4()
    with psycopg.connect(dsn,autocommit=True) as conn:
        conn.execute("""INSERT INTO memory_extraction_candidates(candidate_id,user_id,instance_id,
            conversation_id,source_turn_id,source_event_id,memory_kind,subject_key,predicate_key,
            value_text,source_quote,confidence,status,target_memory_id,target_version)
            VALUES(%s,%s,%s,%s,%s,%s,'PREFERENCE','user','favorite_drink','tea',
                   'My favorite drink is tea',0.96,'ADMITTED',%s,1)""",
            (cid,uid,iid,source.conversation_id,source.turn_id,source.event_id,mid))
        receipt_id=conn.execute("""SELECT receipt_id FROM command_receipts
            WHERE user_id=%s AND instance_id=%s AND command_type='memory.admit.v1'
              AND result_json->>'memory_id'=%s""",(uid,iid,str(mid))).fetchone()[0]
    change=withdraw_all(dsn,auth,saved,change)
    assert apply(dsn,auth,change,preview(dsn,auth,change))["identity_reserved"]
    before=snapshot(dsn,uid)
    captured=call(dsn,capture_post_activation_checkpoint,auth)
    expected=PostActivationRestoreCheckpoint.model_validate(captured["checkpoint"])
    digest=captured["checkpoint_sha256"]
    assert digest==post_checkpoint_digest(expected)
    assert not captured["startup_authorized"] and not captured["restoration_complete"]
    matched=call(dsn,verify_post_activation_checkpoint,auth,expected,expected_sha256=digest)
    assert matched["checkpoint_matches"] and not matched["startup_authorized"],matched
    for wrong,sha in ((replace(auth,instance_id=sibling),digest),(auth,"0"*64)):
        with pytest.raises(PermissionDenied):
            call(dsn,verify_post_activation_checkpoint,wrong,expected,expected_sha256=sha)
    code,body,err=cli(dsn,auth,["memory-post-restore-verify","--expected-sha256",digest],
                      expected.model_dump_json())
    assert code==0 and body["checkpoint_matches"],err
    assert "tea" not in expected.model_dump_json()

    with psycopg.connect(dsn,autocommit=True,row_factory=dict_row) as conn:
        assert startup_blockers(conn,full=True)==[]
        with conn.transaction(force_rollback=True):
            conn.execute("SET LOCAL lock_timeout='2s'")
            with conn.cursor() as cur:
                assert not database_startup_blockers(cur)
                _,blockers=retention_schema_evidence(cur)
                assert not blockers,blockers
            consumer="f7c3d11-"+uuid4().hex
            did=uuid4()
            conn.execute("INSERT INTO event_consumers(consumer_id) VALUES(%s)",(consumer,))
            conn.execute("INSERT INTO event_deliveries(delivery_id,event_id,consumer_id) VALUES(%s,%s,%s)",
                         (did,eid,consumer))
            conn.execute("UPDATE outbox SET dispatched_at=NULL WHERE event_id=%s",(eid,))
            for table,guard in (
                ("command_receipts","memory_receipts_retirement_activation_disabled"),
                ("memory_candidate_audit","memory_candidate_audit_activation_disabled"),
                ("events","memory_journal_retirement_activation_disabled"),
                ("events","memory_journal_payload_activation_disabled"),
                ("event_deliveries","memory_delivery_terminal_activation_disabled"),
                ("outbox","memory_outbox_terminal_activation_disabled"),
            ):
                conn.execute(f"ALTER TABLE {table} DROP CONSTRAINT {guard}")
            conn.execute(_ARCHIVE,(uid,iid,cid,source.turn_id,source.event_id,mid,eid))
            conn.execute(RETIRE_RECEIPT,(receipt_id,))
            conn.execute(RETIRE_EVENT,(mid,uuid4(),eid))
            conn.execute(_CLEAR,(uuid4(),eid))
            conn.execute(_TERMINAL,(uuid4(),did))
            conn.execute(_OUTBOX,(uuid4(),eid))
            with conn.cursor() as cur:
                current,blockers=_post_snapshot(cur,auth)
                assert not blockers,blockers
                difference,failures=_compare_post_checkpoint(expected,current,blockers)
                assert {"candidate_identity_reservations","candidate_decision_archives",
                    "prepared_memory_receipts","prepared_journal_events","prepared_event_deliveries",
                    "prepared_event_outbox","retention_schema"}<=set(difference)
                assert "CHECKPOINT_SURFACES_CHANGED" in failures
                assert _compare_post_checkpoint(current,current,blockers)==([],[])
                assert "AUDIT_ACTIVATION_GUARDS_NOT_VERIFIED" in database_startup_blockers(cur)
                _,legacy_blockers=_snapshot(cur,auth)
                assert "AUDIT_ACTIVATION_GUARDS_NOT_VERIFIED" in legacy_blockers
            # Disable one required safety trigger only inside a nested
            # synthetic rollback. Exact local schema gate must reject it.
            with conn.transaction(force_rollback=True):
                conn.execute("ALTER TABLE events DISABLE TRIGGER protect_memory_journal_replay")
                with conn.cursor() as cur:
                    _,blockers=retention_schema_evidence(cur)
                    assert "RETENTION_SCHEMA_TRIGGERS_INCONSISTENT" in blockers
        assert startup_blockers(conn,full=True)==[]
    assert snapshot(dsn,uid)==before
    assert call(dsn,verify_post_activation_checkpoint,auth,expected,expected_sha256=digest)["checkpoint_matches"]


def test_runtime_quarantine_blocks_application_and_workers_before_work(dsn,monkeypatch):
    uid,iid=seed(dsn)
    app,cred,auth,_,_,_=fixture(dsn,uid,iid)
    from persona_agent.local_runtime import service_environment
    from persona_agent import memory_extraction,memory_model_extraction
    settings=Settings(dsn,None,True,("text",))
    assert _ready(check_dependencies(settings,probe=False))
    baseline=call(dsn,capture_post_activation_checkpoint,auth)
    cp=PostActivationRestoreCheckpoint.model_validate(baseline["checkpoint"])
    monkeypatch.setenv("PERSONA_RESTORE_QUARANTINE","1")
    assert service_environment({"PERSONA_RESTORE_QUARANTINE":"1"})["PERSONA_RESTORE_QUARANTINE"]=="1"
    report=check_dependencies(settings,probe=False)
    assert not _ready(report) and report["restore_blockers"]==["RESTORE_QUARANTINE_ACTIVE"]
    assert report["provider"]=="NOT_CHECKED"
    with pytest.raises(RestoreStartupBlocked):
        require_service_startup(dsn)
    with pytest.raises(RestoreStartupBlocked):
        run("text",dsn,threading.Event(),model=None)
    assert memory_extraction.main(["--dsn",dsn,"--once"])==4
    assert memory_model_extraction.main(["--dsn",dsn,"--once"])==4
    before=snapshot(dsn,uid)
    req=json.dumps({"token":cred.token,"request":{"action":"status"}}).encode()
    assert app.handle(req)=={"type":"error","code":"RESTORE_STARTUP_BLOCKED"}
    # Even an exact offline match cannot release external quarantine.
    result=call(dsn,verify_post_activation_checkpoint,auth,cp,expected_sha256=baseline["checkpoint_sha256"])
    assert result["checkpoint_matches"] and not result["startup_authorized"]
    assert app.handle(req)=={"type":"error","code":"RESTORE_STARTUP_BLOCKED"}
    assert snapshot(dsn,uid)==before


def test_unprepared_tombstone_cannot_be_certified(dsn):
    from persona_agent.admin_configuration import LocalConfigurationAuthority
    from test_p35_f7c3d5_memory_identity import setup,_RECORD_CLEAR,_REVISION_CLEAR
    uid,iid=seed(dsn)
    _,_,saved,_=setup(dsn,uid,iid)
    auth=LocalConfigurationAuthority(uid,iid,uuid4())
    with psycopg.connect(dsn,autocommit=True,row_factory=dict_row) as conn:
        with conn.transaction(force_rollback=True):
            conn.execute("ALTER TABLE memory_records DROP CONSTRAINT memory_records_tombstone_activation_disabled")
            conn.execute("ALTER TABLE memory_revisions DROP CONSTRAINT memory_revisions_tombstone_activation_disabled")
            conn.execute("SET CONSTRAINTS ALL IMMEDIATE")
            conn.execute(_REVISION_CLEAR,(saved.memory_id,))
            conn.execute(_RECORD_CLEAR,(saved.memory_id,))
            with conn.cursor() as cur:
                _,blockers=_post_snapshot(cur,auth)
                assert "UNPREPARED_TOMBSTONE" in blockers
                assert "TOMBSTONE_ACTIVATION_GUARDS_NOT_VERIFIED" in database_startup_blockers(cur)
        assert startup_blockers(conn,full=True)==[]
