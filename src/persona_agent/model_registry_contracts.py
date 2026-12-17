"""F3a: immutable, bounded provider/profile/policy configuration.

Configuration is not execution permission or cloud disclosure consent.
All revision pins identify one exact immutable registry snapshot. Nothing
here accepts a raw credential, provider response, arbitrary URL or prompt.
"""
from enum import StrEnum
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator, model_serializer


class ProviderKind(StrEnum):
    OLLAMA = "OLLAMA"
    OPENAI = "OPENAI"


class Workload(StrEnum):
    CONVERSATION = "CONVERSATION"
    SHORT_SUMMARY = "SHORT_SUMMARY"
    LONG_SUMMARY = "LONG_SUMMARY"
    COGNITIVE_REFLECTION = "COGNITIVE_REFLECTION"
    MEMORY_EXTRACTION = "MEMORY_EXTRACTION"
    INTENT_ANALYSIS = "INTENT_ANALYSIS"
    EMOTION_ANALYSIS = "EMOTION_ANALYSIS"
    GOAL_EVALUATION = "GOAL_EVALUATION"
    STRATEGY_REVIEW = "STRATEGY_REVIEW"
    PROCEDURE_ADVICE = "PROCEDURE_ADVICE"
    RESEARCH = "RESEARCH"
    TOOL_SELECTION = "TOOL_SELECTION"
    TOOL_DEVELOPMENT = "TOOL_DEVELOPMENT"
    CODE_REVIEW = "CODE_REVIEW"
    EMBEDDINGS = "EMBEDDINGS"
    SEMANTIC_REVIEW = "SEMANTIC_REVIEW"


class ModelCapability(StrEnum):
    TEXT = "TEXT"
    STRUCTURED = "STRUCTURED"
    EMBEDDINGS = "EMBEDDINGS"


class DataClass(StrEnum):
    PRIVATE = "PRIVATE"
    SYNTHETIC = "SYNTHETIC"


class RoutingMode(StrEnum):
    FIXED = "FIXED"
    FALLBACK = "FALLBACK"
    ADAPTIVE = "ADAPTIVE"
    DISABLED = "DISABLED"


class RouteReason(StrEnum):
    ELIGIBLE = "ELIGIBLE"
    NO_POLICY = "NO_POLICY"
    DISABLED = "DISABLED"
    PROVIDER_DISABLED = "PROVIDER_DISABLED"
    PROFILE_DISABLED = "PROFILE_DISABLED"
    WORKLOAD_DENIED = "WORKLOAD_DENIED"
    CAPABILITY_MISSING = "CAPABILITY_MISSING"
    DATA_DENIED = "DATA_DENIED"
    PERSONA_RESTRICTED = "PERSONA_RESTRICTED"
    CONTEXT_LIMIT = "CONTEXT_LIMIT"
    OUTPUT_LIMIT = "OUTPUT_LIMIT"
    UNSUPPORTED = "UNSUPPORTED"


class Contract(BaseModel):
    model_config = ConfigDict(frozen=True,extra="forbid",hide_input_in_errors=True)


class CredentialRef(Contract):
    credential_id: UUID


# F3a deliberately supports numeric local loopback and the official
# cloud origin only. Additional deployment-local origins need an explicit
# independently trusted host allowlist, not a URL supplied by a model.
LOCAL_ENDPOINTS = frozenset(("http://127.0.0.1:11434","http://[::1]:11434"))
OPENAI_ENDPOINT = "https://api.openai.com/v1"


class ProviderConfig(Contract):
    provider_id: UUID
    kind: ProviderKind
    endpoint: str = Field(max_length=128)
    credential: CredentialRef | None = None
    enabled: bool = Field(default=True,strict=True)
    timeout_seconds: int = Field(default=25,ge=1,le=300,strict=True)

    @model_validator(mode="after")
    def endpoint_and_credentials(self):
        if self.kind is ProviderKind.OLLAMA:
            if self.endpoint not in LOCAL_ENDPOINTS or self.credential is not None:
                raise ValueError("unapproved local provider configuration")
        elif self.endpoint != OPENAI_ENDPOINT or self.credential is None:
            raise ValueError("unapproved cloud provider configuration")
        return self


ModelName=Annotated[str,Field(min_length=1,max_length=128,
                              pattern=r"^[A-Za-z0-9][A-Za-z0-9._:/-]*$")]


