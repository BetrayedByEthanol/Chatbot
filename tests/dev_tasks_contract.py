"""Driver-free tests for the development shortcuts; explicitly run by CI."""
import os
from pathlib import Path

import pytest

from scripts import dev_tasks as tasks


@pytest.fixture
def profile():
    return dict(zip(tasks.FIELDS, (
        "127.0.0.1", "5432", "persona_dev_quickstart", "local_dev",
        "00000000-0000-4000-8000-000000000001",
        "00000000-0000-4000-8000-000000000002",
        "00000000-0000-4000-8000-000000000003",
        "legacy", "qwen2.5:0.5b", "DEBUG", "/tmp/persona-local-dev",
    ), strict=True))


def test_private_profile_roundtrip_and_replacement(tmp_path, profile):
    path = tmp_path / ".env.development"
    assert tasks.load(path, optional=True) is None
    tasks.save(path, profile)
    assert path.stat().st_mode & 0o777 == 0o600
    assert tasks.load(path) == profile
    assert "PASSWORD=" not in path.read_text()
    profile["DEV_DIAGNOSTIC_LEVEL"] = "OFF"
    tasks.save(path, profile)
    assert tasks.load(path) == profile
    assert list(tmp_path.iterdir()) == [path]


@pytest.mark.parametrize("kind", ["symlink", "public", "fifo", "duplicate", "unknown", "large"])
def test_profile_rejects_unsafe_file(tmp_path, profile, kind):
    path = tmp_path / ".env.development"
    if kind == "symlink":
        target = tmp_path / "target"
        tasks.save(target, profile)
        path.symlink_to(target)
    elif kind == "fifo":
        os.mkfifo(path, 0o600)
    else:
        tasks.save(path, profile)
        if kind == "public":
            path.chmod(0o644)
        else:
            with path.open("a") as stream:
                stream.write({"duplicate": "DEV_DB_PORT=9999\n",
                              "unknown": "PERSONA_APPLICATION_TOKEN=secret\n",
                              "large": "#" * (tasks.MAX_CONFIG + 1)}[kind])
    with pytest.raises(tasks.ConfigError):
        tasks.load(path)
    with pytest.raises(tasks.ConfigError):
        tasks.save(path, profile)


@pytest.mark.parametrize(("key", "value"), [
    ("DEV_DB_HOST", "remote.example.com"),
    ("DEV_DB_HOST", "127.0.0.1 password=secret"),
    ("DEV_DB_NAME", "postgres dbname=other"),
    ("DEV_DB_PORT", "65536"),
    ("DEV_DB_USER", "$(touch /tmp/unsafe)"),
    ("DEV_USER_ID", "not-a-uuid"),
    ("DEV_MODEL", "qwen\nPERSONA_APPLICATION_TOKEN=secret"),
    ("DEV_MODEL", ""),
    ("DEV_ROUTING", "cloud"),
    ("DEV_RUNTIME_DIR", "/tmp/../other"),
    ("DEV_DIAGNOSTIC_LEVEL", "VERBOSE"),
])
def test_config_validation(profile, key, value):
    profile[key] = value
    with pytest.raises(tasks.ConfigError):
        tasks.validate(profile)


