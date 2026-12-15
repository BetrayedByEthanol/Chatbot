"""ADM-C1/C2: real registry owner, deterministic protected store, fake provider."""
import hashlib
import json
from uuid import uuid4

import pytest
psycopg = pytest.importorskip("psycopg")

from fastapi.testclient import TestClient
from persona_agent.admin_credentials import (
    CredentialAdmin, CredentialTarget, PreviewRequest, ApplyRequest, CleanupRequest,
)
from persona_agent.admin_configuration import LocalConfigurationAuthority
from persona_agent.admin_http import create_admin_api, PREFIX
from persona_agent.admin_runtime import RuntimeController
from persona_agent.model_registry import read_registry, replace_registry
from persona_agent.model_registry_contracts import CredentialRef, RegistrySpec
from persona_agent.model_probe import probe_model
from persona_agent.runtime import PermissionDenied
from persona_agent.conversation_contracts import ModelUnavailable
from persona_agent.registered_model_gateway import resolve_credential
from credential_fixture import MemoryCredentials
from test_p35_f3a_model_contracts import fixture_spec
from test_p35_f3a_model_registry import operator, replace_command
from test_phase1_conversation import seed, call
from test_p35_f3b_runtime_routing import dispatch_rows
from test_phase1_model_gateway import FakeHTTPResponse
from test_mvp07a_application import provision
from test_p35_f2a_developer_cli import credential

BASE = "http://127.0.0.1:8765"
CONFIG = "c" * 43
OPERATOR = "o" * 43


@pytest.fixture
def scope(dsn):
    uid, iid = seed(dsn)
    spec = fixture_spec()
    cloud = spec.providers[1]
    # Shared references are retired as a group, not behind another provider.
    peer = cloud.model_copy(update={"provider_id": uuid4(), "enabled": False})
    spec = RegistrySpec.model_validate({**spec.model_dump(), "providers": (*spec.providers, peer)})
    call(dsn, replace_registry, operator(uid), replace_command(iid, spec))
    backend = MemoryCredentials()
    admin = CredentialAdmin(dsn=dsn, authority=LocalConfigurationAuthority(uid, iid, uuid4()), backend=backend)
    return uid, iid, spec, backend, admin


def prepare(admin, cid, action="ROTATE"):
    return admin.prepare(PreviewRequest(credential_id=cid, action=action,
        expected_revision=admin.inventory().revision))


def submit(admin, plan, secret=None):
    return admin.apply(ApplyRequest(plan=plan, preview_binding="0"*64,
        confirmed=True, secret=secret))


