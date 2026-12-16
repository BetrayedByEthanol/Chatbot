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
                managed.stop()
                stopped = managed.status()
                assert stopped["persistent_volume"] and not stopped["running"]
                managed.setup()
                assert managed.migrate() == 0
                assert managed.status()["initial_persona"]
                assert tasks.load(managed.profile) == first
                with managed.connect() as conn:
                    assert conn.execute("SELECT count(*) FROM users").fetchone()[0] == 1
                managed.stop()
        finally:
            # Test only: remove exactly the new random project's validated
            # resources. No deletion/reset action exists in the actual helper.
            volume, container = managed.resources()
            if volume or container:
                managed.compose("down", "--volumes")
        assert managed.resources() == (False, None)