def test_scoped_environment_and_safety_flags(profile):
    old = {
        "PERSONA_APPLICATION_DSN": "old-password",
        "PERSONA_INSPECTION_DSN": "foreign",
        "PERSONA_ADMIN_DSN": "foreign-admin",
        "PERSONA_SESSION_ISSUER_DSN": "foreign-issuer",
        "PERSONA_ROLE_DSN": "foreign-role",
        "PERSONA_MODEL_ADMIN_DSN": "foreign-model-admin",
        "PERSONA_GLOBAL_HEALTH_DSN": "foreign-global-health",
        "PERSONA_RESTORE_QUARANTINE": "1",
        "PERSONA_LOCAL_WORKERS": "text",
        "PGPASSFILE": "/private/pgpass",
        "DBUS_SESSION_BUS_ADDRESS": "test-session",
    }
    env = tasks.environment(profile, old, "run-app")
    assert env["PERSONA_APPLICATION_DSN"] == env["PERSONA_INSPECTION_DSN"]
    assert env["PERSONA_APPLICATION_DSN"] == (
        "host=127.0.0.1 port=5432 dbname=persona_dev_quickstart user=local_dev")
    assert "old-password" not in env.values()
    assert "PERSONA_ADMIN_DSN" not in env and "PERSONA_SESSION_ISSUER_DSN" not in env
    assert env["PERSONA_RESTORE_QUARANTINE"] == "1"
    assert env["PERSONA_LOCAL_WORKERS"] == "text"
    assert env["PGPASSFILE"] == "/private/pgpass"
    assert env["PERSONA_DIAGNOSTIC_COLLECTION_INSTANCE_ID"] == profile["DEV_INSTANCE_ID"]
    assert old["PERSONA_APPLICATION_DSN"] == "old-password"
    native = tasks.environment(profile, old, "start-native-admin")
    assert native["PERSONA_SESSION_ISSUER_DSN"] == native["PERSONA_ADMIN_DSN"] == env["PERSONA_APPLICATION_DSN"]
    assert native["PERSONA_SESSION_ISSUER_USER_ID"] == profile["DEV_USER_ID"]
    assert not any(key in native for key in ("PERSONA_ROLE_DSN", "PERSONA_MODEL_ADMIN_DSN",
                                            "PERSONA_GLOBAL_HEALTH_DSN"))
    web = tasks.environment(profile, old, "start-admin-ui-config")
    assert web["PERSONA_CREDENTIAL_BACKEND"] == "secret-service"
    assert web["DBUS_SESSION_BUS_ADDRESS"] == "test-session"
    assert "PERSONA_SESSION_ISSUER_DSN" not in web


def test_disable_collection_registry_optional_model_and_default_directory(profile):
    profile.update(DEV_ROUTING="registry", DEV_MODEL="", DEV_RUNTIME_DIR="", DEV_DIAGNOSTIC_LEVEL="OFF")
    env = tasks.environment(profile, {
        "PERSONA_APPLICATION_MODEL": "old", "PERSONA_RUNTIME_DIR": "/old",
        "PERSONA_DIAGNOSTIC_COLLECTION_USER_ID": "old",
        "PERSONA_DIAGNOSTIC_COLLECTION_INSTANCE_ID": "old",
    }, "run-app")
    assert env["PERSONA_MODEL_ROUTING"] == "registry"
    assert env["PERSONA_DIAGNOSTIC_LEVEL"] == "INFO"
    for key in ("PERSONA_APPLICATION_MODEL", "PERSONA_RUNTIME_DIR",
                "PERSONA_DIAGNOSTIC_COLLECTION_USER_ID", "PERSONA_DIAGNOSTIC_COLLECTION_INSTANCE_ID"):
        assert key not in env


@pytest.mark.parametrize("key", ["PGSERVICE", "PGHOSTADDR", "PGOPTIONS", "PGPASSWORD"])
def test_ambient_libpq_override_denied(profile, key):
    with pytest.raises(tasks.ConfigError):
        tasks.environment(profile, {key: "unsafe"}, "doctor")


def test_fixed_commands_and_recipe_mapping():
    assert tasks.COMMANDS["run-app"] == ("persona-local", "start")
    assert tasks.COMMANDS["start-admin-ui"] == ("persona-admin-web", "--enable-evaluation")
    assert tasks.COMMANDS["run-all"] == ("persona-admin-web", "--start-runtime", "--enable-evaluation")
    assert "--start-runtime" not in tasks.COMMANDS["start-admin-ui-config"]
    assert tasks.COMMANDS["stop-app"] == ("persona-local", "stop")
    assert "--force" not in tasks.COMMANDS["restart-app"]
    assert tasks.COMMANDS["logs"] == ("persona", "debug", "--follow", "--level", "debug")
    justfile = (tasks.ROOT / "justfile").read_text()
    for name in tasks.COMMANDS:
        assert f"\n{name}:\n    .venv/bin/python scripts/dev_tasks.py {name}\n" in justfile
    assert "set dotenv-load := false" in justfile
    assert "\n.env.development\n" in (tasks.ROOT / ".gitignore").read_text()


