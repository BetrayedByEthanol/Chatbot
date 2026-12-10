"""F4b bounded, immutable Execution budget configuration."""
from enum import StrEnum
from uuid import UUID

from pydantic import Field, model_validator

from .model_registry_contracts import Contract, Workload


class BudgetScope(StrEnum):
    GLOBAL = "GLOBAL"  # all registered requests of the owning user
    PROVIDER = "PROVIDER"
    PROFILE = "PROFILE"
    WORKLOAD = "WORKLOAD"
    INSTANCE = "INSTANCE"
    OPERATION = "OPERATION"


class BudgetMetric(StrEnum):
    REQUESTS = "REQUESTS"
    TOKENS = "TOKENS"


class BudgetRule(Contract):
    scope: BudgetScope
    target_id: UUID | None = None
    workload: Workload | None = None
    metric: BudgetMetric
    window_seconds: int = Field(ge=60, le=31*86400, strict=True)
    hard_limit: int | None = Field(default=None, ge=0, le=10**12, strict=True)
    soft_limit: int | None = Field(default=None, ge=0, le=10**12, strict=True)
    p0_reserved: int = Field(default=0, ge=0, le=10**12, strict=True)

    @model_validator(mode="after")
    def valid_rule(self):
        if self.scope is BudgetScope.GLOBAL:
            valid = self.target_id is None and self.workload is None
        elif self.scope is BudgetScope.WORKLOAD:
            valid = self.target_id is None and self.workload is not None
        else:
            valid = self.target_id is not None and self.workload is None
        if not valid:
            raise ValueError("invalid budget scope target")
        if self.hard_limit is None and self.soft_limit is None:
            raise ValueError("budget rule requires a limit")
        if (self.hard_limit is not None and self.soft_limit is not None
                and self.soft_limit > self.hard_limit):
            raise ValueError("soft limit exceeds hard limit")
        if self.p0_reserved and (self.hard_limit is None or self.p0_reserved > self.hard_limit):
            raise ValueError("P0 reserve requires sufficient hard limit")
        return self

    @property
    def key(self):
        return (self.scope, self.target_id, self.workload, self.metric, self.window_seconds)


class ProfileBudget(Contract):
    profile_id: UUID
    p0_reserved_slots: int = Field(default=0, ge=0, le=128, strict=True)
    # Operator-attested maximum input token demand for this provider/profile.
    input_token_bound: int | None = Field(default=None, gt=0, le=2**31-1, strict=True)


class BudgetSpec(Contract):
    rules: tuple[BudgetRule, ...] = Field(default=(), max_length=128)
    profiles: tuple[ProfileBudget, ...] = Field(default=(), max_length=128)

    @model_validator(mode="after")
    def unique_rules(self):
        if len({r.key for r in self.rules}) != len(self.rules):
            raise ValueError("duplicate budget rule")
        if len({p.profile_id for p in self.profiles}) != len(self.profiles):
            raise ValueError("duplicate profile budget")
        return self


class ReplaceBudgets(Contract):
    instance_id: UUID
    request_id: UUID
    expected_revision: int = Field(ge=0, le=2**63-2, strict=True)
    spec: BudgetSpec


class BudgetSnapshot(Contract):
    user_id: UUID
    revision: int = Field(ge=0, strict=True)
    spec: BudgetSpec


class TokenReservation(Contract):
    # Host-supplied conservative bounds, NOT measured tokens.
    input_tokens: int = Field(gt=0, le=2**31-1, strict=True)
    output_tokens: int = Field(gt=0, le=2**31-1, strict=True)


class BudgetUnavailable(Exception):
    """The candidate must not be sent; transaction must roll back."""