def test_add_rotate_revoke_preserves_shared_scope_and_dispatch_history(dsn, scope, monkeypatch):
    uid, iid, spec, backend, admin = scope
    old = spec.providers[1].credential
    profile = spec.profiles[2]
    assert admin.check(CredentialTarget(credential_id=old.credential_id)).availability == "MISSING"
    p = prepare(admin, old.credential_id)
    assert set(p.provider_ids) == {x.provider_id for x in spec.providers[1:]}
    added = submit(admin, p, "synthetic-first")
    assert added.outcome == "COMMITTED" and added.cleanup == "MISSING"
    first = CredentialRef(credential_id=p.replacement_id)
    assert added.receipt.owner_revision == 2
    assert admin.check(CredentialTarget(credential_id=first.credential_id)).availability == "AVAILABLE"
    current = call(dsn, read_registry, operator(uid), iid)
    assert all(x.credential == first for x in current.spec.providers[1:])
    assert current.spec.providers[1].enabled and not current.spec.providers[2].enabled
    assert current.spec.profiles == spec.profiles and current.spec.policies == spec.policies
    seen = []
    def transport(req, timeout):
        seen.append(req.get_header("Authorization"))
        return FakeHTTPResponse(b'{"choices":[{"finish_reason":"stop","message":{"content":"OK"}}]}')
    monkeypatch.setattr("persona_agent.registered_model_gateway.restricted_open", transport)
    assert call(dsn, probe_model, operator(uid), iid, profile_id=profile.profile_id, backend=backend).outcome == "SUCCESS"
    p2 = prepare(admin, first.credential_id)
    rotated = submit(admin, p2, "synthetic-second")
    second = CredentialRef(credential_id=p2.replacement_id)
    assert rotated.outcome == "COMMITTED" and rotated.cleanup == "DELETED"
    assert backend.check(uid, first) == "MISSING"
    assert resolve_credential(uid, second, backend=backend) == "synthetic-second"
    with pytest.raises(ModelUnavailable):
        resolve_credential(uuid4(), second, backend=backend)
    assert call(dsn, probe_model, operator(uid), iid, profile_id=profile.profile_id, backend=backend).outcome == "SUCCESS"
    assert seen == ["Bearer synthetic-first", "Bearer synthetic-second"]
    assert submit(admin, p2, "must-not-overwrite").receipt.replayed is False
    assert backend.resolve(uid, second) == "synthetic-second"
    revoke = prepare(admin, second.credential_id, "REVOKE")
    result = submit(admin, revoke)
    assert result.outcome == "COMMITTED" and result.cleanup == "DELETED"
    assert backend.check(uid, second) == "MISSING"
    current = call(dsn, read_registry, operator(uid), iid)
    assert current.revision == 4
    assert all(not x.enabled for x in current.spec.providers[1:])
    assert set(current.spec.revoked_credentials) == {old.credential_id, first.credential_id, second.credential_id}
    assert call(dsn, probe_model, operator(uid), iid, profile_id=profile.profile_id, backend=backend).outcome == "UNAVAILABLE"
    rows = dispatch_rows(dsn, uid, iid)
    assert [(r["registry_revision"], r["status"]) for r in rows] == [(2, "SUCCEEDED"), (3, "SUCCEEDED")]
    assert len(seen) == 2
    assert admin.cleanup(CleanupRequest(credential_id=second.credential_id, confirmed=True)).outcome == "MISSING"
    with psycopg.connect(dsn, autocommit=True) as conn:
        saved = conn.execute("SELECT spec FROM model_registry_revisions WHERE user_id=%s", (uid,)).fetchall()
        receipts = conn.execute("SELECT * FROM admin_configuration_receipts WHERE user_id=%s", (uid,)).fetchall()
        events = conn.execute("SELECT payload FROM events WHERE user_id=%s", (uid,)).fetchall()
    assert "synthetic-first" not in repr((saved, receipts, events, rows))
    assert "synthetic-second" not in repr((saved, receipts, events, rows))


def test_stale_preview_and_uncertain_staging_fail_closed(dsn, scope, monkeypatch):
    uid, iid, spec, backend, admin = scope
    old = spec.providers[1].credential
    p = prepare(admin, old.credential_id)
    call(dsn, replace_registry, operator(uid), replace_command(iid, spec, 1))
    assert submit(admin, p, "stale-key").outcome == "STALE"
    assert not backend.items
    p = prepare(admin, old.credential_id)
    actual_store = backend.store
    def uncertain(user, ref, value):
        actual_store(user, ref, value)
        return "UNKNOWN"
    monkeypatch.setattr(backend, "store", uncertain)
    unknown = submit(admin, p, "staged-key")
    assert unknown.outcome == "UNKNOWN" and unknown.staged_item_may_remain
    assert admin.inventory().revision == "2"
    monkeypatch.setattr(backend, "store", actual_store)
    assert submit(admin, p, "wrong-key").outcome == "STORE_CONFLICT"
    assert admin.inventory().revision == "2"
    assert submit(admin, p, "staged-key").outcome == "COMMITTED"
    assert admin.inventory().revision == "3"


def test_owner_revision_change_after_staging_never_deletes_uncertain_reference(dsn, scope, monkeypatch):
    uid, iid, spec, backend, admin = scope
    old = spec.providers[1].credential
    backend.store(uid, old, "old-synthetic-key")
    p = prepare(admin, old.credential_id)
    actual_store = backend.store

    def concurrent_update(user, ref, value):
        stored = actual_store(user, ref, value)
        call(dsn, replace_registry, operator(uid), replace_command(iid, spec, 1))
        return stored

    monkeypatch.setattr(backend, "store", concurrent_update)
    result = submit(admin, p, "new-synthetic-key")
    assert result.outcome == "STALE" and result.staged_item_may_remain
    assert admin.inventory().revision == "2"
    assert backend.check(uid, old) == "AVAILABLE"
    staged = CredentialRef(credential_id=p.replacement_id)
    assert backend.check(uid, staged) == "AVAILABLE"
    with pytest.raises(PermissionDenied):
        admin.cleanup(CleanupRequest(credential_id=staged.credential_id, confirmed=True))


