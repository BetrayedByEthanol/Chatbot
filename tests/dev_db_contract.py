"""Driver-free managed database contracts (explicit CI entry point)."""
import hashlib
import json
import os

import pytest

from scripts import dev_db as db
from scripts import dev_db_config as cfg
from scripts import dev_tasks as tasks


def test_migration_plan_and_exact_prefix(tmp_path):
    directory = tmp_path / "migrations"
    directory.mkdir()
    first = directory / "0001_start.sql"
    second = directory / "0002_next.sql"
    second.write_text("SELECT 2;\n")
    first.write_text("SELECT 1;\n")
    plan = db.migration_plan(tmp_path)
    assert [p[0] for p in plan] == [first.name, second.name]
    assert plan[0][1] == hashlib.sha256(first.read_bytes()).hexdigest()
    assert db.pending(plan, []) == plan
    recorded = [(1, *plan[0][:2])]
    assert db.pending(plan, recorded) == plan[1:]
    assert db.pending(plan, recorded + [(2, *plan[1][:2])]) == []
    for bad in ([(1, first.name, "wrong")], [(2, *plan[0][:2])],
                [(1, *plan[1][:2])], recorded + [(2, "unknown.sql", "x")]):
        with pytest.raises(db.DevDBError):
            db.pending(plan, bad)
    (directory / "0002_duplicate.sql").write_text("SELECT 3;")
    with pytest.raises(db.DevDBError):
        db.migration_plan(tmp_path)


def test_managed_credentials_are_private_and_not_regenerated(tmp_path):
    managed = db.ManagedDB(tmp_path)
    managed.prepare_credentials()
    assert managed.directory.stat().st_mode & 0o777 == 0o700
    password = managed.directory / "password"
    pgpass = cfg.passfile(tmp_path)
    assert password.stat().st_mode & 0o777 == pgpass.stat().st_mode & 0o777 == 0o600
    before = password.read_bytes()
    assert pgpass.read_bytes() == b"127.0.0.1:55432:persona_dev_managed:persona_dev:" + before
    with pytest.raises(FileExistsError):
        managed.prepare_credentials()
    assert password.read_bytes() == before
    pgpass.chmod(0o644)
    with pytest.raises(ValueError):
        cfg.passfile(tmp_path)
    pgpass.chmod(0o600)
    pgpass.write_text("invalid\n")
    with pytest.raises(ValueError):
        cfg.passfile(tmp_path)
    pgpass.unlink()
    pgpass.symlink_to(password)
    with pytest.raises(OSError):
        cfg.passfile(tmp_path)


def test_missing_volume_or_credentials_do_not_reset(tmp_path, monkeypatch):
    managed = db.ManagedDB(tmp_path)
    monkeypatch.setattr(managed, "resources", lambda: (True, None))
    with pytest.raises(db.DevDBError, match="without private credentials"):
        managed.setup()
    assert not managed.directory.exists()
    managed.prepare_credentials()
    monkeypatch.setattr(managed, "resources", lambda: (False, None))
    with pytest.raises(db.DevDBError, match="volume is missing"):
        managed.setup()


def test_docker_boundary_uses_explicit_local_project(tmp_path, monkeypatch):
    managed = db.ManagedDB(tmp_path)
    calls = []

    def fake_run(args, **kwargs):
        calls.append((args, kwargs))
        return type("Result", (), {"returncode": 0, "stdout": ""})()

    monkeypatch.setenv("DOCKER_HOST", "tcp://remote:2375")
    monkeypatch.setenv("COMPOSE_FILE", "/foreign/compose.yaml")
    monkeypatch.setenv("PGPASSWORD", "private")
    monkeypatch.setenv("PERSONA_APPLICATION_DSN", "private")
    monkeypatch.setattr(db.subprocess, "run", fake_run)
    managed.compose("stop", "postgres")
    args, kwargs = calls[0]
    assert args == ["docker", "--host", "unix:///var/run/docker.sock",
                    "compose", "--env-file", "/dev/null", "-f",
                    str(tmp_path / "compose.development.yaml"), "-p",
                    managed.project, "stop", "postgres"]
    assert kwargs["env"]["PERSONA_DEV_PROJECT"] == managed.project
    for key in ("DOCKER_HOST", "COMPOSE_FILE", "PGPASSWORD", "PERSONA_APPLICATION_DSN"):
        assert key not in kwargs["env"]
    assert kwargs["capture_output"] and kwargs["cwd"] == tmp_path


