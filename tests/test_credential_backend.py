"""Deterministic Secret Service protocol and resolver tests; no real keys or bus."""
import json
import subprocess
from uuid import uuid4

import pytest

from persona_agent.credential_backend import (
    attributes, configured_backend, CredentialUnavailable, SecretServiceBackend, TIMEOUT_SECONDS,
)
from persona_agent.conversation_contracts import ModelUnavailable
from persona_agent.model_registry_contracts import CredentialRef
from persona_agent.registered_model_gateway import resolve_credential
from persona_agent.secret_service_helper import perform
from persona_agent.local_runtime import service_environment


class Item:
    def __init__(self, attrs, value, locked=False):
        self.attrs, self.value, self.locked = attrs, value, locked
        self.deleted = False

    def get_attributes(self):
        return self.attrs

    def is_locked(self):
        return self.locked

    def get_secret(self):
        assert not self.locked
        return self.value

    def delete(self):
        assert not self.locked
        self.deleted = True


class FakeService:
    def __init__(self):
        self.items = []
        self.locked = False
        self.closed = 0

    def dbus_init(self):
        return self

    def close(self):
        self.closed += 1

    def search_items(self, connection, attrs):
        assert connection is self
        return (i for i in self.items if not i.deleted and all(i.attrs.get(k) == v for k, v in attrs.items()))

    def Collection(self, connection):
        assert connection is self
        return self

    def is_locked(self):
        return self.locked

    def create_item(self, label, attrs, secret, replace):
        assert not replace and not self.locked
        assert label == "Persona model credential"
        self.items.append(Item(attrs, secret))


def test_helper_scoped_create_check_resolve_immutable_delete():
    service = FakeService()
    uid, other = uuid4(), uuid4()
    ref = CredentialRef(credential_id=uuid4())
    attrs = attributes(uid, ref)
    def run(action, **kwargs):
        return perform(service, {"action": action, "attributes": attrs, **kwargs})
    assert run("check") == {"status": "MISSING"}
    assert run("store", secret="synthetic-key-one") == {"status": "STORED"}
    assert run("check") == {"status": "AVAILABLE"}
    assert run("resolve") == {"status": "AVAILABLE", "secret": "synthetic-key-one"}
    assert run("store", secret="synthetic-key-two") == {"status": "EXISTS"}
    assert len(service.items) == 1
    assert perform(service, {"action": "resolve", "attributes": attributes(other, ref)}) == {"status": "MISSING"}
    assert run("delete") == {"status": "DELETED"}
    assert run("resolve") == {"status": "MISSING"}
    assert service.closed == 8


def test_helper_locked_conflicting_and_malformed_references_fail_closed():
    service = FakeService()
    ref = CredentialRef(credential_id=uuid4())
    attrs = attributes(uuid4(), ref)
    service.locked = True
    assert perform(service, {"action": "store", "attributes": attrs, "secret": "fixture"}) == {"status": "LOCKED"}
    service.items.append(Item(attrs, b"fixture", locked=True))
    for action in ("resolve", "check", "delete"):
        assert perform(service, {"action": action, "attributes": attrs}) == {"status": "LOCKED"}
    service.items.append(Item(attrs, b"other"))
    assert perform(service, {"action": "resolve", "attributes": attrs}) == {"status": "CONFLICT"}
    with pytest.raises(ValueError):
        perform(service, {"action": "resolve", "attributes": {**attrs, "application": "foreign"}})
    with pytest.raises(ValueError):
        perform(service, {"action": "store", "attributes": attrs, "secret": "bad key"})
    assert not any(i.deleted for i in service.items)


def test_backend_explicit_selection_no_fallback_and_no_child_env_secrets(monkeypatch):
    uid, ref = uuid4(), CredentialRef(credential_id=uuid4())
    old_name = "PERSONA_MODEL_KEY_" + uid.hex.upper() + "_" + ref.credential_id.hex.upper()
    env = {old_name: "legacy-secret", "PERSONA_APPLICATION_TOKEN": "client-secret",
           "PERSONA_APPLICATION_DSN": "db-secret", "DBUS_SESSION_BUS_ADDRESS": "unix:path=/test"}
    with pytest.raises(ModelUnavailable):
        resolve_credential(uid, ref, env=env)
    with pytest.raises(CredentialUnavailable):
        configured_backend({**env, "PERSONA_CREDENTIAL_BACKEND": "unsupported"})
    seen = []
    def execute(argv, **kwargs):
        seen.append((argv, kwargs))
        payload = json.loads(kwargs["input"])
        assert payload["attributes"] == attributes(uid, ref)
        assert kwargs["timeout"] == TIMEOUT_SECONDS
        assert kwargs["env"] == {"DBUS_SESSION_BUS_ADDRESS": "unix:path=/test"}
        assert "legacy-secret" not in repr(argv) and "synthetic-key" not in repr(argv)
        value = {"status": "AVAILABLE", "secret": "synthetic-key"} if payload["action"] == "resolve" else {"status": "STORED"}
        return subprocess.CompletedProcess(argv, 0, stdout=json.dumps(value).encode())
    monkeypatch.setattr("persona_agent.credential_backend.subprocess.run", execute)
    backend = configured_backend({**env, "PERSONA_CREDENTIAL_BACKEND": "secret-service"})
    assert backend.store(uid, ref, "synthetic-key") == "STORED"
    assert resolve_credential(uid, ref, backend=backend) == "synthetic-key"
    assert resolve_credential(uid, ref, backend=backend) == "synthetic-key"
    assert len(seen) == 3  # no cache
    assert old_name not in service_environment(env)
    assert service_environment(env)["DBUS_SESSION_BUS_ADDRESS"] == env["DBUS_SESSION_BUS_ADDRESS"]


def test_backend_timeout_is_sanitized_and_mutation_outcome_unknown(monkeypatch):
    uid, ref = uuid4(), CredentialRef(credential_id=uuid4())
    backend = SecretServiceBackend(env={"DBUS_SESSION_BUS_ADDRESS": "unix:path=/test"})
    calls = []
    def timeout(argv, **kwargs):
        calls.append(argv)
        raise subprocess.TimeoutExpired(argv, TIMEOUT_SECONDS, output=b"private-error")
    monkeypatch.setattr("persona_agent.credential_backend.subprocess.run", timeout)
    assert backend.check(uid, ref) == "UNAVAILABLE"
    assert backend.store(uid, ref, "synthetic-key") == "UNKNOWN"
    assert backend.delete(uid, ref) == "UNKNOWN"
    with pytest.raises(ModelUnavailable, match="model credential unavailable") as failure:
        resolve_credential(uid, ref, backend=backend)
    assert failure.value.__suppress_context__
    assert len(calls) == 4
    absent = SecretServiceBackend(env={})
    assert absent.check(uid, ref) == "UNAVAILABLE"
    assert len(calls) == 4