class ModelProfile(Contract):
    profile_id: UUID
    provider_id: UUID
    model: ModelName
    enabled: bool = Field(default=True,strict=True)
    capabilities: tuple[ModelCapability,...] = Field(min_length=1,max_length=3)
    allowed_workloads: tuple[Workload,...] = Field(min_length=1,max_length=32)
    allowed_data: tuple[DataClass,...] = Field(default=(DataClass.PRIVATE,DataClass.SYNTHETIC),
                                              min_length=1,max_length=2)
    max_context_chars: int = Field(default=12000,ge=512,le=1_000_000,strict=True)
    max_output_tokens: int = Field(default=1024,ge=1,le=8192,strict=True)
    max_response_chars: int = Field(default=12000,ge=1,le=12000,strict=True)
    # A configured limit, not a resource reservation or measured capacity.
    max_concurrent: int = Field(default=1,ge=1,le=128,strict=True)
    # Optional profile overrides. Omission retains the original provider
    # timeout and model-family default, including historical receipt hashes.
    timeout_seconds: int | None = Field(default=None,ge=1,le=300,strict=True)
    thinking: Literal["on","off"] | None = None

    @model_serializer(mode="wrap")
    def serialize_profile(self, handler):
        value=handler(self)
        for key in ("timeout_seconds","thinking"):
            if value.get(key) is None:
                value.pop(key,None)
        return value

    @model_validator(mode="after")
    def unique_lists(self):
        for values in (self.capabilities,self.allowed_workloads,self.allowed_data):
            if len(set(values))!=len(values):
                raise ValueError("duplicate model profile permission")
        if ModelCapability.STRUCTURED in self.capabilities and ModelCapability.TEXT not in self.capabilities:
            raise ValueError("structured output requires text capability")
        return self


class RoutingPolicy(Contract):
    workload: Workload
    mode: RoutingMode
    profile_ids: tuple[UUID,...] = Field(default=(),max_length=32)

    @model_validator(mode="after")
    def valid_order(self):
        n=len(self.profile_ids)
        if (len(set(self.profile_ids))!=n
            or (self.mode is RoutingMode.DISABLED and n!=0)
            or (self.mode is RoutingMode.FIXED and n!=1)
            or (self.mode in (RoutingMode.FALLBACK,RoutingMode.ADAPTIVE) and not n)):
            raise ValueError("invalid routing policy profile order")
        return self


class PersonaRestriction(Contract):
    instance_id: UUID
    workload: Workload
    # Empty means this workload is disabled for this persona.
    profile_ids: tuple[UUID,...] = Field(default=(),max_length=32)


class RegistrySpec(Contract):
    providers: tuple[ProviderConfig,...] = Field(default=(),max_length=16)
    profiles: tuple[ModelProfile,...] = Field(default=(),max_length=64)
    policies: tuple[RoutingPolicy,...] = Field(default=(),max_length=32)
    restrictions: tuple[PersonaRestriction,...] = Field(default=(),max_length=256)
    revoked_credentials: tuple[UUID,...] = Field(default=(),max_length=1024)

    @model_validator(mode="after")
    def valid_graph(self):
        providers={p.provider_id:p for p in self.providers}
        profiles={p.profile_id:p for p in self.profiles}
        policies={p.workload:p for p in self.policies}
        revoked=set(self.revoked_credentials)
        if (len(providers)!=len(self.providers) or len(profiles)!=len(self.profiles)
            or len(policies)!=len(self.policies) or len(revoked)!=len(self.revoked_credentials)
            or len({(r.instance_id,r.workload) for r in self.restrictions})!=len(self.restrictions)):
            raise ValueError("duplicate registry identity")
        for provider in self.providers:
            if provider.enabled and provider.credential and provider.credential.credential_id in revoked:
                raise ValueError("revoked credential cannot be enabled")
        for p in self.profiles:
            provider=providers.get(p.provider_id)
            if provider is None:
                raise ValueError("model profile provider missing")
            # No private cloud processing in this bounded slice. Later
            # consent and data lineage contracts must authorize it explicitly.
            if provider.kind is ProviderKind.OPENAI and p.allowed_data!=(DataClass.SYNTHETIC,):
                raise ValueError("cloud profiles are synthetic-only")
            if provider.kind is not ProviderKind.OLLAMA and p.thinking is not None:
                raise ValueError("explicit thinking is supported only for Ollama profiles")
        for policy in self.policies:
            if not set(policy.profile_ids)<=profiles.keys():
                raise ValueError("routing profile missing")
        for restriction in self.restrictions:
            policy=policies.get(restriction.workload)
            if (policy is None or len(set(restriction.profile_ids))!=len(restriction.profile_ids)
                or not set(restriction.profile_ids)<=set(policy.profile_ids)):
                raise ValueError("persona restriction may only narrow policy")
        return self


