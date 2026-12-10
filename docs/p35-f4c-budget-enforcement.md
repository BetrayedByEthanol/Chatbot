# P3.5-F4c — Priority-aware registered admission

Base: 8fa41bc0245e1c7235c93fb0c11cee60a2148d7e, F4b #259 merged; both exact-head Phase 0 and Phase 1 workflows passed.

## Contract and scope

- Both registered owner-bound runtime and synthetic probe paths reserve under the existing per-user registry/Execution lock before provider transport. The admission savepoint rolls back provisional ACTIVE rows and reservations on denial; the outer transaction records a rejected dispatch with BUDGET, priority and policy revision. No network while locked. No implicit legacy or cloud fallback.
- P0 is a guarded conversation turn, P1 is delivery/review/probe, operation priority is derived from the scoped running claim and rechecked after owner guard. P2 retains the existing selected-instance, Background and owner gates. No new scheduler or automatic preemption of an in-flight call.
- Budget rules may reserve a P0 portion of each hard cap. Total consumption must fit the hard cap; non-P0 consumption separately fits hard minus reserve. Unknown historical priority is treated as non-P0. Profile budgets reserve concurrent slots independently of quota. Existing active work is not forcibly stopped by policy edits.
- Hard token rules require an operator-attested provider input bound per profile; the full configured output cap is reserved (structured explicit cap for structured calls, probe cap for probes). This is an upper-bound contract, not verified tokenizer usage. Soft/request-only policies may use a labeled conservative character estimate; future hard token rules fail closed on unresolved estimated input. Actual reported counts replace known components, overages stay visible, and unknown reserved components are retained. Historical F4b replay fingerprints remain compatible.
- No configured revision retains prior behavior. A configured revision enforces all applicable hard rules and records soft findings, without changing privacy, model eligibility or owner authority. No default quotas or target-host physical GPU claims are made.

## Residuals

Budget denial is explicit ModelUnavailable / probe UNAVAILABLE; existing owner failure/retry behavior remains authoritative. Capacity selection still uses existing eligible-profile order. A budget denial on selected profile does not automatically retry another profile; budget-aware cross-profile fallback and explicit reset-time retry scheduling remain follow-up. Legacy unregistered calls, non-model operation quotas, deployment-global limits, physical multi-profile GPU contention, context categories, monetary rates and dedicated budget read views remain outstanding. F4d must validate integrated behavior and measured target-host responsiveness, including real contention. Real OpenAI smoke remains independently blocked.

Migration 0123 is additive except for extending the reason check; historical priority is NULL. Do not remove columns/tables containing evidence without a retention-preserving migration.

Tests: contract validation, real PostgreSQL with synthetic transport for P0 request headroom, probe/runtime contention, hard token bound and actual reconciliation. Exact-head CI pending; no E5 or Phase 3.5 closure claimed.
