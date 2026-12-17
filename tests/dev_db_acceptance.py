"""Explicit Docker/PostgreSQL acceptance using an invocation-owned synthetic DB.

Do not collect in the ordinary regression suite. Requires an isolated runner,
local Docker socket and an unused loopback port 55432.
"""
import hashlib
import os
from pathlib import Path
import shutil
import tempfile

import psycopg
import pytest

from scripts import dev_db as db
from scripts import dev_tasks as tasks
from scripts import dev_sessions as sessions
from scripts import dev_db_config as cfg


def test_managed_database_lifecycle(monkeypatch):
    assert os.environ.get("DEV_DB_ACCEPTANCE_DISPOSABLE") == "1"
    assert not any(k.startswith("PG") and k != "PGPASSFILE" for k in os.environ)
    with tempfile.TemporaryDirectory(prefix="pdev-", dir="/tmp") as raw:
        root = Path(raw)
        shutil.copyfile(db.ROOT / "compose.development.yaml", root / "compose.development.yaml")
        (root / "migrations").symlink_to(db.ROOT / "migrations", target_is_directory=True)
        monkeypatch.setenv("XDG_RUNTIME_DIR", str(root))
        monkeypatch.delenv("PERSONA_RUNTIME_DIR", raising=False)
        managed = db.ManagedDB(root)
        assert managed.resources() == (False, None)
        try:
            with managed.exclusive():
                # Same runtime owner lock excludes overlapping database actions.
                with pytest.raises(db.DevDBError, match="Stop the managed runtime"):
                    with managed.exclusive():
                        pytest.fail("unexpected second ownership lock")
                managed.setup()
                assert managed.status()["migrations"] == "NOT_INITIALIZED"
                with managed.connect() as conn:
                    conn.execute("CREATE TABLE public.untracked_probe(id integer)")
                with pytest.raises(db.DevDBError, match="Untracked nonempty"):
                    managed.migrate()
                with managed.connect() as conn:
                    conn.execute("DROP TABLE public.untracked_probe")
                plan = db.migration_plan(root)
                assert managed.migrate() == len(plan)
                assert managed.migrate() == 0
                assert managed.status()["migrations_pending"] == 0

                # Failed migration DDL and its journal entry roll back together.
                sql = "CREATE TABLE public.rollback_probe(id integer); SELECT 1/0;"
                bad = plan + [("9999_test_failure.sql", hashlib.sha256(sql.encode()).hexdigest(), sql)]
                with managed.connect() as conn:
                    with pytest.raises(psycopg.errors.DivisionByZero):
                        db.apply_migrations(conn, managed.project, bad)
                    assert conn.execute("SELECT to_regclass('public.rollback_probe')").fetchone()[0] is None
                    assert len(db.history(conn)) == len(plan)
                    changed = [(*plan[0][:1], "0" * 64, plan[0][2]), *plan[1:]]
                    with pytest.raises(db.DevDBError, match="history"):
                        db.apply_migrations(conn, managed.project, changed)
                assert managed.create_persona(label="Synthetic development", model="qwen2.5:0.5b")
                first = tasks.load(managed.profile)
                assert not managed.create_persona(label="Do not rename", model="qwen2.5:7b")
                assert tasks.load(managed.profile) == first
                # Recover the same persona after interrupted local profile publication.
                managed.profile.unlink()
                assert not managed.create_persona(label="Do not rename", model="qwen2.5:0.5b")
                assert tasks.load(managed.profile) == first
                with managed.connect() as conn:
                    assert conn.execute("SELECT count(*) FROM users").fetchone()[0] == 1
                    assert conn.execute("SELECT label FROM persona_instances").fetchone()[0] == "Synthetic development"
                    assert conn.execute("SELECT generation,mode FROM persona_selection").fetchone() == (1, "FOREGROUND")
                    assert conn.execute("""SELECT capacity_units,p0_reserved_units
                        FROM execution_resource_pools WHERE resource_key='cognition.llm'""").fetchone() == (2, 1)
                    with pytest.raises(db.DevDBError, match="Other database clients"):
                        managed.stop()
                # Managed credentials use real owner issuance/authentication.
                from persona_agent.application_auth import authenticate_application, revoke_application_session
                from persona_agent.inspection import (check_inspection_access, InspectionAction,
                    revoke_inspection_session)
                from persona_agent.lifecycle import TrustedPlatformActor
                from persona_agent.runtime import PermissionDenied
                from uuid import UUID
                user = UUID(first["DEV_USER_ID"])
                instance = UUID(first["DEV_INSTANCE_ID"])
                operator = TrustedPlatformActor(user_id=user, source_id="acceptance.operator")
                app = sessions.acquire(root, first, {}, "application")
                inspection = sessions.acquire(root, first, {}, "inspection")
                assert sessions.acquire(root, first, {}, "application") == app
                assert sessions.acquire(root, first, {}, "inspection") == inspection
                for kind in sessions.KINDS:
                    assert (managed.directory / f"local-{kind}.json").stat().st_mode & 0o777 == 0o600
                with managed.connect() as conn:
                    original = authenticate_application(conn, app)
                    observer = check_inspection_access(conn, inspection, instance, InspectionAction.READ_METADATA)
                    assert original.user_id == observer.user_id == user
                    assert original.instance_id == observer.instance_id == instance
                    with pytest.raises(PermissionDenied):
                        check_inspection_access(conn, inspection, instance, InspectionAction.ADMIN_MUTATION)
                    # Simulate elapsed TTL in disposable test data only; preserve
                    # the original schema's expiry-after-creation invariant.
                    conn.execute("""UPDATE application_sessions SET
                        created_at=clock_timestamp()-interval '2 hours',
                        expires_at=clock_timestamp()-interval '1 hour' WHERE session_id=%s""",
                        (original.session_id,))
                renewed = sessions.acquire(root, first, {}, "application")
                assert renewed != app
                with managed.connect() as conn:
                    identity = authenticate_application(conn, renewed)
                    assert identity.conversation_id == original.conversation_id
                    with pytest.raises(PermissionDenied):
                        authenticate_application(conn, app)
                    revoke_application_session(conn, operator, identity.session_id)
                    revoke_inspection_session(conn, operator, observer.session_id)
                with pytest.raises(sessions.SessionError, match="revoked"):
                    sessions.acquire(root, first, {}, "application")
                with pytest.raises(sessions.SessionError, match="revoked"):
                    sessions.acquire(root, first, {}, "inspection")
                # Deleting a local bearer is not permission to reissue it.
                (managed.directory / "local-application.json").unlink()
                with pytest.raises(sessions.SessionError, match="revoked"):
                    sessions.acquire(root, first, {}, "application")
                recovered = sessions.acquire(root, first, {}, "application", recover=True)
                recovered_inspection = sessions.acquire(root, first, {}, "inspection", recover=True)
                with managed.connect() as conn:
                    assert authenticate_application(conn, recovered).conversation_id == original.conversation_id
                    assert check_inspection_access(conn, recovered_inspection, instance,
                        InspectionAction.READ_METADATA).principal_id == UUID(first["DEV_PRINCIPAL_ID"])
                (managed.directory / "local-inspection.json").unlink()
                with pytest.raises(sessions.SessionError, match="lost or mismatched"):
                    sessions.acquire(root, first, {}, "inspection")
                recovered_inspection = sessions.acquire(root, first, {}, "inspection", recover=True)
                with pytest.raises(sessions.SessionError, match="not the managed"):
                    sessions.acquire(root, dict(first, DEV_PRINCIPAL_ID=str(UUID(int=999))), {}, "application")
                with pytest.raises(sessions.SessionError, match="Restore startup is blocked"):
                    sessions.acquire(root, first, {"PERSONA_RESTORE_QUARANTINE": "1"}, "application")
                # Fixture-only selection change exercises the startup fence;
                # no application code changes a selection automatically.
                with managed.connect() as conn:
                    conn.execute("UPDATE persona_selection SET generation=2 WHERE user_id=%s", (user,))
                with pytest.raises(sessions.SessionError, match="generation changed"):
                    sessions.acquire(root, first, {}, "application")
                recovered = sessions.acquire(root, first, {}, "application", recover=True)
                with managed.connect() as conn:
                    assert authenticate_application(conn, recovered).generation == 2
                    assert authenticate_application(conn, recovered).conversation_id == original.conversation_id
                managed.stop()
                stopped = managed.status()
                assert stopped["persistent_volume"] and not stopped["running"]
                managed.setup()
                assert managed.migrate() == 0
                assert managed.status()["initial_persona"]
                assert tasks.load(managed.profile) == first
                assert sessions.acquire(root, first, {}, "application") == recovered
                assert sessions.acquire(root, first, {}, "inspection") == recovered_inspection
                with managed.connect() as conn:
                    assert conn.execute("SELECT count(*) FROM users").fetchone()[0] == 1
                from scripts import dev_reset
                from scripts.dev_admin import Deployment
                from persona_agent.admin_deployment import RoutingEdit
                from persona_agent.runtime import VersionConflict
                password=(managed.directory/"password").read_bytes()
                # Real managed deployment settings and scoped issuer.
                deployment=Deployment(managed,first,{},"run-all")
                view=deployment.view()
                with pytest.raises(VersionConflict):
                    deployment.save(RoutingEdit(routing="legacy",model=first["DEV_MODEL"],
                        expected_revision="0"*64,confirmed=True))
                with pytest.raises(ValueError,match="required workload"):
                    deployment.save(RoutingEdit(routing="registry",model=first["DEV_MODEL"],
                        expected_revision=view.revision,confirmed=True))
                # Create the required workload policies using the same pure
                # graph edit used by the dashboard and existing registry owner.
                from persona_agent.admin_model_contracts import EditRequest,apply_edit
                from persona_agent.model_registry_contracts import RegistrySnapshot,RegistrySpec,ReplaceRegistry
                from persona_agent.model_registry import replace_registry,REGISTRY_OPERATOR
                from uuid import uuid4
                snapshot=RegistrySnapshot(user_id=user,revision=0,spec=RegistrySpec())
                provider_id=uuid4()
                for workload in ("CONVERSATION","SHORT_SUMMARY","LONG_SUMMARY","COGNITIVE_REFLECTION","GOAL_EVALUATION"):
                    edit=EditRequest(expected_revision="0",edit=dict(action="ASSIGN_LOCAL_MODEL",
                        workload=workload,provider_id=provider_id,profile_id=uuid4(),
                        endpoint="http://127.0.0.1:11434",model=first["DEV_MODEL"],
                        timeout_seconds=90,thinking=None,structured=workload=="COGNITIVE_REFLECTION")).edit
                    snapshot=RegistrySnapshot(user_id=user,revision=0,spec=apply_edit(snapshot,edit,None))
                with managed.connect() as conn:
                    replace_registry(conn,TrustedPlatformActor(user_id=user,source_id=REGISTRY_OPERATOR),
                        ReplaceRegistry(instance_id=instance,request_id=uuid4(),expected_revision=0,spec=snapshot.spec))
                saved=deployment.save(RoutingEdit(routing="registry",model=first["DEV_MODEL"],
                    expected_revision=view.revision,confirmed=True))
                assert saved.routing=="registry" and tasks.load(managed.profile)["DEV_ROUTING"]=="registry"
                assert deployment.env()["PERSONA_MODEL_ROUTING"]=="registry"
                issued=deployment.issue(120)
                with managed.connect() as conn:
                    assert authenticate_application(conn,issued["application"]).user_id==user
                    assert check_inspection_access(conn,issued["inspection"],instance,
                        InspectionAction.READ_METADATA).principal_id==UUID(first["DEV_PRINCIPAL_ID"])
                # Managed issuer must preserve the Return path on reconnect.
                from types import SimpleNamespace
                from persona_agent.application_host import AuthenticatedTextApplication
                from psycopg.conninfo import make_conninfo
                from test_phase1_conversation import FakeGateway
                from test_p35_f6c_authenticated_lifecycle import preview,approve
                gateway=FakeGateway()
                launch_env=deployment.env()
                app=AuthenticatedTextApplication(make_conninfo(launch_env["PERSONA_APPLICATION_DSN"],
                    passfile=launch_env["PGPASSFILE"]),gateway)
                original=SimpleNamespace(token=issued["application"])
                assert approve(app,original,preview(app,original,"DEPART"))["mode"]=="BACKGROUND"
                restarted=Deployment(managed,tasks.load(managed.profile),{},"run-all")
                background=restarted.issue(120)
                assert set(background)=={"inspection","lifecycle"}
                recovery=SimpleNamespace(token=background["lifecycle"])
                from persona_agent.runtime import StaleSelection
                with pytest.raises(StaleSelection):
                    restarted.issue_application(120,2)
                assert approve(app,recovery,preview(app,recovery,"RETURN"))["mode"]=="FOREGROUND"
                with managed.connect() as conn:
                    with pytest.raises(PermissionDenied):
                        authenticate_application(conn,recovery.token)
                with pytest.raises(StaleSelection):
                    restarted.issue_application(120,1)
                ordinary=restarted.issue_application(120,2)
                with managed.connect() as conn:
                    assert authenticate_application(conn,ordinary).instance_id==instance
                assert not gateway.calls
                # Refuse open clients and a live dashboard before publishing intent.
                with managed.connect() as conn:
                    with pytest.raises(db.DevDBError,match="Other database clients"):
                        dev_reset.reset(managed)
                with cfg.dashboard_lock(root):
                    with pytest.raises(db.DevDBError,match="Close the managed dashboard"):
                        dev_reset.reset(managed)
                assert not cfg.reset_pending(root)
                # Interrupt only after recreation and migration; resume must
                # preserve the new DB identity, not drop it a second time.
                original_bootstrap=db.bootstrap
                def interrupt(*args,**kwargs):
                    raise RuntimeError("test interruption")
                monkeypatch.setattr(db,"bootstrap",interrupt)
                with pytest.raises(RuntimeError,match="test interruption"):
                    dev_reset.reset(managed)
                assert cfg.reset_pending(root)
                with pytest.raises(db.DevDBError,match="Reset incomplete"):
                    managed.migrate()
                with dev_reset.maintenance(managed) as control:
                    replacement_oid=dev_reset.database_row(control)[0]
                monkeypatch.setattr(db,"bootstrap",original_bootstrap)
                fresh=dev_reset.reset(managed)
                assert not cfg.reset_pending(root)
                assert tasks.load(managed.profile)==fresh
                assert fresh["DEV_MODEL"]==first["DEV_MODEL"] and fresh["DEV_ROUTING"]=="legacy"
                assert all(fresh[key]!=first[key] for key in ("DEV_USER_ID","DEV_INSTANCE_ID","DEV_PRINCIPAL_ID"))
                assert (managed.directory/"password").read_bytes()==password
                assert managed.migrate()==0
                with dev_reset.maintenance(managed) as control:
                    assert dev_reset.database_row(control)[0]==replacement_oid
                with managed.connect() as conn:
                    assert conn.execute("SELECT count(*) FROM users").fetchone()==(1,)
                    assert conn.execute("SELECT label FROM persona_instances").fetchone()==("Synthetic development",)
                    assert conn.execute("SELECT generation,mode FROM persona_selection").fetchone()==(1,"FOREGROUND")
                    assert conn.execute("SELECT count(*) FROM application_sessions").fetchone()==(0,)
                    assert conn.execute("SELECT count(*) FROM inspection_sessions").fetchone()==(0,)
                    assert conn.execute("SELECT count(*) FROM model_registry_revisions").fetchone()==(0,)
                    assert conn.execute("SELECT count(*) FROM conversation_turns").fetchone()==(0,)
                assert all(not (managed.directory/f"local-{kind}.json").exists() for kind in sessions.KINDS)
                assert sessions.acquire(root,fresh,{},"application")!=recovered
                assert sessions.acquire(root,fresh,{},"inspection")!=recovered_inspection
                managed.stop()
        finally:
            # Test only: remove exactly the new random project's validated
            # resources. The actual reset preserves the owned Docker volume.
            volume, container = managed.resources()
            if volume or container:
                managed.compose("down", "--volumes")
        assert managed.resources() == (False, None)