def test_refuse_foreign_volume_and_container(tmp_path, monkeypatch):
    managed = db.ManagedDB(tmp_path)
    volume = {"Labels": {"com.docker.compose.project": managed.project,
                         "com.docker.compose.volume": "data"}, "Driver": "local"}
    container = {
        "Config": {"Labels": {"com.docker.compose.project": managed.project,
                             "com.docker.compose.service": "postgres"}},
        "Mounts": [
            {"Type": "volume", "Name": managed.volume, "Destination": "/var/lib/postgresql/data"},
            {"Type": "bind", "Source": str(managed.directory / "password"),
             "Destination": "/run/secrets/persona_dev_password", "RW": False},
        ],
        "HostConfig": {"PortBindings": {"5432/tcp": [{"HostIp": cfg.HOST, "HostPort": cfg.PORT}]}},
        "State": {"Running": True},
    }

    def fake(*args):
        if args[:2] == ("container", "ls"):
            return managed.container + "\n"
        if args[:2] == ("volume", "ls"):
            return managed.volume + "\n"
        if args[:2] == ("volume", "inspect"):
            return json.dumps([volume])
        if args[:2] == ("container", "inspect"):
            return json.dumps([container])
        raise AssertionError(args)

    monkeypatch.setattr(managed, "docker", fake)
    assert managed.resources() == (True, container)
    container["HostConfig"]["PortBindings"]["5432/tcp"][0]["HostIp"] = "0.0.0.0"
    with pytest.raises(db.DevDBError, match="unexpected"):
        managed.resources()
    volume["Labels"]["com.docker.compose.project"] = "foreign"
    with pytest.raises(db.DevDBError, match="foreign"):
        managed.resources()


def test_managed_profile_launch_supplies_private_passfile(tmp_path, monkeypatch):
    managed = db.ManagedDB(tmp_path)
    managed.prepare_credentials()
    profile = dict(cfg.CONNECTION, DEV_USER_ID="00000000-0000-4000-8000-000000000001",
                   DEV_INSTANCE_ID="00000000-0000-4000-8000-000000000002",
                   DEV_PRINCIPAL_ID="00000000-0000-4000-8000-000000000003",
                   DEV_ROUTING="legacy", DEV_MODEL="qwen2.5:0.5b",
                   DEV_DIAGNOSTIC_LEVEL="DEBUG", DEV_RUNTIME_DIR="")
    tasks.save(managed.profile, profile)
    executable = tmp_path / ".venv/bin/persona-local"
    executable.parent.mkdir(parents=True)
    executable.touch()
    calls = []
    monkeypatch.setattr(os, "execve", lambda program, argv, env: calls.append((program, argv, env)))
    monkeypatch.setattr(os, "chdir", lambda path: None)
    for key in tuple(os.environ):
        if key.startswith("PG"):
            monkeypatch.delenv(key)
    monkeypatch.setenv("PGPASSFILE", "/foreign/passfile")
    tasks.run("run-app", path=managed.profile, root=tmp_path)
    _, argv, env = calls[0]
    assert argv == [str(executable), "start"]
    assert env["PGPASSFILE"] == str(managed.directory / "pgpass")
    assert env["PERSONA_APPLICATION_DSN"] == (
        "host=127.0.0.1 port=55432 dbname=persona_dev_managed user=persona_dev")
    assert (managed.directory / "password").read_text().strip() not in str(env)
    (managed.directory / "pgpass").unlink()
    with pytest.raises(tasks.ConfigError, match="credentials unavailable"):
        tasks.run("run-app", path=managed.profile, root=tmp_path)


