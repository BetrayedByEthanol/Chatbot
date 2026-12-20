"""Small local development launcher; never sources shell config or creates state.

The generated .env.development is a strict, private, non-secret profile.
Existing owner entry points remain responsible for authority and lifecycle.
"""
from __future__ import annotations

import argparse
import getpass
import os
from pathlib import Path
import re
import stat
import sys
import tempfile
from uuid import UUID


ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / ".env.development"
MAX_CONFIG = 16 * 1024
FIELDS = (
    "DEV_DB_HOST", "DEV_DB_PORT", "DEV_DB_NAME", "DEV_DB_USER",
    "DEV_USER_ID", "DEV_INSTANCE_ID", "DEV_PRINCIPAL_ID",
    "DEV_ROUTING", "DEV_MODEL", "DEV_DIAGNOSTIC_LEVEL", "DEV_RUNTIME_DIR",
)
COMMANDS = {
    "run-app": ("persona-local", "start"),
    "start-admin-ui": ("persona-admin-web", "--enable-evaluation"),
    "run-all": ("persona-admin-web", "--start-runtime", "--enable-evaluation"),
    "start-admin-ui-config": (
        "persona-admin-web", "--enable-credentials", "--enable-evaluation"),
    "start-model-admin": ("persona-admin-web", "--enable-local-models", "--enable-evaluation"),
    "start-native-admin": ("persona-admin-ui",),
    "chat": ("persona-local", "open", "chat"),
    "logs": ("persona", "debug", "--follow", "--level", "debug"),
    "status": ("persona-local", "status"),
    "doctor": ("persona-local", "doctor"),
    "stop-app": ("persona-local", "stop"),
    "restart-app": ("persona-local", "restart"),
}


class ConfigError(ValueError):
    """Fixed messages only; never echo configuration values."""


def _path(value: str) -> bool:
    # No spaces, shell metacharacters, libpq separators or relative traversal.
    return (len(value) <= 256 and re.fullmatch(r"/[A-Za-z0-9_./-]+", value) is not None
            and ".." not in Path(value).parts)


def validate(profile: dict[str, str]) -> dict[str, str]:
    if set(profile) != set(FIELDS) or any(type(v) is not str for v in profile.values()):
        raise ConfigError("Missing or unknown development configuration fields.")
    p = profile
    if p["DEV_DB_HOST"] not in ("127.0.0.1", "::1") and not _path(p["DEV_DB_HOST"]):
        raise ConfigError("Use a loopback IP or an absolute local PostgreSQL socket directory.")
    if not re.fullmatch(r"[0-9]{1,5}", p["DEV_DB_PORT"]) or not (
            1 <= int(p["DEV_DB_PORT"]) <= 65535):
        raise ConfigError("Invalid PostgreSQL port.")
    for key in ("DEV_DB_NAME", "DEV_DB_USER"):
        if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,62}", p[key]):
            raise ConfigError("Use a simple PostgreSQL database and role name.")
    for key in ("DEV_USER_ID", "DEV_INSTANCE_ID", "DEV_PRINCIPAL_ID"):
        try:
            if str(UUID(p[key])) != p[key]:
                raise ValueError
        except ValueError:
            raise ConfigError("Use canonical provisioned user, instance and principal UUIDs.") from None
    if p["DEV_ROUTING"] not in ("legacy", "registry"):
        raise ConfigError("Routing must be legacy or registry.")
    if ((p["DEV_ROUTING"] == "legacy" or p["DEV_MODEL"])
            and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,159}", p["DEV_MODEL"])):
        raise ConfigError("Use an installed Ollama model tag (required for legacy routing).")
    if p["DEV_DIAGNOSTIC_LEVEL"] not in ("OFF", "ERROR", "WARNING", "INFO", "DEBUG", "TRACE"):
        raise ConfigError("Diagnostic level must be OFF, ERROR, WARNING, INFO, DEBUG or TRACE.")
    if p["DEV_RUNTIME_DIR"] and not _path(p["DEV_RUNTIME_DIR"]):
        raise ConfigError("Use a short absolute private runtime directory or leave blank.")
    return dict(p)


