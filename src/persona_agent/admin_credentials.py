"""ADM-C1/C2: trusted configuration facade, no new registry owner.

Secret operations are outside PostgreSQL transactions. The existing
configuration owner commits the reference change and durable receipt.
"""
import hmac
from threading import Lock
from typing import Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, SecretStr, StrictBool, field_validator

from .admin_configuration import (
    LocalConfigurationAuthority, RegistryChange, ConfigurationReceipt,
    preview_configuration, apply_configuration, configuration_receipt,
)
from .credential_backend import (CredentialBackend, CredentialUnavailable, Availability,
    valid_secret, configured_backend, DisabledCredentialBackend)
from .lifecycle import TrustedPlatformActor
from .local_admin_core import _connect
from .model_registry import REGISTRY_OPERATOR, read_registry
from .model_registry_contracts import CredentialRef, ProviderKind, RegistrySpec, ReplaceRegistry
from .runtime import PermissionDenied, VersionConflict, IdempotencyConflict

REVISION = r"^(0|[1-9][0-9]{0,18})$"
DIGEST = r"^[0-9a-f]{64}$"
Action = Literal["ROTATE", "REVOKE"]


class Contract(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)


class CredentialTarget(Contract):
    credential_id: UUID


class CredentialRow(CredentialTarget):
    provider_ids: list[UUID] = Field(max_length=16)
    enabled_provider_ids: list[UUID] = Field(max_length=16)
    revoked: StrictBool


class CredentialInventory(Contract):
    user_id: UUID
    audit_instance_id: UUID
    revision: str = Field(pattern=REVISION)
    references: list[CredentialRow] = Field(max_length=16)
    retired: list[UUID] = Field(max_length=1024)


class CredentialCheck(CredentialTarget):
    availability: Availability


class PreviewRequest(CredentialTarget):
    action: Action
    expected_revision: str = Field(strict=True, pattern=REVISION)

    @field_validator("expected_revision")
    @classmethod
    def bounded_revision(cls, value):
        if int(value) > 2**63-2:
            raise ValueError("invalid expected revision")
        return value


class Plan(PreviewRequest):
    request_id: UUID
    replacement_id: UUID | None
    provider_ids: list[UUID] = Field(min_length=1, max_length=16)
    approval_sha256: str = Field(pattern=DIGEST)


class Preview(Contract):
    plan: Plan
    preview_binding: str = Field(pattern=DIGEST)


class ApplyRequest(Preview):
    confirmed: StrictBool
    secret: SecretStr | None = None

    @field_validator("secret")
    @classmethod
    def valid_credential(cls, value):
        if value is not None and not valid_secret(value.get_secret_value()):
            raise ValueError("invalid credential")
        return value


class ApplyResult(Contract):
    request_id: UUID
    replacement_id: UUID | None
    outcome: Literal["COMMITTED", "STALE", "BUSY", "STORE_UNAVAILABLE",
                     "STORE_CONFLICT", "UNKNOWN"]
    receipt: ConfigurationReceipt | None = None
    cleanup: Literal["DELETED", "MISSING", "PENDING", "NOT_ATTEMPTED"] = "NOT_ATTEMPTED"
    # A staged item may remain after a lost response or stale commit. Never
    # delete a possibly activated reference based on an uncertain outcome.
    staged_item_may_remain: StrictBool = False


class CleanupRequest(CredentialTarget):
    confirmed: StrictBool


class CleanupResult(CredentialTarget):
    outcome: Literal["DELETED", "MISSING", "PENDING", "BUSY"]


def _change(snapshot, authority, plan):
    if snapshot.revision != int(plan.expected_revision):
        raise VersionConflict("credential preview stale")
    old = plan.credential_id
    matched = [p for p in snapshot.spec.providers if p.credential and
               p.credential.credential_id == old and p.kind is ProviderKind.OPENAI]
    if not matched:
        raise PermissionDenied("credential reference unavailable")
    ids = sorted((p.provider_id for p in matched), key=str)
    revoked = set(snapshot.spec.revoked_credentials)
    replacement = plan.replacement_id
    if plan.action == "ROTATE":
        if replacement is None or replacement in revoked or any(
                p.credential and p.credential.credential_id == replacement for p in snapshot.spec.providers):
            raise ValueError("invalid replacement reference")
    elif replacement is not None or old in revoked:
        raise VersionConflict("credential already retired")
    providers = []
    for provider in snapshot.spec.providers:
        if provider.provider_id in ids:
            if plan.action == "ROTATE":
                provider = provider.model_copy(update={"credential": CredentialRef(credential_id=replacement)})
            else:
                provider = provider.model_copy(update={"enabled": False})
        providers.append(provider)
    spec = RegistrySpec.model_validate({
        **snapshot.spec.model_dump(), "providers": tuple(providers),
        "revoked_credentials": tuple(sorted(revoked | {old}, key=str)),
    })
    change = RegistryChange(action="REPLACE_REGISTRY", command=ReplaceRegistry(
        instance_id=authority.instance_id, request_id=plan.request_id,
        expected_revision=snapshot.revision, spec=spec))
    return ids, change


