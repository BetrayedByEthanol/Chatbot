"""ADM-2B: compact typed edits over the existing immutable registry.

No secret, arbitrary endpoint, caller identity, or execution authority.
One edit at a time; the existing owner validates the complete graph.
"""
from typing import Annotated, Literal
from uuid import UUID, uuid4

from pydantic import Field, StrictBool, model_validator, field_validator

from .model_registry_contracts import (
    Contract, ProviderKind, ProviderConfig, CredentialRef, ModelProfile,
    RoutingPolicy, PersonaRestriction, RegistrySpec, RegistrySnapshot,
    Workload, ModelCapability, DataClass, ModelName, LOCAL_ENDPOINTS, OPENAI_ENDPOINT,
)

REVISION = r"^(0|[1-9][0-9]{0,18})$"
DIGEST = r"^[0-9a-f]{64}$"


class Revision(Contract):
    expected_revision: str = Field(strict=True, pattern=REVISION)

    @field_validator("expected_revision")
    @classmethod
    def bounded_revision(cls, value):
        if int(value) > 2**63-2:
            raise ValueError("invalid expected revision")
        return value


class ProviderEdit(Contract):
    action: Literal["UPSERT_PROVIDER"]
    provider_id: UUID
    kind: ProviderKind
    endpoint: str = Field(max_length=128)
    enabled: StrictBool
    timeout_seconds: int = Field(strict=True, ge=1, le=300)

    @model_validator(mode="after")
    def allowed_endpoint(self):
        if (self.kind is ProviderKind.OLLAMA and self.endpoint not in LOCAL_ENDPOINTS
                or self.kind is ProviderKind.OPENAI and self.endpoint != OPENAI_ENDPOINT):
            raise ValueError("unsupported provider endpoint")
        return self


class LocalAssignment(Contract):
    action: Literal["ASSIGN_LOCAL_MODEL"]
    workload: Workload
    provider_id: UUID
    profile_id: UUID
    endpoint: Literal["http://127.0.0.1:11434","http://[::1]:11434"]
    model: ModelName
    timeout_seconds: int=Field(strict=True,ge=1,le=300)
    thinking: Literal["on","off"] | None=None
    structured: StrictBool

    @model_validator(mode="after")
    def supported_workload(self):
        if self.workload not in (Workload.CONVERSATION,Workload.SHORT_SUMMARY,Workload.LONG_SUMMARY,
                Workload.COGNITIVE_REFLECTION,Workload.GOAL_EVALUATION):
            raise ValueError("unsupported quick assignment workload")
        if self.workload is Workload.COGNITIVE_REFLECTION and not self.structured:
            raise ValueError("cognition requires reviewed structured capability")
        return self


class ProfileEdit(Contract):
    action: Literal["UPSERT_PROFILE"]
    profile: ModelProfile


class PolicyEdit(Contract):
    action: Literal["UPSERT_POLICY"]
    policy: RoutingPolicy


class RestrictionEdit(Contract):
    action: Literal["UPSERT_RESTRICTION"]
    restriction: PersonaRestriction


class RemoveProvider(Contract):
    action: Literal["REMOVE_PROVIDER"]
    provider_id: UUID


class RemoveProfile(Contract):
    action: Literal["REMOVE_PROFILE"]
    profile_id: UUID


class RemovePolicy(Contract):
    action: Literal["REMOVE_POLICY"]
    workload: Workload


class RemoveRestriction(Contract):
    action: Literal["REMOVE_RESTRICTION"]
    instance_id: UUID
    workload: Workload


Edit = Annotated[LocalAssignment | ProviderEdit | ProfileEdit | PolicyEdit | RestrictionEdit |
                 RemoveProvider | RemoveProfile | RemovePolicy | RemoveRestriction,
                 Field(discriminator="action")]


class EditRequest(Revision):
    edit: Edit


class EditPlan(EditRequest):
    request_id: UUID
    new_credential_id: UUID | None
    approval_sha256: str = Field(pattern=DIGEST)


class EditPreview(Contract):
    plan: EditPlan
    preview_binding: str = Field(pattern=DIGEST)


class EditApproval(EditPreview):
    confirmed: StrictBool


class ScopeRow(Contract):
    instance_id: UUID
    persona_id: UUID
    version: str
    mode: Literal["FOREGROUND", "BACKGROUND", "INACTIVE"]


class Inventory(Contract):
    user_id: UUID
    audit_instance_id: UUID
    revision: str
    spec: RegistrySpec


class Scopes(Contract):
    records: list[ScopeRow] = Field(max_length=128)
    truncated: StrictBool
    audit_instance_id: UUID


class RouteInput(Revision):
    instance_id: UUID
    workload: Workload
    capability: ModelCapability = ModelCapability.TEXT
    data_class: DataClass = DataClass.PRIVATE
    context_chars: int = Field(strict=True, ge=1, le=1_000_000)
    output_tokens: int = Field(strict=True, ge=1, le=8192)


class ProbeInput(Revision):
    instance_id: UUID
    profile_id: UUID | None = None
    workload: Workload | None = None
    structured: StrictBool = False

    @model_validator(mode="after")
    def one_target(self):
        if (self.profile_id is None) == (self.workload is None):
            raise ValueError("select exactly one probe target")
        return self


class ProbePlan(ProbeInput):
    request_id: UUID
    reviewed_profile_ids: list[UUID] = Field(max_length=32)
    cloud_possible: StrictBool


class ProbePreview(Contract):
    plan: ProbePlan
    preview_binding: str = Field(pattern=DIGEST)


class ProbeApproval(ProbePreview):
    confirmed: StrictBool