def test_recipes_and_compose_boundary():
    justfile = (db.ROOT / "justfile").read_text()
    for action in db.ACTIONS:
        assert f"\n{action}:\n    .venv/bin/python -m scripts.dev_db {action}\n" in justfile
    assert "\n.dev-db/\n" in (db.ROOT / ".gitignore").read_text()
    compose = (db.ROOT / "compose.development.yaml").read_text()
    assert '127.0.0.1:55432:5432' in compose
    assert "POSTGRES_PASSWORD_FILE:" in compose
    assert "POSTGRES_PASSWORD:" not in compose
    assert "create_host_path: false" in compose

def test_local_session_cache_is_private_and_rejects_bad_files(tmp_path):
    from types import SimpleNamespace
    from scripts import dev_sessions as sessions
    managed = db.ManagedDB(tmp_path)
    managed.prepare_credentials()
    credential = SimpleNamespace(session_id="00000000-0000-4000-8000-000000000001",
                                 token="a" * 43)
    assert sessions.read_cache(managed, "application") is None
    sessions.write_cache(managed, "application", credential)
    path = managed.directory / "local-application.json"
    assert path.stat().st_mode & 0o777 == 0o600
    assert sessions.read_cache(managed, "application") == {
        "session_id": credential.session_id, "token": credential.token}
    path.chmod(0o644)
    with pytest.raises(sessions.SessionError, match="unsafe"):
        sessions.read_cache(managed, "application")
    path.chmod(0o600)
    path.write_text('{"session_id":"bad","token":"bad"}')
    with pytest.raises(sessions.SessionError, match="invalid"):
        sessions.read_cache(managed, "application")