def test_exec_uses_fixed_program_no_shell_or_secret_arguments(tmp_path, monkeypatch, profile):
    path = tmp_path / ".env.development"
    tasks.save(path, profile)
    executable = tmp_path / ".venv/bin/persona-local"
    executable.parent.mkdir(parents=True)
    executable.touch()
    calls = []
    monkeypatch.setattr(os, "execve", lambda program, argv, env: calls.append((program, argv, env)))
    monkeypatch.setattr(os, "chdir", lambda path: None)
    for key in tuple(os.environ):
        if key.startswith("PG"):
            monkeypatch.delenv(key)
    tasks.run("run-app", path=path, root=tmp_path)
    assert len(calls) == 1
    program, argv, env = calls[0]
    assert program == str(executable)
    assert argv == [program, "start"]
    assert "dbname=persona_dev_quickstart" in env["PERSONA_APPLICATION_DSN"]

def test_guided_configuration_confirmation(tmp_path, monkeypatch, profile):
    path = tmp_path / ".env.development"
    monkeypatch.setattr(tasks.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(tasks.sys.stdout, "isatty", lambda: True)
    answers = iter([profile[key] for key in tasks.FIELDS] + ["n"])
    monkeypatch.setattr("builtins.input", lambda prompt: next(answers))
    tasks.configure(path)
    assert not path.exists()
    answers = iter([profile[key] for key in tasks.FIELDS] + ["y"])
    monkeypatch.setattr("builtins.input", lambda prompt: next(answers))
    tasks.configure(path)
    assert tasks.load(path) == profile
    answers = iter([""] * (len(tasks.FIELDS) - 1) + ["-", "y"])
    monkeypatch.setattr("builtins.input", lambda prompt: next(answers))
    tasks.configure(path)
    assert tasks.load(path) == dict(profile, DEV_RUNTIME_DIR="")

def test_development_inference_defaults_and_keyring_independent_model_admin(profile):
    profile["DEV_MODEL"]="qwen3.5:9b"
    env=tasks.environment(profile,{},"run-app")
    assert env["PERSONA_CONVERSATION_TIMEOUT_SECONDS"]=="90"
    assert env["PERSONA_SUMMARY_TIMEOUT_SECONDS"]=="120"
    assert env["PERSONA_COGNITION_TIMEOUT_SECONDS"]=="120"
    assert "PERSONA_SUMMARY_THINKING" not in env and "PERSONA_COGNITION_THINKING" not in env
    assert env["PERSONA_CONVERSATION_THINKING"]=="off"
    override=tasks.environment(profile,{"PERSONA_CONVERSATION_TIMEOUT_SECONDS":"120",
        "PERSONA_CONVERSATION_THINKING":"on","PERSONA_SUMMARY_TIMEOUT_SECONDS":"45",
        "PERSONA_COGNITION_TIMEOUT_SECONDS":"60"},"restart-app")
    assert override["PERSONA_CONVERSATION_TIMEOUT_SECONDS"]=="120"
    assert override["PERSONA_CONVERSATION_THINKING"]=="on"
    assert override["PERSONA_SUMMARY_TIMEOUT_SECONDS"]=="45"
    assert override["PERSONA_COGNITION_TIMEOUT_SECONDS"]=="60"
    profile["DEV_MODEL"]="qwen2.5:7b"
    assert "PERSONA_CONVERSATION_THINKING" not in tasks.environment(profile,{},"run-app")
    config=tasks.environment(profile,{},"start-model-admin")
    assert config["PERSONA_ADMIN_DSN"]==config["PERSONA_APPLICATION_DSN"]
    assert config["PERSONA_ADMIN_USER_ID"]==profile["DEV_USER_ID"]
    assert "PERSONA_CREDENTIAL_BACKEND" not in config
    assert "PERSONA_SESSION_ISSUER_DSN" not in config
    assert tasks.COMMANDS["start-model-admin"]==("persona-admin-web","--enable-local-models","--enable-evaluation")
    profile["DEV_ROUTING"]="registry"
    registry=tasks.environment(profile,{},"run-app")
    assert all(f"PERSONA_{workload}_TIMEOUT_SECONDS" not in registry for workload in ("CONVERSATION","SUMMARY","COGNITION"))
