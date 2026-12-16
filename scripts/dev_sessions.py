"""Trusted same-UID convenience sessions for the managed synthetic development DB.

No new public login endpoint, schema, general authorization bypass or runtime
daemon. The existing session owners issue and validate every bearer.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import sys
import tempfile
from uuid import UUID

if __package__:
    from . import dev_db, dev_db_config as cfg
else:
    import dev_db
    import dev_db_config as cfg

# A separate issuer attribution, stable across this checkout's launches.
# Never infer authority from a bearer or an inspector role.
TTL_SECONDS = 3600
KINDS = ("application", "inspection")
LOCK_KEYS = {"application": 354002, "inspection": 354003}


class SessionError(ValueError):
    """Fixed messages only, never contains a credential."""


def _digest(value):
    return hashlib.sha256(value.encode("ascii")).hexdigest()


def _token_valid(kind, token):
    return isinstance(token, str) and re.fullmatch(
        r"[A-Za-z0-9_-]{43}" if kind == "application" else r"ins_[A-Za-z0-9_-]{43}", token
    ) is not None


def _cache_path(db, kind):
    return db.directory / f"local-{kind}.json"


def read_cache(db, kind):
    try:
        raw = cfg.read_private(_cache_path(db, kind))
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        raise SessionError("Local session cache is unsafe; inspect private development files.") from None
    try:
        data = json.loads(raw)
        if (type(data) is not dict or set(data) != {"session_id", "token"}
                or str(UUID(data["session_id"])) != data["session_id"]
                or not _token_valid(kind, data["token"])):
            raise ValueError
        return data
    except (ValueError, TypeError, KeyError, AttributeError):
        raise SessionError("Local session cache is invalid; inspect private development files.") from None


def write_cache(db, kind, credential):
    # Reject unsafe existing targets. Explicit recovery may replace a valid
    # or missing cache; do not silently replace a malformed/symlink file.
    read_cache(db, kind)
    fd, temporary = tempfile.mkstemp(prefix=f".local-{kind}-", dir=db.directory)
    try:
        with os.fdopen(fd, "w", encoding="ascii") as stream:
            json.dump({"session_id": str(credential.session_id), "token": credential.token},
                      stream, separators=(",", ":"))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, _cache_path(db, kind))
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def _scope(conn, db, profile, env):
    from persona_agent.restore_startup import startup_blockers
    if not cfg.matches(profile):
        raise SessionError("Automatic sessions require the managed synthetic development database.")
    dev_db.require_journal(conn, db.project)
    if dev_db.pending(dev_db.migration_plan(db.root), dev_db.history(conn)):
        raise SessionError("Pending managed migrations; stop the app and migrate explicitly.")
    expected = tuple(UUID(profile[key]) for key in
                     ("DEV_USER_ID", "DEV_INSTANCE_ID", "DEV_PRINCIPAL_ID"))
    actual = conn.execute("""SELECT user_id,instance_id,principal_id
        FROM persona_dev_setup.bootstrap WHERE singleton""").fetchone()
    if actual != expected:
        raise SessionError("Profile is not the managed initial synthetic persona; use manual credentials.")
    if startup_blockers(conn, env=env):
        raise SessionError("Restore startup is blocked; automatic session provisioning is unavailable.")
    return expected


def _latest(conn, kind, actor, instance, principal):
    from psycopg.rows import dict_row
    with conn.cursor(row_factory=dict_row) as cur:
        if kind == "application":
            cur.execute("""SELECT session_id,conversation_id,selection_generation,token_sha256,
                revoked_at,expires_at,clock_timestamp() AS now FROM application_sessions
                WHERE user_id=%s AND instance_id=%s AND issued_by=%s
                ORDER BY created_at DESC,session_id DESC LIMIT 1 FOR SHARE""",
                (actor.user_id, instance, actor.source_id))
        else:
            cur.execute("""SELECT session_id,token_sha256,revoked_at,expires_at,
                clock_timestamp() AS now, role,private_read,private_export,private_capture,sensitive_grant_ref
                FROM inspection_sessions WHERE user_id=%s AND instance_id=%s
                AND principal_id=%s AND issued_by_sha256=%s
                ORDER BY issued_at DESC,session_id DESC LIMIT 1 FOR SHARE""",
                (actor.user_id, instance, principal, _digest(actor.source_id)))
        return cur.fetchone()


def _selection(conn, user, instance):
    row = conn.execute("""SELECT instance_id,generation,mode FROM persona_selection
        WHERE user_id=%s""", (user,)).fetchone()
    if row is None or row[0] != instance or row[2] != "FOREGROUND":
        raise SessionError("Configured persona is not selected Foreground. Use explicit lifecycle controls.")
    return row[1]


def _verify(conn, kind, token, user, instance, principal, row):
    from persona_agent.application_auth import authenticate_application
    from persona_agent.inspection import check_inspection_access, InspectionAction, InspectionRole
    if kind == "application":
        identity = authenticate_application(conn, token)
        if (identity.session_id, identity.user_id, identity.instance_id,
                identity.conversation_id, identity.generation) != (
                row["session_id"], user, instance, row["conversation_id"], row["selection_generation"]):
            raise SessionError("Local application session scope mismatch.")
    else:
        identity = check_inspection_access(conn, token, instance, InspectionAction.READ_METADATA)
        if (identity.session_id, identity.user_id, identity.instance_id, identity.principal_id,
                identity.role) != (row["session_id"], user, instance, principal, InspectionRole.DEVELOPER):
            raise SessionError("Local inspection session scope mismatch.")


def _inspection_is_metadata(row):
    return (row["role"] == "DEVELOPER" and not row["private_read"]
            and not row["private_export"] and not row["private_capture"]
            and row["sensitive_grant_ref"] is None)


def _issue(conn, kind, actor, instance, principal, generation, conversation):
    from persona_agent.application_auth import issue_application_session
    from persona_agent.inspection import issue_inspection_session, InspectionRole
    if kind == "application":
        return issue_application_session(conn, actor, instance, generation,
                                         conversation_id=conversation, ttl_seconds=TTL_SECONDS)
    return issue_inspection_session(conn, actor, instance, principal_id=principal,
                                    role=InspectionRole.DEVELOPER, ttl_seconds=TTL_SECONDS)


def _revoke(conn, kind, actor, session_id):
    from persona_agent.application_auth import revoke_application_session
    from persona_agent.inspection import revoke_inspection_session
    owner = revoke_application_session if kind == "application" else revoke_inspection_session
    owner(conn, actor, session_id)


def acquire(root, profile, env, kind, *, recover=False):
    """Reuse, issue, or renew at launch; never renew an active client in place.

    Database advisory lock serializes this local issuer, including cache
    publication. A normal renewal holds the expired predecessor's share
    lock across the short new issuer transaction, so an already committed
    revocation cannot be mistaken for expiry. No inference under locks.
    """
    from persona_agent.lifecycle import TrustedPlatformActor
    from persona_agent.runtime import PermissionDenied, StaleSelection
    if kind not in KINDS or not cfg.matches(profile):
        raise SessionError("Automatic sessions require the managed synthetic development database.")
    db = dev_db.ManagedDB(root)
    try:
        # Establish both validated local connections before taking any row
        # locks; Docker ownership checks and filesystem publication must not
        # run inside the predecessor transaction.
        with db.connect() as conn, db.connect() as issuing:
            user, instance, principal = _scope(conn, db, profile, env)
            actor = TrustedPlatformActor(user_id=user, source_id=f"local-dev-session:{db.project}:{principal}")
            if not conn.execute("SELECT pg_try_advisory_lock(%s)", (LOCK_KEYS[kind],)).fetchone()[0]:
                raise SessionError("Another local session launch is in progress; retry after it finishes.")
            cache = read_cache(db, kind)
            generation = _selection(conn, user, instance) if kind == "application" else None
            # Read prior owner state under lock. The cached token is never
            # sufficient authority; owner readback is mandatory on every launch.
            with conn.transaction():
                row = _latest(conn, kind, actor, instance, principal)
                if row is not None and kind == "inspection" and not _inspection_is_metadata(row):
                    raise SessionError("Unexpected inspection authority; use manual credentials.")
                conversation = row["conversation_id"] if row is not None and kind == "application" else None
                if not recover:
                    if row is None and cache is not None:
                        raise SessionError("Local session owner record unavailable; explicit recovery required.")
                    if row is not None:
                        if row["revoked_at"] is not None:
                            raise SessionError("Local session revoked; use just recover-local-session for explicit recovery.")
                        if (cache is None or cache["session_id"] != str(row["session_id"])
                                or _digest(cache["token"]) != row["token_sha256"]):
                            raise SessionError("Local session cache lost or mismatched; use just recover-local-session.")
                        if kind == "application" and row["selection_generation"] != generation:
                            raise SessionError("Persona generation changed; use just recover-local-session.")
                        if row["expires_at"] > row["now"]:
                            reuse = True
                        else:
                            reuse = False
                    else:
                        reuse = False
                    if not reuse:
                        # The owner requires an idle connection; use a separate
                        # short connection while protecting the predecessor.
                        credential = _issue(issuing, kind, actor, instance, principal, generation, conversation)
                else:
                    reuse = False
            if recover:
                # Explicit operator recovery may revoke the exact prior session,
                # not any unrelated/manual session or a different persona.
                if row is not None and row["revoked_at"] is None:
                    _revoke(conn, kind, actor, row["session_id"])
                credential = _issue(conn, kind, actor, instance, principal, generation, conversation)
            if not reuse:
                write_cache(db, kind, credential)
            if reuse:
                _verify(conn, kind, cache["token"], user, instance, principal, row)
                return cache["token"]
            # Use the same owner authentication path for the newly issued
            # credential. A concurrent lifecycle change still fails closed.
            with conn.transaction():
                fresh = _latest(conn, kind, actor, instance, principal)
            if fresh is None or fresh["session_id"] != credential.session_id:
                raise SessionError("Issued session could not be verified; explicit recovery required.")
            _verify(conn, kind, credential.token, user, instance, principal, fresh)
            return credential.token
    except SessionError:
        raise
    except (PermissionDenied, StaleSelection):
        raise SessionError("Local session is no longer authorized; use explicit lifecycle or session recovery.") from None
    except Exception:
        # Owner, DB, Docker, file and credential errors may contain private
        # details. Fail closed, never print the bearer or raw exception.
        raise SessionError("Managed local session unavailable; check database, profile and runtime.") from None
