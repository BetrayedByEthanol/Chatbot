"""ADM-2B trusted local model configuration adapter.

All writes use the existing LocalConfigurationAuthority, owner graph,
optimistic revision and durable configuration receipt. No new owner.
"""
import hmac
from threading import Lock
from uuid import uuid4

from .admin_configuration import (
    RegistryChange, preview_configuration, apply_configuration,
    configuration_receipt, list_configuration_scopes,
)
from .admin_model_contracts import (
    Inventory, Scopes, ScopeRow, EditPlan, ProbePlan, ProviderEdit,
    RestrictionEdit, RemoveRestriction, apply_edit, new_reference,
)
from .lifecycle import TrustedPlatformActor
from .local_admin_core import _connect
from .model_probe import probe_model, PROBE_MESSAGES, STRUCTURED_MESSAGES
from .model_registry import REGISTRY_OPERATOR, read_registry
from .model_registry_contracts import ReplaceRegistry, RouteRequest, ProviderKind, ModelCapability, DataClass, plan_route
from .runtime import PermissionDenied, VersionConflict


class RegistryAdmin:
    def __init__(self, *, dsn, authority, backend):
        self._dsn = dsn
        self.authority = authority
        self._backend = backend
        self._probe_lock = Lock()

    def _actor(self):
        return TrustedPlatformActor(user_id=self.authority.user_id, source_id=REGISTRY_OPERATOR)

    def _snapshot(self, instance_id=None):
        with _connect(self._dsn) as conn:
            return read_registry(conn, self._actor(),
                                 instance_id if instance_id is not None else self.authority.instance_id)

    def inventory(self):
        snapshot = self._snapshot()
        return Inventory(user_id=snapshot.user_id, audit_instance_id=self.authority.instance_id,
                         revision=str(snapshot.revision), spec=snapshot.spec)

    def scopes(self):
        with _connect(self._dsn) as conn:
            result = list_configuration_scopes(conn, self.authority)
        return Scopes(records=[ScopeRow(instance_id=row["instance_id"], persona_id=row["persona_id"],
                version=str(row["version"]), mode=row["mode"]) for row in result["records"]],
            truncated=result["truncated"], audit_instance_id=result["audit_instance_id"])

    def _change(self, snapshot, plan):
        if snapshot.revision != int(plan.expected_revision):
            raise VersionConflict("registry preview stale")
        edit = plan.edit
        if isinstance(edit, (RestrictionEdit, RemoveRestriction)):
            instance_id = edit.restriction.instance_id if isinstance(edit, RestrictionEdit) else edit.instance_id
            # Verify same-user scope before showing a preview, not merely
            # on owner apply. The actual owner revalidates every restriction.
            self._snapshot(instance_id)
        spec = apply_edit(snapshot, edit, plan.new_credential_id)
        return RegistryChange(action="REPLACE_REGISTRY", command=ReplaceRegistry(
            instance_id=self.authority.instance_id, request_id=plan.request_id,
            expected_revision=snapshot.revision, spec=spec))

    def prepare(self, request):
        snapshot = self._snapshot()
        draft = EditPlan(**request.model_dump(), request_id=uuid4(),
            new_credential_id=new_reference(snapshot, request.edit), approval_sha256="0"*64)
        change = self._change(snapshot, draft)
        with _connect(self._dsn) as conn:
            preview = preview_configuration(conn, self.authority, change)
        if not preview["expected_revision_matches"]:
            raise VersionConflict("registry preview stale")
        return EditPlan(**{**draft.model_dump(), "approval_sha256": preview["approval_sha256"]})

    def receipt(self, plan):
        with _connect(self._dsn) as conn:
            receipt = configuration_receipt(conn, self.authority, plan.request_id)
        if receipt.action != "REPLACE_REGISTRY" or not hmac.compare_digest(
                receipt.approval_sha256, plan.approval_sha256):
            raise PermissionDenied("registry receipt unavailable")
        return receipt

    def apply(self, approval):
        if approval.confirmed is not True:
            raise PermissionDenied("confirmation required")
        plan = approval.plan
        try:
            prior = self.receipt(plan)
        except PermissionDenied:
            prior = None
        if prior is not None:
            return prior.model_copy(update={"replayed": True})
        snapshot = self._snapshot()
        change = self._change(snapshot, plan)
        # New cloud providers are disabled. Enabling an existing cloud
        # provider requires an available current protected reference.
        # This is not a network check or cloud disclosure consent.
        if isinstance(plan.edit, ProviderEdit) and plan.edit.enabled and plan.edit.kind is ProviderKind.OPENAI:
            before = next((p for p in snapshot.spec.providers if p.provider_id == plan.edit.provider_id), None)
            if before is None:
                raise ValueError("cloud credential not provisioned")
            if not before.enabled:
                try:
                    available = self._backend.check(self.authority.user_id, before.credential) == "AVAILABLE"
                except Exception:
                    available = False
                if not available:
                    raise ValueError("protected credential unavailable")
        with _connect(self._dsn) as conn:
            return apply_configuration(conn, self.authority, change,
                                       confirmed_sha256=plan.approval_sha256)

    def route(self, request):
        snapshot = self._snapshot(request.instance_id)
        if snapshot.revision != int(request.expected_revision):
            raise VersionConflict("registry preview stale")
        return plan_route(snapshot, RouteRequest.model_validate(
            request.model_dump(exclude={"expected_revision"})))

    def prepare_probe(self, request):
        snapshot = self._snapshot(request.instance_id)
        if snapshot.revision != int(request.expected_revision):
            raise VersionConflict("registry preview stale")
        if request.profile_id is not None and not any(
                p.profile_id == request.profile_id for p in snapshot.spec.profiles):
            raise ValueError("probe profile unavailable")
        if request.profile_id is not None:
            targets = (request.profile_id,)
        else:
            messages = STRUCTURED_MESSAGES if request.structured else PROBE_MESSAGES
            targets = plan_route(snapshot, RouteRequest(instance_id=request.instance_id,
                workload=request.workload, capability=ModelCapability.STRUCTURED if request.structured else ModelCapability.TEXT,
                data_class=DataClass.SYNTHETIC, context_chars=sum(len(m.content) for m in messages),
                output_tokens=1)).eligible
        cloud_providers = {p.provider_id for p in snapshot.spec.providers if p.kind is ProviderKind.OPENAI}
        cloud_possible = any(p.profile_id in targets and p.provider_id in cloud_providers
                             for p in snapshot.spec.profiles)
        return ProbePlan(**request.model_dump(), request_id=uuid4(),
                         reviewed_profile_ids=list(targets), cloud_possible=cloud_possible)

    def run_probe(self, approval):
        if approval.confirmed is not True:
            raise PermissionDenied("confirmation required")
        if not self._probe_lock.acquire(blocking=False):
            raise VersionConflict("another synthetic probe is active")
        try:
            plan = approval.plan
            with _connect(self._dsn) as conn:
                return probe_model(conn, self._actor(), plan.instance_id,
                    profile_id=plan.profile_id, workload=plan.workload,
                    structured=plan.structured, backend=self._backend,
                    expected_revision=int(plan.expected_revision), probe_id=plan.request_id)
        finally:
            self._probe_lock.release()