def test_revoke_commits_even_if_keyring_locked_cleanup_retry(scope, monkeypatch):
    uid, iid, spec, backend, admin = scope
    old = spec.providers[1].credential
    backend.store(uid, old, "synthetic-key")
    with pytest.raises(PermissionDenied):
        admin.cleanup(CleanupRequest(credential_id=old.credential_id, confirmed=True))
    actual_delete = backend.delete
    monkeypatch.setattr(backend, "delete", lambda *args: "LOCKED")
    result = submit(admin, prepare(admin, old.credential_id, "REVOKE"))
    assert result.outcome == "COMMITTED" and result.cleanup == "PENDING"
    assert admin.inventory().retired == [old.credential_id]
    assert backend.check(uid, old) == "AVAILABLE"  # not a revocation rollback
    monkeypatch.setattr(backend, "delete", actual_delete)
    assert admin.cleanup(CleanupRequest(credential_id=old.credential_id, confirmed=True)).outcome == "DELETED"


def test_http_write_only_configuration_separation_and_exact_preview(dsn, scope, tmp_path):
    uid, iid, spec, backend, admin = scope
    old = spec.providers[1].credential
    path = PREFIX + "/credentials"
    controller = RuntimeController(tmp_path / "runtime", env={})
    app = create_admin_api(dsn=dsn, directory=controller.directory, instance_id=iid,
        runtime_controller=controller, operator_digest=hashlib.sha256(OPERATOR.encode()).digest(),
        credential_admin=admin, configuration_digest=hashlib.sha256(CONFIG.encode()).digest())
    with TestClient(app, base_url=BASE, headers={"Origin": BASE}) as client:
        def login(kind, token):
            return client.post(PREFIX + "/session", json={"kind": kind, "credential": token})
        assert client.get(path).status_code == 401
        assert login("configuration", OPERATOR).status_code == 403
        assert login("operator", OPERATOR).status_code == 200
        assert client.get(path).status_code == 403
        assert login("inspection", credential(dsn, uid, iid).token).status_code == 200
        assert client.get(path).status_code == 403
        assert login("application", provision(dsn, uid, iid).token).status_code == 200
        assert client.get(path).status_code == 403
        assert login("configuration", CONFIG).status_code == 200
        assert client.get(PREFIX + "/session").json() == {"kind": "configuration", "instance_id": str(iid)}
        assert client.get(PREFIX + "/runtime/status").status_code == 403
        assert client.get(path).json()["revision"] == "1"
        assert client.post(path + "/check", json={"credential_id": str(uuid4())}).status_code == 403
        draft = {"credential_id": str(old.credential_id), "action": "ROTATE", "expected_revision": "1"}
        preview = client.post(path + "/preview", json=draft)
        assert preview.status_code == 200, preview.text
        p = preview.json()
        assert "secret" not in preview.text
        body = {**p, "confirmed": True, "secret": "synthetic-http-secret"}
        assert client.post(path + "/apply", json={**body, "confirmed": False}).status_code == 403
        assert client.post(path + "/apply", json={**body, "confirmed": 1}).status_code == 422
        assert client.post(path + "/apply", json={**body, "secret": "private key"}).status_code == 422
        assert client.post(path + "/apply", json=body, headers={"Origin": "http://evil.test"}).status_code == 403
        assert client.post(path + "/apply", json={**body, "plan": {**p["plan"], "replacement_id": str(uuid4())}}).status_code == 403
        # A new login invalidates a preview from the previous browser session.
        assert login("configuration", CONFIG).status_code == 200
        assert client.post(path + "/apply", json=body).status_code == 403
        assert not backend.items
        p = client.post(path + "/preview", json=draft).json()
        body = {**p, "confirmed": True, "secret": "synthetic-http-secret"}
        applied = client.post(path + "/apply", json=body)
        assert applied.status_code == 200, applied.text
        assert applied.json()["outcome"] == "COMMITTED"
        assert "synthetic-http-secret" not in applied.text
        assert applied.headers["cache-control"] == "no-store"
        receipt = client.post(path + "/receipt", json=p)
        assert receipt.status_code == 200 and receipt.json()["owner_revision"] == 2
        check = client.post(path + "/check", json={"credential_id": p["plan"]["replacement_id"]})
        assert check.json()["availability"] == "AVAILABLE" and "synthetic-http-secret" not in check.text
        assert "synthetic-http-secret" not in client.get(path).text
        assert client.post(path + "/cleanup", json={"credential_id": p["plan"]["replacement_id"],
                                                    "confirmed": True}).status_code == 403
        assert client.post(PREFIX + "/logout", json={}).status_code == 204
        assert client.post(path + "/apply", json=body).status_code == 401