def load(path: Path = CONFIG, *, optional: bool = False) -> dict[str, str] | None:
    try:
        # O_NONBLOCK prevents a hostile FIFO from hanging startup.
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        if optional:
            return None
        raise ConfigError("Run just guided-env-file-configure first.") from None
    except OSError:
        raise ConfigError("Development configuration is unavailable or unsafe.") from None
    try:
        with os.fdopen(fd, "rb") as stream:
            st = os.fstat(stream.fileno())
            if (not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid()
                    or st.st_mode & 0o077 or st.st_nlink != 1):
                raise ConfigError("Configuration must be a private owned regular file (0600).")
            raw = stream.read(MAX_CONFIG + 1)
        if len(raw) > MAX_CONFIG:
            raise ConfigError("Development configuration is too large.")
        result = {}
        for line in raw.decode("utf-8").splitlines():
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            key, sep, value = line.partition("=")
            if not sep or key not in FIELDS or key in result:
                raise ConfigError("Unknown, malformed or duplicate development field.")
            result[key] = value
        return validate(result)
    except (OSError, UnicodeError):
        raise ConfigError("Development configuration cannot be read.") from None


def save(path: Path, profile: dict[str, str]) -> None:
    profile = validate(profile)
    # Reject unsafe existing targets rather than overwrite or follow them.
    load(path, optional=True)
    fd, temporary = tempfile.mkstemp(prefix=path.name + ".", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write("# Local development settings; parsed, not sourced.\n")
            stream.write("# No passwords, API keys, DSNs or bearer tokens.\n")
            for key in FIELDS:
                stream.write(f"{key}={profile[key]}\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def configure(path: Path = CONFIG) -> None:
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        raise ConfigError("Guided setup requires a private interactive terminal.")
    existing = load(path, optional=True) or {}
    if __package__:
        from . import dev_db_config as managed
    else:
        import dev_db_config as managed
    if managed.matches(existing) and managed.reset_pending(path.parent):
        raise ConfigError("Database reset incomplete; finish just reset-db before editing the profile.")
    print("Use an already provisioned local development database and authorized IDs.")
    print("Stop the existing runtime before changing its deployment or scope.")
    print("Database authentication uses local peer authentication or a private pgpass file.")
    print("No secrets are requested or saved; this does not provision a database or user.")
    questions = (
        ("DEV_DB_HOST", "PostgreSQL loopback IP or socket directory", "127.0.0.1"),
        ("DEV_DB_PORT", "PostgreSQL port", "5432"),
        ("DEV_DB_NAME", "Existing development database", "persona_dev_quickstart"),
        ("DEV_DB_USER", "PostgreSQL role", getpass.getuser()),
        ("DEV_USER_ID", "Provisioned user UUID", ""),
        ("DEV_INSTANCE_ID", "Provisioned instance UUID", ""),
        ("DEV_PRINCIPAL_ID", "Authorized local operator principal UUID", ""),
        ("DEV_ROUTING", "Routing (legacy/registry)", "legacy"),
        ("DEV_MODEL", "Installed Ollama model tag (legacy required)", ""),
        ("DEV_DIAGNOSTIC_LEVEL", "Diagnostics (OFF/ERROR/WARNING/INFO/DEBUG/TRACE)", "DEBUG"),
        ("DEV_RUNTIME_DIR", "Private runtime directory (blank = owner default)", ""),
    )
    profile = {}
    for key, label, default in questions:
        default = existing.get(key, default)
        # '-' allows clearing an existing optional value.
        answer = input(f"{label} [{default}]: ").strip()
        profile[key] = ("" if answer == "-" and key in ("DEV_MODEL", "DEV_RUNTIME_DIR")
                        else answer or default)
    profile = validate(profile)
    if input("Save these local settings to .env.development (0600)? [y/N]: ").lower() != "y":
        print("Configuration unchanged.")
        return
    save(path, profile)
    print("Saved .env.development. Run just doctor, then just run-all.")


def environment(profile: dict[str, str], ambient: dict[str, str], action: str, *,
                derive_model_defaults: bool = True) -> dict[str, str]:
    p = validate(profile)
    if action not in COMMANDS:
        raise ConfigError("Unknown development action.")
    # Explicit connection fields defeat accidental ambient libpq redirection.
    # A private PGPASSFILE is an optional path, not a stored database password.
    if any(key.startswith("PG") and key != "PGPASSFILE" for key in ambient):
        raise ConfigError("Clear ambient PG* overrides except PGPASSFILE before running.")
    env = dict(ambient)
    dsn = (f'host={p["DEV_DB_HOST"]} port={p["DEV_DB_PORT"]} '
           f'dbname={p["DEV_DB_NAME"]} user={p["DEV_DB_USER"]}')
    env.update(
        PERSONA_APPLICATION_DSN=dsn,
        PERSONA_INSPECTION_DSN=dsn,
        PERSONA_INSPECTION_INSTANCE_ID=p["DEV_INSTANCE_ID"],
        PERSONA_MODEL_ROUTING=p["DEV_ROUTING"],
        PERSONA_APPLICATION_MODEL_URL="http://127.0.0.1:11434",
    )
    for key, value in (("PERSONA_APPLICATION_MODEL", p["DEV_MODEL"]),
                       ("PERSONA_RUNTIME_DIR", p["DEV_RUNTIME_DIR"])):
        if value:
            env[key] = value
        else:
            env.pop(key, None)
    level = p["DEV_DIAGNOSTIC_LEVEL"]
    env["PERSONA_DIAGNOSTIC_LEVEL"] = "INFO" if level == "OFF" else level
    for key, value in (
        ("PERSONA_DIAGNOSTIC_COLLECTION_USER_ID", p["DEV_USER_ID"]),
        ("PERSONA_DIAGNOSTIC_COLLECTION_INSTANCE_ID", p["DEV_INSTANCE_ID"]),
    ):
        if level == "OFF":
            env.pop(key, None)
        else:
            env[key] = value
    # Scope is taken from the one profile, never mixed with old issuer/admin
    # settings. Only the explicit admin tasks receive their trusted scopes.
    for key in tuple(env):
        if key.startswith(("PERSONA_ADMIN_", "PERSONA_SESSION_ISSUER_",
                           "PERSONA_ROLE_", "PERSONA_MODEL_ADMIN_", "PERSONA_GLOBAL_HEALTH_")):
            del env[key]
    # Managed profiles use unified local administration; external database
    # profiles keep the explicit legacy dashboard authorization modes.
    if __package__:
        from . import dev_db_config as managed
    else:
        import dev_db_config as managed
    managed_dashboard = managed.matches(p) and action in ("run-all","start-admin-ui")
    if managed_dashboard or action in ("start-native-admin", "start-admin-ui-config", "start-model-admin"):
        env.update(
            PERSONA_ADMIN_DSN=dsn, PERSONA_ADMIN_USER_ID=p["DEV_USER_ID"],
            PERSONA_ADMIN_INSTANCE_ID=p["DEV_INSTANCE_ID"],
            PERSONA_ADMIN_PRINCIPAL_ID=p["DEV_PRINCIPAL_ID"],
        )
    if action == "start-native-admin":
        env.update(
            PERSONA_SESSION_ISSUER_DSN=dsn, PERSONA_SESSION_ISSUER_USER_ID=p["DEV_USER_ID"],
            PERSONA_SESSION_ISSUER_INSTANCE_ID=p["DEV_INSTANCE_ID"],
            PERSONA_SESSION_ISSUER_PRINCIPAL_ID=p["DEV_PRINCIPAL_ID"],
        )
    if action == "start-admin-ui-config":
        env["PERSONA_CREDENTIAL_BACKEND"] = "secret-service"
    # Provisional local development defaults; direct clients and registry
    # routing retain their original semantics. Explicit environment wins.
    # The managed dashboard reloads its profile on every runtime launch.
    # Defer these defaults at its exec boundary so they cannot become
    # indistinguishable from explicit operator-supplied ambient overrides.
    if derive_model_defaults and p["DEV_ROUTING"] == "legacy":
        env.setdefault("PERSONA_CONVERSATION_TIMEOUT_SECONDS", "90")
        env.setdefault("PERSONA_SUMMARY_TIMEOUT_SECONDS", "120")
        env.setdefault("PERSONA_COGNITION_TIMEOUT_SECONDS", "120")
        if p["DEV_MODEL"].startswith("qwen3.5:"):
            env.setdefault("PERSONA_CONVERSATION_THINKING", "off")
    # Preserve OS/session, existing bearer prompts/explicit client secrets,
    # worker overrides and restore quarantine; do not make cloud calls here.
    return env


def _session_manager():
    if __package__:
        from . import dev_sessions
    else:
        # Direct script entry points have scripts/ on sys.path, not
        # necessarily the checkout root used by the dev_db namespace.
        sys.path.insert(0, str(ROOT))
        from scripts import dev_sessions
    return dev_sessions


def _automatic_session(profile, env, action, root):
    key = {"chat": "PERSONA_APPLICATION_TOKEN", "logs": "PERSONA_INSPECTION_TOKEN"}.get(action)
    if key is None or env.get(key):
        return
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        raise ConfigError("Automatic local sessions require a trusted interactive terminal.")
    manager = _session_manager()
    try:
        env[key] = manager.acquire(root, profile, env,
                                   "application" if action == "chat" else "inspection")
    except manager.SessionError as exc:
        raise ConfigError(str(exc)) from None


def recover_local_session(path: Path = CONFIG, root: Path = ROOT):
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        raise ConfigError("Session recovery requires a trusted interactive terminal.")
    profile = load(path)
    env = environment(profile, dict(os.environ), "chat")
    kind = input("Recover managed application or inspection session [application]: ").strip() or "application"
    if kind not in ("application", "inspection"):
        raise ConfigError("Choose application or inspection.")
    if input("Revoke the previous managed session if present and issue a replacement? [y/N]: ").lower() != "y":
        print("No changes.")
        return
    manager = _session_manager()
    try:
        manager.acquire(root, profile, env, kind, recover=True)
    except manager.SessionError as exc:
        raise ConfigError(str(exc)) from None
    print("Managed local session recovered. Reopen just chat or just logs.")


def run(action: str, *, path: Path = CONFIG, root: Path = ROOT) -> None:
    profile = load(path)
    ambient = dict(os.environ)
    # Managed credentials stay separate from the profile and argv.
    # Direct script and module invocations use the same small helper.
    if __package__:
        from . import dev_db_config as managed
    else:
        import dev_db_config as managed
    managed_profile = managed.matches(profile)
    managed_dashboard = managed_profile and action in (
        "run-all", "start-admin-ui", "start-model-admin", "start-admin-ui-config")
    env = environment(profile, ambient, action, derive_model_defaults=not managed_dashboard)
    if managed_profile:
        if managed.reset_pending(root) and action not in ("stop-app", "status"):
            raise ConfigError("Database reset incomplete; finish just reset-db first.")
        try:
            env["PGPASSFILE"] = str(managed.passfile(root))
        except (ValueError, OSError):
            raise ConfigError("Managed database credentials unavailable; run just setup-db or review recovery.") from None
    program, *args = COMMANDS[action]
    if managed_dashboard:
        program,args="python",["-m","scripts.dev_admin",action]
    executable = root / ".venv" / "bin" / program
    if not executable.is_file():
        raise ConfigError("Entry point unavailable; run just install first.")
    if managed_profile and action in ("chat", "logs"):
        _automatic_session(profile, env, action, root)
    # Fixed executable/argv, no shell interpolation or secret command args.
    os.chdir(root)
    os.execve(str(executable), [str(executable), *args], env)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("configure", "recover-local-session", *COMMANDS))
    args = parser.parse_args(argv)
    try:
        if args.action == "configure":
            configure()
        elif args.action == "recover-local-session":
            recover_local_session()
        else:
            run(args.action)
        return 0
    except (ConfigError, EOFError) as exc:
        print(str(exc) if isinstance(exc, ConfigError) else "Configuration cancelled.",
              file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130
    except OSError:
        print("Development action unavailable. Check local files and installation.",
              file=sys.stderr)
        return 4


if __name__ == "__main__":
    raise SystemExit(main())