class CredentialAdmin:
    def __init__(self, *, dsn, authority: LocalConfigurationAuthority, backend: CredentialBackend):
        if not dsn or type(authority) is not LocalConfigurationAuthority:
            raise ValueError("invalid trusted credential configuration")
        self._dsn = dsn
        self.authority = authority
        self._backend = backend
        self._mutex = Lock()

    @classmethod
    def from_env(cls, env, *, local_models_only=False):
        # The existing explicit configuration authority is not inferred from
        # an inspection token or runtime operator credential.
        authority = LocalConfigurationAuthority(UUID(env["PERSONA_ADMIN_USER_ID"]),
            UUID(env["PERSONA_ADMIN_INSTANCE_ID"]), UUID(env["PERSONA_ADMIN_PRINCIPAL_ID"]))
        backend=DisabledCredentialBackend() if local_models_only else configured_backend(env)
        return cls(dsn=env["PERSONA_ADMIN_DSN"], authority=authority, backend=backend)

    def budget_admin(self):
        """Use the same explicit trusted configuration authority."""
        from .admin_budgets import BudgetAdmin
        return BudgetAdmin(dsn=self._dsn, authority=self.authority)

    def registry_admin(self):
        """Share the explicitly configured authority and selected protected backend."""
        from .admin_models import RegistryAdmin
        return RegistryAdmin(dsn=self._dsn, authority=self.authority, backend=self._backend)

    def _snapshot(self):
        with _connect(self._dsn) as conn:
            return read_registry(conn, TrustedPlatformActor(user_id=self.authority.user_id,
                source_id=REGISTRY_OPERATOR), self.authority.instance_id)

    def inventory(self):
        snapshot = self._snapshot()
        refs = {}
        for provider in snapshot.spec.providers:
            if provider.credential:
                refs.setdefault(provider.credential.credential_id, []).append(provider)
        retired = set(snapshot.spec.revoked_credentials)
        return CredentialInventory(user_id=self.authority.user_id, audit_instance_id=self.authority.instance_id,
            revision=str(snapshot.revision), references=[
                CredentialRow(credential_id=cid, provider_ids=[p.provider_id for p in providers],
                    enabled_provider_ids=[p.provider_id for p in providers if p.enabled], revoked=cid in retired)
                for cid, providers in refs.items()], retired=sorted(retired, key=str))

    def check(self, target):
        snapshot = self._snapshot()
        cid = target.credential_id
        if cid not in snapshot.spec.revoked_credentials and not any(
                p.credential and p.credential.credential_id == cid for p in snapshot.spec.providers):
            raise PermissionDenied("credential reference unavailable")
        try:
            status = self._backend.check(self.authority.user_id, CredentialRef(credential_id=cid))
            return CredentialCheck(credential_id=cid, availability=status)
        except Exception:
            return CredentialCheck(credential_id=cid, availability="UNAVAILABLE")

    def prepare(self, request):
        if isinstance(self._backend, DisabledCredentialBackend):
            raise ValueError("protected credential operations disabled in local model configuration")
        snapshot = self._snapshot()
        # UUIDs generated by trusted ingress, never caller-selected staging IDs.
        draft = Plan(**request.model_dump(), request_id=uuid4(),
            replacement_id=uuid4() if request.action == "ROTATE" else None,
            provider_ids=[uuid4()], approval_sha256="0"*64)
        ids, change = _change(snapshot, self.authority, draft)
        with _connect(self._dsn) as conn:
            preview = preview_configuration(conn, self.authority, change)
        if not preview["expected_revision_matches"]:
            raise VersionConflict("credential preview stale")
        return Plan(**{**draft.model_dump(), "provider_ids": ids,
                       "approval_sha256": preview["approval_sha256"]})

    def _cleanup(self, cid):
        # Called only for a proven irreversibly revoked reference; old
        # immutable registry snapshots remain historical, not authority.
        try:
            result = self._backend.delete(self.authority.user_id, CredentialRef(credential_id=cid))
        except Exception:
            return "PENDING"
        return result if result in ("DELETED", "MISSING") else "PENDING"

    def cleanup(self, request):
        if isinstance(self._backend, DisabledCredentialBackend):
            raise ValueError("protected credential operations disabled in local model configuration")
        if request.confirmed is not True:
            raise PermissionDenied("confirmation required")
        cid = request.credential_id
        if not self._mutex.acquire(blocking=False):
            return CleanupResult(credential_id=cid, outcome="BUSY")
        try:
            if cid not in self._snapshot().spec.revoked_credentials:
                raise PermissionDenied("only retired credentials may be removed")
            return CleanupResult(credential_id=cid, outcome=self._cleanup(cid))
        finally:
            self._mutex.release()

    def receipt(self, plan):
        with _connect(self._dsn) as conn:
            receipt = configuration_receipt(conn, self.authority, plan.request_id)
        if receipt.action != "REPLACE_REGISTRY" or not hmac.compare_digest(
                receipt.approval_sha256, plan.approval_sha256):
            raise PermissionDenied("credential receipt unavailable")
        return receipt

    def apply(self, request):
        if isinstance(self._backend, DisabledCredentialBackend):
            raise ValueError("protected credential operations disabled in local model configuration")
        plan = request.plan
        if request.confirmed is not True:
            raise PermissionDenied("confirmation required")

        def result(outcome, **values):
            return ApplyResult(request_id=plan.request_id, replacement_id=plan.replacement_id,
                               outcome=outcome, **values)

        if not self._mutex.acquire(blocking=False):
            return result("BUSY")
        staged = False
        try:
            try:
                prior = self.receipt(plan)
            except PermissionDenied:
                prior = None
            if prior is not None:
                # Replay a receipt only: no re-store, cleanup or admission.
                return result("COMMITTED", receipt=prior.model_copy(update={"replayed": True}))
            if (plan.action == "ROTATE") != (request.secret is not None):
                raise ValueError("replacement secret required only for rotation")
            try:
                ids, change = _change(self._snapshot(), self.authority, plan)
                if ids != plan.provider_ids:
                    raise VersionConflict("credential targets changed")
                with _connect(self._dsn) as conn:
                    preview = preview_configuration(conn, self.authority, change)
                if not preview["expected_revision_matches"] or not hmac.compare_digest(
                        preview["approval_sha256"], plan.approval_sha256):
                    raise VersionConflict("credential preview stale")
            except VersionConflict:
                return result("STALE")
            if plan.action == "ROTATE":
                ref = CredentialRef(credential_id=plan.replacement_id)
                secret = request.secret.get_secret_value()
                try:
                    stored = self._backend.store(self.authority.user_id, ref, secret)
                    staged = stored in ("STORED", "EXISTS", "UNKNOWN")
                    if stored == "UNKNOWN":
                        return result("UNKNOWN", staged_item_may_remain=True)
                    if stored not in ("STORED", "EXISTS"):
                        return result("STORE_CONFLICT" if stored == "CONFLICT" else "STORE_UNAVAILABLE")
                    # An explicit retry of the same staged reference may
                    # proceed only with the exact existing value, never overwrite.
                    verified = self._backend.resolve(self.authority.user_id, ref)
                    if not hmac.compare_digest(verified, secret):
                        return result("STORE_CONFLICT", staged_item_may_remain=True)
                except Exception:
                    return result("UNKNOWN", staged_item_may_remain=True)
            try:
                with _connect(self._dsn) as conn:
                    committed = apply_configuration(conn, self.authority, change,
                        confirmed_sha256=plan.approval_sha256)
            except (VersionConflict, IdempotencyConflict):
                return result("STALE", staged_item_may_remain=staged)
            except Exception:
                return result("UNKNOWN", staged_item_may_remain=staged)
            return result("COMMITTED", receipt=committed, cleanup=self._cleanup(plan.credential_id))
        finally:
            self._mutex.release()
