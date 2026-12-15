"""ADM-C8/C9: bounded budget edits and read projections, not admission authority."""
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, StrictBool, field_validator, model_validator

from .budget_contracts import BudgetRule, BudgetSpec, ProfileBudget, BudgetScope, BudgetMetric
from .model_registry_contracts import Contract, Workload
from .admin_model_contracts import Revision, REVISION, DIGEST

Count = Annotated[str, Field(pattern=r"^(0|[1-9][0-9]*)$")]


class RuleKey(Contract):
    scope: BudgetScope
    target_id: UUID | None = None
    workload: Workload | None = None
    metric: BudgetMetric
    window_seconds: int = Field(strict=True, ge=60, le=31*86400)

    @model_validator(mode="after")
    def valid_target(self):
        # Reuse the owner's identity validation rather than invent another
        # budget rule contract.
        BudgetRule(**self.model_dump(), hard_limit=0)
        return self

    @property
    def key(self):
        return (self.scope, self.target_id, self.workload, self.metric, self.window_seconds)


class UpsertRule(Contract):
    action: Literal["UPSERT_RULE"]
    rule: BudgetRule


class RemoveRule(Contract):
    action: Literal["REMOVE_RULE"]
    identity: RuleKey


class UpsertProfile(Contract):
    action: Literal["UPSERT_PROFILE_BUDGET"]
    profile: ProfileBudget


class RemoveProfile(Contract):
    action: Literal["REMOVE_PROFILE_BUDGET"]
    profile_id: UUID


Edit = Annotated[UpsertRule | RemoveRule | UpsertProfile | RemoveProfile,
                 Field(discriminator="action")]


class BudgetRevision(Revision):
    expected_registry_revision: str = Field(strict=True, pattern=REVISION)

    @field_validator("expected_registry_revision")
    @classmethod
    def bounded_registry(cls, value):
        if int(value) > 2**63-1:
            raise ValueError("invalid registry revision")
        return value


class EditRequest(BudgetRevision):
    edit: Edit


class EditPlan(EditRequest):
    request_id: UUID
    approval_sha256: str = Field(pattern=DIGEST)


class EditPreview(Contract):
    plan: EditPlan
    preview_binding: str = Field(pattern=DIGEST)


class EditApproval(EditPreview):
    confirmed: StrictBool


class Inventory(Contract):
    user_id: UUID
    audit_instance_id: UUID
    revision: Count
    registry_revision: Count
    spec: BudgetSpec


class WindowsRequest(BudgetRevision):
    offset: int = Field(default=0, strict=True, ge=0, le=128)


class WindowTotals(Contract):
    requests: Count
    tokens: Count
    unknown: Count
    non_p0_requests: Count
    non_p0_tokens: Count
    non_p0_unknown: Count
    active_requests: Count
    stopped_requests: Count
    input_tokens_reported: Count | None
    output_tokens_reported: Count | None
    active_input_reserved: Count | None
    active_output_reserved: Count | None
    incomplete_reported_requests: Count


class Window(Contract):
    rule: BudgetRule
    window_start: datetime
    window_end: datetime
    totals: WindowTotals
    hard_remaining: Count | None
    non_p0_remaining: Count | None
    soft_exceeded: StrictBool | None
    accounted_unknown: StrictBool


class Windows(Contract):
    audit_instance_id: UUID
    revision: Count
    registry_revision: Count
    as_of: datetime
    records: list[Window] = Field(max_length=16)
    next_offset: int | None


class ActiveProfile(Contract):
    profile_id: UUID
    configured_limit: int | None
    configured_p0_reserved_slots: int | None
    active_requests: Count
    active_non_p0: Count
    available_slots: Count | None
    non_p0_available_slots: Count | None


class UsageGroup(Contract):
    workload: str | None
    data_class: str
    source_kind: str
    admitted_attempts: Count
    succeeded: Count
    failed: Count
    active: Count
    stopped: Count
    input_known_attempts: Count
    input_tokens_reported: Count | None
    output_known_attempts: Count
    output_tokens_reported: Count | None
    cache_known_attempts: Count
    cached_input_tokens_reported: Count | None
    reasoning_known_attempts: Count
    reasoning_output_tokens_reported: Count | None
    configured_input_reserved: Count | None
    configured_input_samples: Count
    estimated_input_reserved: Count | None
    estimated_input_samples: Count
    unclassified_input_reserved: Count | None
    unclassified_input_samples: Count
    output_tokens_reserved: Count | None
    output_reserved_samples: Count
    latency_samples: Count
    latency_min_ms: Count | None
    latency_max_ms: Count | None
    latency_mean_ms: str | None = Field(pattern=r"^[0-9]+(?:\.[0-9]{1,2})?$")


class Dispatch(Contract):
    dispatch_id: UUID
    instance_id: UUID
    registry_revision: Count | None
    budget_policy_revision: Count | None
    profile_id: UUID | None
    provider_id: UUID | None
    workload: str | None
    data_class: str
    source_kind: str
    priority_class: str | None
    status: str
    reason: str
    created_at: datetime
    finished_at: datetime | None
    input_bound_kind: str | None
    input_tokens_reserved: Count | None
    output_tokens_reserved: Count | None
    input_tokens_reported: Count | None
    output_tokens_reported: Count | None
    cached_input_tokens_reported: Count | None
    reasoning_output_tokens_reported: Count | None
    invocation_duration_ms: Count | None
    soft_limit_findings: Count


class Usage(Contract):
    audit_instance_id: UUID
    as_of: datetime
    revision: Count
    registry_revision: Count
    groups: list[UsageGroup] = Field(max_length=100)
    groups_truncated: StrictBool
    active_profiles: list[ActiveProfile] = Field(max_length=128)
    active_profiles_truncated: StrictBool
    dispatches: list[Dispatch] = Field(max_length=32)
    dispatches_truncated: StrictBool
    monetary_cost: None = None
    currency: None = None
    rate_revision: None = None


def apply_edit(spec: BudgetSpec, edit: Edit) -> BudgetSpec:
    """Reconstruct the owner document from one fixed edit. No implicit cascade."""
    rules = list(spec.rules)
    profiles = list(spec.profiles)
    if isinstance(edit, UpsertRule):
        if any(r.key == edit.rule.key for r in rules):
            rules = [edit.rule if r.key == edit.rule.key else r for r in rules]
        else:
            rules.append(edit.rule)
    elif isinstance(edit, RemoveRule):
        remaining = [r for r in rules if r.key != edit.identity.key]
        if len(remaining) == len(rules):
            raise ValueError("budget rule unavailable")
        rules = remaining
    elif isinstance(edit, UpsertProfile):
        if any(p.profile_id == edit.profile.profile_id for p in profiles):
            profiles = [edit.profile if p.profile_id == edit.profile.profile_id else p for p in profiles]
        else:
            profiles.append(edit.profile)
    elif isinstance(edit, RemoveProfile):
        remaining = [p for p in profiles if p.profile_id != edit.profile_id]
        if len(remaining) == len(profiles):
            raise ValueError("profile budget unavailable")
        profiles = remaining
    else:
        raise ValueError("unsupported budget edit")
    return BudgetSpec.model_validate({"rules": rules, "profiles": profiles})
