"""Protected model credential boundary (ADM-2A).

No persistent cache, plaintext fallback, database access or provider calls.
The desktop implementation uses the OS Secret Service through a bounded
private subprocess. A future server backend implements the same protocol.
"""
import json
import os
import subprocess
import sys
from typing import Protocol, Literal
from uuid import UUID

from .model_registry_contracts import CredentialRef

BACKEND_ENV = "PERSONA_CREDENTIAL_BACKEND"
TIMEOUT_SECONDS = 5
Availability = Literal["AVAILABLE", "MISSING", "LOCKED", "UNAVAILABLE", "CONFLICT"]
Outcome = Literal["STORED", "EXISTS", "DELETED", "MISSING", "LOCKED", "UNAVAILABLE", "CONFLICT", "UNKNOWN"]


class CredentialUnavailable(Exception):
    """Fixed sanitized error; never contains a backend exception or secret."""


def valid_secret(value):
    return (type(value) is str and 1 <= len(value) <= 512 and value.isascii()
            and all(33 <= ord(ch) <= 126 for ch in value))


def attributes(user_id, ref):
    if type(user_id) is not UUID or type(ref) is not CredentialRef:
        raise ValueError("invalid credential scope")
    return {"application": "persistent-persona-agent.model-credential.v1",
            "user_id": str(user_id), "credential_id": str(ref.credential_id)}


class CredentialBackend(Protocol):
    def resolve(self, user_id: UUID, ref: CredentialRef) -> str: ...
    def check(self, user_id: UUID, ref: CredentialRef) -> Availability: ...
    def store(self, user_id: UUID, ref: CredentialRef, secret: str) -> Outcome: ...
    def delete(self, user_id: UUID, ref: CredentialRef) -> Outcome: ...


class SecretServiceBackend:
    """One bounded OS call per request; keyring values only in private pipes/RAM."""
    def __init__(self, *, env=None):
        source = os.environ if env is None else env
        # No model keys, application credentials, DSNs or arbitrary provider
        # configuration in the helper environment. Use the same user bus.
        self._env = {k: v for k, v in source.items() if k in (
            "DBUS_SESSION_BUS_ADDRESS", "XDG_RUNTIME_DIR", "HOME", "PATH",
            "LANG", "LC_ALL", "XDG_DATA_HOME", "XDG_CONFIG_HOME")}

    def _call(self, action, user_id, ref, secret=None):
        request = {"action": action, "attributes": attributes(user_id, ref)}
        if action == "store":
            if not valid_secret(secret):
                raise ValueError("invalid model credential")
            request["secret"] = secret
        # Explicit login-session bus required. Never autolaunch a different bus.
        if not self._env.get("DBUS_SESSION_BUS_ADDRESS"):
            return {"status": "UNAVAILABLE"}
        try:
            result = subprocess.run(
                [sys.executable, "-m", "persona_agent.secret_service_helper"],
                input=json.dumps(request, ensure_ascii=True).encode("ascii"),
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                env=self._env, close_fds=True, timeout=TIMEOUT_SECONDS, check=False)
            if result.returncode or len(result.stdout) > 4096:
                return {"status": "UNAVAILABLE" if action in ("resolve", "check") else "UNKNOWN"}
            value = json.loads(result.stdout)
            if not isinstance(value, dict):
                raise ValueError("invalid backend response")
            return value
        except (OSError, ValueError, subprocess.TimeoutExpired):
            return {"status": "UNAVAILABLE" if action in ("resolve", "check") else "UNKNOWN"}

    def resolve(self, user_id, ref):
        result = self._call("resolve", user_id, ref)
        if result.get("status") != "AVAILABLE" or not valid_secret(result.get("secret")):
            raise CredentialUnavailable("model credential unavailable")
        return result["secret"]

    def check(self, user_id, ref):
        status = self._call("check", user_id, ref).get("status")
        return status if status in ("AVAILABLE", "MISSING", "LOCKED", "CONFLICT", "UNAVAILABLE") else "UNAVAILABLE"

    def store(self, user_id, ref, secret):
        status = self._call("store", user_id, ref, secret).get("status")
        return status if status in ("STORED", "EXISTS", "LOCKED", "CONFLICT", "UNAVAILABLE", "UNKNOWN") else "UNKNOWN"

    def delete(self, user_id, ref):
        status = self._call("delete", user_id, ref).get("status")
        return status if status in ("DELETED", "MISSING", "LOCKED", "CONFLICT", "UNAVAILABLE", "UNKNOWN") else "UNKNOWN"


class DisabledCredentialBackend:
    """Configuration-only facade: never resolves, stores or deletes secrets."""
    def resolve(self,user_id,ref):
        raise CredentialUnavailable("protected credential backend disabled")
    def check(self,user_id,ref):
        return "UNAVAILABLE"
    def store(self,user_id,ref,secret):
        return "UNAVAILABLE"
    def delete(self,user_id,ref):
        return "UNAVAILABLE"


def configured_backend(env=None) -> CredentialBackend:
    source = os.environ if env is None else env
    if source.get(BACKEND_ENV) == "secret-service":
        return SecretServiceBackend(env=source)
    raise CredentialUnavailable("protected credential backend unavailable")