class ReplaceRegistry(Contract):
    instance_id: UUID  # explicit audit anchor; not selection authority
    request_id: UUID
    expected_revision: int = Field(ge=0,le=2**63-2,strict=True)
    spec: RegistrySpec


class RegistrySnapshot(Contract):
    user_id: UUID
    revision: int = Field(ge=0,le=2**63-1)
    spec: RegistrySpec


class RouteRequest(Contract):
    instance_id: UUID
    workload: Workload
    capability: ModelCapability = ModelCapability.TEXT
    data_class: DataClass = DataClass.PRIVATE
    context_chars: int = Field(ge=1,le=1_000_000,strict=True)
    output_tokens: int = Field(ge=1,le=8192,strict=True)


class RouteCandidate(Contract):
    profile_id: UUID
    provider_id: UUID
    reason: RouteReason


class RoutePlan(Contract):
    registry_revision: int
    workload: Workload
    mode: RoutingMode | None
    reason: RouteReason
    candidates: tuple[RouteCandidate,...] = ()

    @property
    def eligible(self):
        return tuple(c.profile_id for c in self.candidates if c.reason is RouteReason.ELIGIBLE)


def plan_route(snapshot: RegistrySnapshot,request: RouteRequest)->RoutePlan:
    """Pure eligibility, not permission to run inference or resource admission.

    FALLBACK and ADAPTIVE retain declared order; no measured quality exists
    yet. An explicit disabled or absent policy never invokes legacy fallback.
    """
    base=dict(registry_revision=snapshot.revision,workload=request.workload)
    policy=next((p for p in snapshot.spec.policies if p.workload==request.workload),None)
    if policy is None:
        return RoutePlan(**base,mode=None,reason=RouteReason.NO_POLICY)
    if policy.mode is RoutingMode.DISABLED:
        return RoutePlan(**base,mode=policy.mode,reason=RouteReason.DISABLED)
    profiles={p.profile_id:p for p in snapshot.spec.profiles}
    providers={p.provider_id:p for p in snapshot.spec.providers}
    restricted=next((r.profile_ids for r in snapshot.spec.restrictions
                     if r.instance_id==request.instance_id and r.workload==request.workload),None)
    candidates=[]
    for pid in policy.profile_ids:
        profile=profiles[pid]
        provider=providers[profile.provider_id]
        if restricted is not None and pid not in restricted:
            reason=RouteReason.PERSONA_RESTRICTED
        elif not provider.enabled or (provider.credential and
                provider.credential.credential_id in snapshot.spec.revoked_credentials):
            reason=RouteReason.PROVIDER_DISABLED
        elif not profile.enabled:
            reason=RouteReason.PROFILE_DISABLED
        elif request.workload not in profile.allowed_workloads:
            reason=RouteReason.WORKLOAD_DENIED
        elif request.capability not in profile.capabilities:
            reason=RouteReason.CAPABILITY_MISSING
        elif request.capability is ModelCapability.EMBEDDINGS or request.workload is Workload.EMBEDDINGS:
            reason=RouteReason.UNSUPPORTED
        elif request.data_class not in profile.allowed_data or (
                provider.kind is ProviderKind.OPENAI and request.data_class is not DataClass.SYNTHETIC):
            reason=RouteReason.DATA_DENIED
        elif request.context_chars>profile.max_context_chars:
            reason=RouteReason.CONTEXT_LIMIT
        elif request.output_tokens>profile.max_output_tokens:
            reason=RouteReason.OUTPUT_LIMIT
        else:
            reason=RouteReason.ELIGIBLE
        candidates.append(RouteCandidate(profile_id=pid,provider_id=provider.provider_id,reason=reason))
    first=next((c for c in candidates if c.reason is RouteReason.ELIGIBLE),None)
    return RoutePlan(**base,mode=policy.mode,
        reason=RouteReason.ELIGIBLE if first else candidates[0].reason,
        candidates=tuple(candidates))
