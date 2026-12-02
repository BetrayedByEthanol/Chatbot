# P3-F1.1 — Recurring goal lifecycle budget

Baseline: main 172b94f5bc5c447d1d6b58e059275dd10573d417 after PR #179. Architecture v2.5.1 §§6.1, 21.1–21.2; US-047/057. [P3-F0 finding F01](p3-f0-implementation-gap-review.md#concrete-source-findings). Candidate implementation, not formal acceptance.

## Contract

- Keep the ordinary task lifetime limit at 64 ordinary tasks per goal, including cancelled ordinary tasks. Only owner-validated immutable recurring slots are excluded. Do not turn arbitrary tasks into recurring slots or introduce an archival/retention job.
- Continue across independently evaluated UTC cycles. Current-cycle target remains 1–12; one unresolved occurrence at a time; current slot uniqueness, source/approval, exact draft, ancestry, competing children/unmapped tasks, exclusivity, version, scoped graph and idempotency fences remain. A cancelled/current uncertain slot is not silently replaced.
- Historical slots are retained, including closed incomplete cycles. They do not consume current-cycle admission capacity. Prior corrections alter that window and any explicit dependent evidence, not automatically a separate current cycle. No missed-cycle backfill, automatic task closure, new execution authority or invented activity report.
- The bounded Task list returns current recurring slots before ordinary work, then other recurring windows newest first; ordinary order and limit remain unchanged. Exact historical cycle evidence remains available through read_recurring_goal. The Task clock uses PostgreSQL UTC, shared by planner and Task read.
- New task-bound ProcedureRun admission checks the same recurring window. An expired slot cannot start new guided work, but truthful late evidence and previously started run history remain separate; this does not silently cancel or rewrite prior runs.
- The ordinary cap, 12-slot bound, existing explicit dependencies, correction and retention policy are preserved. No schema migration. Long-term evidence retention/index performance and automatic archival are not solved by this change; query cost over very large histories requires measurement.

## Regression evidence required

[tests/test_mvp06c_goal_cycles.py](../tests/test_mvp06c_goal_cycles.py) adds a synthetic UTC clock rollover scenario via the existing Task/Goal owner APIs: approve daily goal, confirm the first occurrence with real source timestamps, create 63 more separately approved occurrences across simulated future cycles, admit the 65th with a concurrent duplicate rejected, verify bounded current-first list, old-window correction and intact evidence, and separate ordinary task admission with unmapped-work gate. It intentionally does not fabricate later activity or time-stamp future reports. On the old lifetime-count logic, the 65th proposal cannot be offered. This is a designed reproduction, not a locally executed red test.

Additional cases preserve ordinary cap including cancelled rows; new ProcedureRun is allowed in the current window but rejected after expiry; historical reporting remains possible; separately approved stale cycle draft fails. Existing 06C, P3 tasks/runs/agent operations, integrated acceptance, owner fencing and documentation consistency regressions remain required.

Local repository checkout failed GitHub DNS and local psycopg/PostgreSQL are absent. No local execution or fresh behavioral/semantic acceptance claimed. CI must validate the candidate; US-047/057 remain P. P3-F1.2 remains separate; no Phase 2 exit waiver or deployment authorization.
