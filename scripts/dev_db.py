"""Explicit persistent synthetic-development database commands.

No adoption, production migration, automatic service startup or public
identity endpoint. Docker/DB ownership is local to this trusted checkout.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import time
from uuid import uuid4

from scripts import dev_tasks as tasks
from scripts import dev_db_config as cfg

ROOT = tasks.ROOT
JOURNAL = "persona_dev_setup"
ACTIONS = ("setup-db", "migrate-db", "create-persona", "db-status", "stop-db", "reset-db")


class DevDBError(ValueError):
    """Fixed, safe operator messages."""


def migration_plan(root):
    paths = sorted((root / "migrations").glob("*.sql"))
    if not paths or any(not re.fullmatch(r"[0-9]{4}_[A-Za-z0-9_]+\.sql", p.name) for p in paths):
        raise DevDBError("Missing or invalid ordered migration files.")
    numbers = [int(p.name[:4]) for p in paths]
    if len(set(numbers)) != len(numbers):
        raise DevDBError("Duplicate migration sequence numbers.")
    result = []
    for path in paths:
        raw = path.read_bytes()
        result.append((path.name, hashlib.sha256(raw).hexdigest(), raw.decode("utf-8")))
    return result


def pending(plan, recorded):
    expected = [(i, name, digest) for i, (name, digest, _) in enumerate(plan, 1)]
    if len(recorded) > len(expected) or list(recorded) != expected[:len(recorded)]:
        raise DevDBError("Migration history is unknown or changed; do not repair or replay automatically.")
    return plan[len(recorded):]


def require_idle_db(conn):
    count = conn.execute("""SELECT count(*) FROM pg_stat_activity
        WHERE datname=current_database() AND pid<>pg_backend_pid()
          AND backend_type='client backend'""").fetchone()[0]
    if count:
        raise DevDBError("Other database clients are connected. Stop the runtime and close clients first.")


def initialize_journal(conn, project):
    exists = conn.execute("SELECT to_regnamespace(%s) IS NOT NULL", (JOURNAL,)).fetchone()[0]
    if not exists:
        # Same empty-database boundary as the existing manual quickstart.
        populated = conn.execute("""
            SELECT EXISTS (SELECT 1 FROM pg_namespace
                WHERE nspname NOT IN ('pg_catalog','information_schema','public')
                AND nspname NOT LIKE 'pg_toast%' AND nspname NOT LIKE 'pg_temp_%')
            OR EXISTS (SELECT 1 FROM pg_class c JOIN pg_namespace n
                ON n.oid=c.relnamespace WHERE n.nspname='public')
            OR EXISTS (SELECT 1 FROM pg_proc p JOIN pg_namespace n
                ON n.oid=p.pronamespace WHERE n.nspname='public')
            OR EXISTS (SELECT 1 FROM pg_type t JOIN pg_namespace n
                ON n.oid=t.typnamespace WHERE n.nspname='public')
            OR EXISTS (SELECT 1 FROM pg_extension WHERE extname<>'plpgsql')
        """).fetchone()[0]
        if populated:
            raise DevDBError("Untracked nonempty database; automatic adoption is forbidden.")
        with conn.transaction():
            conn.execute("CREATE SCHEMA persona_dev_setup")
            conn.execute("""CREATE TABLE persona_dev_setup.identity (
                singleton boolean PRIMARY KEY CHECK(singleton), project text NOT NULL)""")
            conn.execute("""CREATE TABLE persona_dev_setup.migrations (
                position integer PRIMARY KEY CHECK(position>0),
                filename text NOT NULL UNIQUE, sha256 text NOT NULL,
                applied_at timestamptz NOT NULL DEFAULT now())""")
            conn.execute("""CREATE TABLE persona_dev_setup.bootstrap (
                singleton boolean PRIMARY KEY CHECK(singleton), user_id uuid NOT NULL,
                definition_id uuid NOT NULL, instance_id uuid NOT NULL,
                principal_id uuid NOT NULL)""")
            conn.execute("INSERT INTO persona_dev_setup.identity VALUES (true,%s)", (project,))
    require_journal(conn, project)


def require_journal(conn, project):
    if conn.execute("SELECT to_regclass('persona_dev_setup.identity')").fetchone()[0] is None:
        raise DevDBError("Database is not journaled; run just migrate-db first.")
    if conn.execute("SELECT project FROM persona_dev_setup.identity").fetchall() != [(project,)]:
        raise DevDBError("Managed database identity mismatch.")


def history(conn):
    return conn.execute("""SELECT position,filename,sha256
        FROM persona_dev_setup.migrations ORDER BY position""").fetchall()


def apply_migrations(conn, project, plan):
    require_idle_db(conn)
    initialize_journal(conn, project)
    recorded = history(conn)
    remaining = pending(plan, recorded)
    for position, (name, digest, sql) in enumerate(remaining, len(recorded) + 1):
        # Match the existing migration fixture: one transaction per migration,
        # with its checksum journal entry in that same transaction.
        with conn.transaction():
            conn.execute(sql)
            conn.execute("INSERT INTO persona_dev_setup.migrations(position,filename,sha256) VALUES (%s,%s,%s)",
                         (position, name, digest))
    return len(remaining)


def bootstrap(conn, project, plan, label):
    require_idle_db(conn)
    require_journal(conn, project)
    if pending(plan, history(conn)):
        raise DevDBError("Pending migrations; run just migrate-db first.")
    receipt = conn.execute("""SELECT user_id,definition_id,instance_id,principal_id
        FROM persona_dev_setup.bootstrap WHERE singleton""").fetchone()
    if receipt is not None:
        # Never reactivate a user, reselect a persona or change its identity.
        if conn.execute("SELECT 1 FROM persona_instances WHERE user_id=%s AND id=%s AND persona_id=%s",
                        (receipt[0], receipt[2], receipt[1])).fetchone() is None:
            raise DevDBError("Initial persona no longer exists; use trusted owner provisioning.")
        return receipt, False
    if any(conn.execute(f"SELECT EXISTS(SELECT 1 FROM {table})").fetchone()[0]
           for table in ("users", "persona_definitions", "persona_instances", "persona_selection")):
        raise DevDBError("Existing persona state without a bootstrap receipt; do not adopt it.")
    # Pool configuration uses the existing owner's separate short transactions.
    # An interruption before the seed can be retried without changing a pool.
    # A recorded bootstrap is never used to re-create a later removed pool.
    initial_pools(conn)
    with conn.transaction():
        if any(conn.execute(f"SELECT EXISTS(SELECT 1 FROM {table})").fetchone()[0]
               for table in ("users", "persona_definitions", "persona_instances", "persona_selection")):
            raise DevDBError("Persona state changed during initialization.")
        user, definition, instance, principal = (uuid4() for _ in range(4))
        conn.execute("INSERT INTO users(id) VALUES (%s)", (user,))
        conn.execute("INSERT INTO persona_definitions(id,stable_key) VALUES (%s,%s)",
                     (definition, f"development-{definition}"))
        conn.execute("INSERT INTO persona_instances(id,user_id,persona_id,label) VALUES (%s,%s,%s,%s)",
                     (instance, user, definition, label))
        conn.execute("INSERT INTO persona_selection(user_id,instance_id,generation,mode) VALUES (%s,%s,1,'FOREGROUND')",
                     (user, instance))
        receipt = (user, definition, instance, principal)
        conn.execute("INSERT INTO persona_dev_setup.bootstrap VALUES (true,%s,%s,%s,%s)", receipt)
    return receipt, True


def initial_pools(conn):
    # Existing owner contract; resume an interrupted bootstrap without
    # overwriting any configured or active pool.
    from persona_agent.operation_scheduler import configure_resource_pool
    for key, capacity, reserved in (("tool.readonly", 2, 0), ("cognition.llm", 2, 1)):
        if conn.execute("SELECT 1 FROM execution_resource_pools WHERE resource_key=%s", (key,)).fetchone() is None:
            configure_resource_pool(conn, key, capacity_units=capacity, p0_reserved_units=reserved)


class ManagedDB:
    def __init__(self, root=ROOT):
        self.root = Path(root).resolve()
        self.project = "persona-dev-" + hashlib.sha256(os.fsencode(self.root)).hexdigest()[:16]
        self.container = self.project + "-postgres"
        self.volume = self.project + "_data"
        self.directory = self.root / ".dev-db"
        self.profile = self.root / ".env.development"

    def docker(self, *args):
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(("DOCKER_", "COMPOSE_", "PERSONA_", "PG"))}
        env["PERSONA_DEV_PROJECT"] = self.project
        result = subprocess.run(["docker", "--host", "unix:///var/run/docker.sock", *args],
                                cwd=self.root, env=env, capture_output=True, text=True,
                                timeout=180, check=False)
        if result.returncode:
            raise DevDBError("Local Docker command failed; check daemon, permissions, port and owned resources.")
        return result.stdout

    def compose(self, *args):
        return self.docker("compose", "--env-file", "/dev/null", "-f",
                           str(self.root / "compose.development.yaml"), "-p", self.project, *args)

    def resources(self):
        names = self.docker("container", "ls", "-a", "--format", "{{.Names}}").splitlines()
        volumes = self.docker("volume", "ls", "--format", "{{.Name}}").splitlines()
        volume = self.volume in volumes
        if volume:
            v, = json.loads(self.docker("volume", "inspect", self.volume))
            labels = v.get("Labels") or {}
            if (labels.get("com.docker.compose.project") != self.project
                    or labels.get("com.docker.compose.volume") != "data"
                    or v.get("Driver") != "local" or v.get("Options")):
                raise DevDBError("Refusing to adopt a foreign development volume.")
        container = None
        if self.container in names:
            container, = json.loads(self.docker("container", "inspect", self.container))
            labels = container["Config"].get("Labels") or {}
            mounts = container.get("Mounts", [])
            bindings = container["HostConfig"]["PortBindings"]
            if (labels.get("com.docker.compose.project") != self.project
                    or labels.get("com.docker.compose.service") != "postgres"
                    or not volume or not any(m.get("Type") == "volume" and m.get("Name") == self.volume
                        and m.get("Destination") == "/var/lib/postgresql/data" for m in mounts)
                    or not any(m.get("Type") == "bind" and m.get("Source") == str(self.directory / "password")
                        and m.get("Destination") == "/run/secrets/persona_dev_password" and not m.get("RW")
                        for m in mounts)
                    or bindings != {"5432/tcp": [{"HostIp": cfg.HOST, "HostPort": cfg.PORT}]}):
                raise DevDBError("Refusing to operate on an unexpected development container.")
        return volume, container

    def credentials(self):
        return cfg.passfile(self.root)

    def prepare_credentials(self):
        # Only called for a new project with no local state or owned resources.
        self.directory.mkdir(mode=0o700)
        password = secrets.token_hex(32) + "\n"
        for path, data in ((self.directory / "password", password),
                           (self.directory / "pgpass", f"{cfg.HOST}:{cfg.PORT}:{cfg.NAME}:{cfg.USER}:" + password)):
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
            with os.fdopen(fd, "w", encoding="ascii") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())

    @contextmanager
    def connect(self, *, allow_reset=False):
        if not allow_reset and cfg.reset_pending(self.root):
            raise DevDBError("Reset incomplete; finish just reset-db before normal database actions.")
        import psycopg
        _, container = self.resources()
        if not container or not container["State"]["Running"]:
            raise DevDBError("Managed PostgreSQL is not running; run just setup-db.")
        # Explicit fields + passfile, reject ambient connection redirection.
        if any(k.startswith("PG") and k != "PGPASSFILE" for k in os.environ):
            raise DevDBError("Clear ambient PG* overrides except PGPASSFILE.")
        with psycopg.connect(host=cfg.HOST, port=cfg.PORT, dbname=cfg.NAME, user=cfg.USER,
                             passfile=str(self.credentials()), autocommit=True,
                             connect_timeout=3, options="-c lock_timeout=3000 -c statement_timeout=120000") as conn:
            yield conn

    @contextmanager
    def exclusive(self):
        # Reuse the supervisor/evaluation lock, not a second runtime owner.
        from persona_agent.local_runtime import _lock
        from persona_agent.local_transport import runtime_directory
        from persona_agent.restore_startup import external_startup_blockers
        if external_startup_blockers():
            raise DevDBError("Restore quarantine is active or invalid.")
        profile = tasks.load(self.profile, optional=True)
        if profile and not cfg.matches(profile):
            raise DevDBError("Existing development profile points elsewhere; use its manual DB procedures.")
        # The task profile clears ambient PERSONA_RUNTIME_DIR when blank;
        # use the same default here rather than lock an unrelated override.
        xdg = os.environ.get("XDG_RUNTIME_DIR")
        default = Path(xdg) / "persona-local" if xdg else Path(f"/tmp/persona-local-{os.getuid()}")
        directory = runtime_directory(profile["DEV_RUNTIME_DIR"] if profile and profile["DEV_RUNTIME_DIR"]
                                      else str(default), create=True)
        try:
            fd = _lock(directory)
        except BlockingIOError:
            raise DevDBError("Stop the managed runtime/evaluation before database changes.") from None
        try:
            yield
        finally:
            os.close(fd)

    def setup(self):
        if cfg.reset_pending(self.root):
            raise DevDBError("Reset incomplete; finish just reset-db.")
        volume, container = self.resources()
        if not os.path.lexists(self.directory):
            if volume or container:
                raise DevDBError("Owned Docker resources exist without private credentials; manual recovery required.")
            self.prepare_credentials()
        elif not volume:
            raise DevDBError("Private state exists but the volume is missing; inspect before recovery. No reset performed.")
        self.credentials()
        self.compose("up", "-d", "--no-recreate", "postgres")
        # No model/runtime startup; wait only for authenticated DB readiness.
        import psycopg
        for _ in range(60):
            try:
                with self.connect() as conn:
                    conn.execute("SELECT 1")
                return
            except psycopg.OperationalError:
                time.sleep(1)
        raise DevDBError("Database did not become ready; inspect the owned container.")

    def migrate(self):
        with self.connect() as conn:
            if not conn.execute("SELECT pg_try_advisory_lock(354001)").fetchone()[0]:
                raise DevDBError("Another database initialization or migration is active.")
            return apply_migrations(conn, self.project, migration_plan(self.root))

    def create_persona(self, *, label, model):
        if not 1 <= len(label) <= 80 or any(ord(c) < 32 or ord(c) == 127 for c in label):
            raise DevDBError("Persona label must contain 1–80 printable characters.")
        existing = tasks.load(self.profile, optional=True)
        # Validate all file fields before the first DB write.
        trial = dict(cfg.CONNECTION, DEV_USER_ID=str(uuid4()), DEV_INSTANCE_ID=str(uuid4()),
                     DEV_PRINCIPAL_ID=str(uuid4()), DEV_ROUTING="legacy", DEV_MODEL=model,
                     DEV_DIAGNOSTIC_LEVEL="DEBUG", DEV_RUNTIME_DIR="")
        tasks.validate(trial)
        with self.connect() as conn:
            if not conn.execute("SELECT pg_try_advisory_lock(354001)").fetchone()[0]:
                raise DevDBError("Another database initialization or migration is active.")
            if existing:
                require_journal(conn, self.project)
                prior = conn.execute("""SELECT user_id,instance_id,principal_id
                    FROM persona_dev_setup.bootstrap WHERE singleton""").fetchone()
                if not cfg.matches(existing) or prior is None or tuple(map(str, prior)) != (
                        existing["DEV_USER_ID"], existing["DEV_INSTANCE_ID"], existing["DEV_PRINCIPAL_ID"]):
                    raise DevDBError("Existing profile is not the initial managed persona; no overwrite.")
            receipt, created = bootstrap(conn, self.project, migration_plan(self.root), label)
        user, _, instance, principal = receipt
        if existing is None:
            if tasks.load(self.profile, optional=True) is not None:
                raise DevDBError("Development profile appeared during provisioning; review it before retry.")
            trial.update(DEV_USER_ID=str(user), DEV_INSTANCE_ID=str(instance), DEV_PRINCIPAL_ID=str(principal))
            tasks.save(self.profile, trial)
        return created

    def status(self):
        volume, container = self.resources()
        result = {"project": self.project, "persistent_volume": volume,
                  "running": bool(container and container["State"]["Running"]),
                  "host": cfg.HOST, "port": int(cfg.PORT), "database": cfg.NAME}
        if cfg.reset_pending(self.root):
            result["reset_pending"]=True
            return result
        if result["running"]:
            with self.connect() as conn:
                result["database_reachable"] = True
                journaled = conn.execute("SELECT to_regclass('persona_dev_setup.identity')").fetchone()[0] is not None
                if journaled:
                    require_journal(conn, self.project)
                    recorded = history(conn)
                    result["migrations_applied"] = len(recorded)
                    result["migrations_pending"] = len(pending(migration_plan(self.root), recorded))
                    result["initial_persona"] = conn.execute("SELECT EXISTS(SELECT 1 FROM persona_dev_setup.bootstrap)").fetchone()[0]
                else:
                    result["migrations"] = "NOT_INITIALIZED"
        return result

    def stop(self):
        _, container = self.resources()
        if container and container["State"]["Running"]:
            with self.connect() as conn:
                require_idle_db(conn)
            self.compose("stop", "postgres")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=ACTIONS)
    args = parser.parse_args(argv)
    db = ManagedDB()
    try:
        if args.action == "db-status":
            print(json.dumps(db.status(), indent=2))
            return 0
        with db.exclusive():
            if args.action == "setup-db":
                db.setup()
                print("Managed PostgreSQL ready. Run just migrate-db.")
            elif args.action == "migrate-db":
                print(f"Applied {db.migrate()} pending migrations.")
            elif args.action == "reset-db":
                from scripts.dev_reset import interactive_reset
                interactive_reset(db)
            elif args.action == "create-persona":
                if not sys.stdin.isatty() or not sys.stdout.isatty():
                    raise DevDBError("Persona provisioning requires a trusted interactive terminal.")
                label = input("Initial synthetic persona label [Development persona]: ").strip() or "Development persona"
                existing = tasks.load(db.profile, optional=True) or {}
                default_model = existing.get("DEV_MODEL", "")
                model = input(f"Installed local Ollama model tag [{default_model}]: ").strip() or default_model
                if input("Provision/recover the initial synthetic persona and local profile? [y/N]: ").lower() != "y":
                    print("No changes.")
                    return 0
                created = db.create_persona(label=label, model=model)
                print("Initial persona created." if created else "Existing bootstrap receipt reused.")
                print("Local profile ready. Run just run-all; managed chat and logs obtain their own scoped credentials.")
            else:
                db.stop()
                print("Managed PostgreSQL stopped; volume retained.")
        return 0
    except (DevDBError, tasks.ConfigError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    except (KeyboardInterrupt, EOFError):
        return 130
    except Exception:
        # Database/Docker exceptions can contain secrets or private metadata.
        print("Managed database action failed. Inspect owned resources and migration state; if reset was interrupted, resume just reset-db.",
              file=sys.stderr)
        return 4


if __name__ == "__main__":
    raise SystemExit(main())