def new_reference(snapshot: RegistrySnapshot, edit: Edit):
    if (isinstance(edit, ProviderEdit) and edit.kind is ProviderKind.OPENAI
            and not any(p.provider_id == edit.provider_id for p in snapshot.spec.providers)):
        return uuid4()
    return None


def apply_edit(snapshot: RegistrySnapshot, edit: Edit, new_credential_id: UUID | None) -> RegistrySpec:
    """Pure candidate construction. No automatic cascading or credential retirement."""
    spec = snapshot.spec
    data = spec.model_dump()
    if not isinstance(edit, ProviderEdit) and new_credential_id is not None:
        raise ValueError("unexpected credential reference")

    def upsert(name, item, key):
        rows = list(getattr(spec, name))
        matches = [i for i, row in enumerate(rows) if key(row) == key(item)]
        if matches:
            rows[matches[0]] = item
        else:
            rows.append(item)
        data[name] = tuple(rows)

    def remove(name, key, value):
        rows = tuple(row for row in getattr(spec, name) if key(row) != value)
        if len(rows) == len(getattr(spec, name)):
            raise ValueError("configuration target unavailable")
        data[name] = rows

    if isinstance(edit, ProviderEdit):
        prior = next((p for p in spec.providers if p.provider_id == edit.provider_id), None)
        if prior is not None:
            if prior.kind is not edit.kind or new_credential_id is not None:
                raise ValueError("provider kind and credential reference are immutable here")
            credential = prior.credential
        elif edit.kind is ProviderKind.OPENAI:
            if (new_credential_id is None or new_credential_id in spec.revoked_credentials
                    or any(p.credential and p.credential.credential_id == new_credential_id for p in spec.providers)):
                raise ValueError("fresh protected credential reference required")
            if edit.enabled:
                raise ValueError("create cloud provider disabled; provision credential first")
            credential = CredentialRef(credential_id=new_credential_id)
        else:
            if new_credential_id is not None:
                raise ValueError("unexpected credential reference")
            credential = None
        upsert("providers", ProviderConfig(**edit.model_dump(exclude={"action"}), credential=credential),
               lambda p: p.provider_id)
    elif isinstance(edit, LocalAssignment):
        provider=next((p for p in spec.providers if p.provider_id==edit.provider_id),None)
        if provider is None:
            if any(p.kind is ProviderKind.OLLAMA and p.endpoint==edit.endpoint for p in spec.providers):
                raise ValueError("use existing local provider")
            provider=ProviderConfig(provider_id=edit.provider_id,kind=ProviderKind.OLLAMA,
                                    endpoint=edit.endpoint,enabled=True)
            upsert("providers",provider,lambda p:p.provider_id)
        elif provider.kind is not ProviderKind.OLLAMA or provider.endpoint!=edit.endpoint or not provider.enabled:
            raise ValueError("enable matching local provider explicitly")
        prior=next((p for p in spec.profiles if p.profile_id==edit.profile_id),None)
        capabilities=(ModelCapability.TEXT,ModelCapability.STRUCTURED) if edit.structured else (ModelCapability.TEXT,)
        if prior is not None:
            policy=next((p for p in spec.policies if p.workload==edit.workload),None)
            if (prior.provider_id!=provider.provider_id or prior.allowed_workloads!=(edit.workload,)
                    or DataClass.PRIVATE not in prior.allowed_data or policy is None
                    or policy.mode.value!="FIXED" or policy.profile_ids!=(prior.profile_id,)
                    or any(prior.profile_id in p.profile_ids and p.workload!=edit.workload for p in spec.policies)):
                raise ValueError("shared or unrelated profile requires advanced editor")
            profile=ModelProfile.model_validate({**prior.model_dump(),"model":edit.model,"enabled":True,
                "capabilities":capabilities,"timeout_seconds":edit.timeout_seconds,"thinking":edit.thinking})
        else:
            profile=ModelProfile(profile_id=edit.profile_id,provider_id=provider.provider_id,
                model=edit.model,enabled=True,capabilities=capabilities,allowed_workloads=(edit.workload,),
                max_context_chars=48000,max_output_tokens=4096,
                timeout_seconds=edit.timeout_seconds,thinking=edit.thinking)
        upsert("profiles",profile,lambda p:p.profile_id)
        upsert("policies",RoutingPolicy(workload=edit.workload,mode="FIXED",
                                        profile_ids=(profile.profile_id,)),lambda p:p.workload)
    elif isinstance(edit, ProfileEdit):
        upsert("profiles", edit.profile, lambda p: p.profile_id)
    elif isinstance(edit, PolicyEdit):
        upsert("policies", edit.policy, lambda p: p.workload)
    elif isinstance(edit, RestrictionEdit):
        upsert("restrictions", edit.restriction, lambda p: (p.instance_id, p.workload))
    elif isinstance(edit, RemoveProvider):
        prior = next((p for p in spec.providers if p.provider_id == edit.provider_id), None)
        if prior is not None and prior.credential:
            cid = prior.credential.credential_id
            if cid not in spec.revoked_credentials and not any(
                    p.provider_id != prior.provider_id and p.credential == prior.credential for p in spec.providers):
                raise ValueError("retire last credential reference through credential administration first")
        remove("providers", lambda p: p.provider_id, edit.provider_id)
    elif isinstance(edit, RemoveProfile):
        remove("profiles", lambda p: p.profile_id, edit.profile_id)
    elif isinstance(edit, RemovePolicy):
        remove("policies", lambda p: p.workload, edit.workload)
    elif isinstance(edit, RemoveRestriction):
        remove("restrictions", lambda p: (p.instance_id, p.workload), (edit.instance_id, edit.workload))
    else:
        raise ValueError("unsupported edit")
    return RegistrySpec.model_validate(data)
