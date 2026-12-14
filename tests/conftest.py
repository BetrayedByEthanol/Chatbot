"""Integration suite applies ordered SQL migrations to a disposable test DB."""

from contextlib import contextmanager
import os
from pathlib import Path

import pytest


def apply_test_migrations(value):
    psycopg = pytest.importorskip("psycopg")
    migrations = sorted((Path(__file__).resolve().parents[1] / "migrations").glob("*.sql"))
    with psycopg.connect(value, autocommit=True) as connection:
        for migration in migrations:
            with connection.transaction():
                connection.execute(migration.read_text())


@pytest.fixture(scope="session")
def _shared_dsn():
    value = os.environ.get("TEST_DATABASE_URL")
    if not value:
        pytest.skip("Set TEST_DATABASE_URL to run PostgreSQL integration tests")
    apply_test_migrations(value)
    return value


@pytest.fixture(scope="session")
def dsn(_shared_dsn):
    return _shared_dsn


@contextmanager
def _isolated_test_database(shared_dsn):
    """Opt-in CI isolation for the measured shared-outbox hotspots.

    The serial comparator and existing local tests keep the original fixture
    semantics. Parallel CI owns its disposable service and grants CREATEDB.
    Never reset, truncate, or clone the caller's populated database.
    """
    if os.environ.get("CI_OPT_ISOLATE_DB") != "1":
        yield shared_dsn
        return

    from psycopg.conninfo import make_conninfo
    from scripts.persona_e2e import create_isolated_database, drop_isolated_database

    admin_dsn = make_conninfo(shared_dsn, dbname="postgres")
    db_name, clean_dsn = create_isolated_database(admin_dsn)
    try:
        apply_test_migrations(clean_dsn)
        yield clean_dsn
    finally:
        drop_isolated_database(admin_dsn, db_name)


@pytest.fixture
def isolated_dsn(_shared_dsn):
    with _isolated_test_database(_shared_dsn) as value:
        yield value


@pytest.fixture(scope="module")
def isolated_module_dsn(_shared_dsn):
    """Retain module-local history but exclude unrelated suite backlog."""
    with _isolated_test_database(_shared_dsn) as value:
        yield value