def test_automatic_client_dispatch_only_when_no_explicit_token(monkeypatch, tmp_path):
    from types import SimpleNamespace
    calls = []
    def acquire(root, profile, env, kind):
        calls.append((root, kind))
        return "new-secret"
    monkeypatch.setattr(tasks, "_session_manager", lambda: SimpleNamespace(
        acquire=acquire, SessionError=ValueError))
    monkeypatch.setattr(tasks.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(tasks.sys.stdout, "isatty", lambda: True)
    env = {"PERSONA_APPLICATION_TOKEN": "explicit"}
    tasks._automatic_session({}, env, "chat", tmp_path)
    tasks._automatic_session({}, env, "run-app", tmp_path)
    assert calls == [] and env["PERSONA_APPLICATION_TOKEN"] == "explicit"
    tasks._automatic_session({}, env, "logs", tmp_path)
    assert calls == [(tmp_path, "inspection")]
    assert env["PERSONA_INSPECTION_TOKEN"] == "new-secret"
    del env["PERSONA_APPLICATION_TOKEN"]
    tasks._automatic_session({}, env, "chat", tmp_path)
    assert calls[-1] == (tmp_path, "application")
    assert env["PERSONA_APPLICATION_TOKEN"] == "new-secret"
    monkeypatch.setattr(tasks.sys.stdin, "isatty", lambda: False)
    with pytest.raises(tasks.ConfigError, match="interactive"):
        tasks._automatic_session({}, {}, "chat", tmp_path)


def test_reset_guard_and_managed_admin_lifetime(tmp_path,monkeypatch):
    from scripts import dev_reset
    managed=db.ManagedDB(tmp_path)
    managed.prepare_credentials()
    with cfg.dashboard_lock(tmp_path):
        with pytest.raises(BlockingIOError):
            with cfg.dashboard_lock(tmp_path):
                pytest.fail("unexpected second dashboard lock")
        with pytest.raises(db.DevDBError,match="Close the managed dashboard"):
            dev_reset.reset(managed)
    with cfg.dashboard_lock(tmp_path):
        assert (managed.directory/"admin.lock").stat().st_mode&0o777==0o600
    marker=managed.directory/"reset.json"
    marker.write_text("{}")
    marker.chmod(0o600)
    assert cfg.reset_pending(tmp_path)
    with pytest.raises(db.DevDBError,match="Unsafe or invalid reset intent"):
        dev_reset.read_intent(managed)
    with pytest.raises(db.DevDBError,match="Reset incomplete"):
        managed.setup()


@pytest.mark.parametrize("action", ["run-all", "start-admin-ui", "start-model-admin", "start-admin-ui-config"])
@pytest.mark.parametrize("thinking,timeout", [(None,None),("off",None),("on","120"),("default","90")])
def test_managed_dashboard_recomputes_defaults_across_profile_changes(tmp_path, monkeypatch, action, thinking, timeout):
    from scripts.dev_admin import Deployment
    managed = db.ManagedDB(tmp_path)
    managed.prepare_credentials()
    profile = dict(cfg.CONNECTION, DEV_USER_ID="00000000-0000-4000-8000-000000000001",
                   DEV_INSTANCE_ID="00000000-0000-4000-8000-000000000002",
                   DEV_PRINCIPAL_ID="00000000-0000-4000-8000-000000000003",
                   DEV_ROUTING="legacy", DEV_MODEL="qwen3.5:9b",
                   DEV_DIAGNOSTIC_LEVEL="DEBUG", DEV_RUNTIME_DIR="")
    tasks.save(managed.profile, profile)
    executable = tmp_path / ".venv/bin/python"
    executable.parent.mkdir(parents=True)
    executable.touch()
    thinking_key="PERSONA_CONVERSATION_THINKING"
    timeout_key="PERSONA_CONVERSATION_TIMEOUT_SECONDS"
    for key in tuple(os.environ):
        if key.startswith("PG") or key in (thinking_key, timeout_key):
            monkeypatch.delenv(key)
    if thinking is not None:
        monkeypatch.setenv(thinking_key, thinking)
    if timeout is not None:
        monkeypatch.setenv(timeout_key, timeout)
    monkeypatch.setenv("PERSONA_ADMIN_DSN","foreign")
    monkeypatch.setenv("PERSONA_SESSION_ISSUER_DSN","foreign")
    ambient=dict(os.environ)
    calls=[]
    monkeypatch.setattr(os,"chdir",lambda path:None)
    monkeypatch.setattr(os,"execve",lambda program,argv,env:calls.append((program,argv,env)))
    tasks.run(action,path=managed.profile,root=tmp_path)
    assert len(calls)==1
    program,argv,handoff=calls[0]
    assert program==str(executable) and argv==[program,"-m","scripts.dev_admin",action]
    assert handoff.get(thinking_key)==thinking and handoff.get(timeout_key)==timeout
    assert handoff["PGPASSFILE"]==str(managed.directory/"pgpass")
    assert handoff["PERSONA_ADMIN_DSN"]!="foreign"
    assert "PERSONA_SESSION_ISSUER_DSN" not in handoff
    # Exercise the actual launcher handoff and dashboard reload path,
    # including explicit overrides identical to the derived defaults.
    deployment=Deployment(managed,profile,handoff,action)
    for routing,model in (("legacy","qwen3.5:9b"),("legacy","qwen2.5:7b"),
                          ("registry",""),("legacy","qwen3.5:9b")):
        current=dict(profile,DEV_ROUTING=routing,DEV_MODEL=model)
        tasks.save(managed.profile,current)
        actual=deployment.env()
        fresh=tasks.environment(current,ambient,action)
        fresh["PGPASSFILE"]=str(managed.directory/"pgpass")
        assert actual==fresh
        expected_thinking=thinking if thinking is not None else (
            "off" if routing=="legacy" and model.startswith("qwen3.5:") else None)
        assert actual.get(thinking_key)==expected_thinking
        assert actual.get(timeout_key)==(timeout if timeout is not None else ("90" if routing=="legacy" else None))
    assert deployment.ambient==handoff
