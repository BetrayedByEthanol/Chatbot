# P3-F1.2a — Qualify Task outcomes before durable acceptance

Baseline main ce91bc232c530a2e22e82d547600ab1790c6aae0, PR #180. Architecture v2.5.1 §§6, 21–22, P3-F0 findings F03/F07; US-048/099 (core I), US-046/057 (later goal evaluation). P3-F1.1 technical regression: [PostgreSQL](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46788920408) and [live integration](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46788920696) passed on the merged PR head. No formal phase acceptance.

## Why split F1.2

Existing P0 completion and Procedure step reconciliation do not prove the Task's own success criterion. Furthermore, 0017 task_confirmation_prerequisites has foreign keys to both sides of task_user_confirmations. The same confirmation IDs are pinned in AGENT grants (0061) and consumed by Task, Procedure, ALIGN-01 and Goal recurring projections. Adding a terminal AGENT status without generalizing effective completion identity, correction, and downstream lineage would be incomplete or unsafe.

Proposed sequence within existing F1.2, not a new roadmap phase:

1. **F1.2a (this candidate):** one deterministic owner-qualified Task result read, with exact approved criterion and evidence pins.
2. **F1.2b:** durable Task-owner acceptance and correction; one shared completion identity abstraction for USER and AGENT evidence. Preserve original USER IDs/FKs and immutable historical approvals; design scoped migration and fail-closed legacy treatment before changing dependency contracts. An explicit Task command must recheck the complete evidence fence at its own commit; no read-result-as-authority. Reassess how new proof becomes stale, how a fresh execution is authorized, and how dependents pin replacement evidence. No implicit task completion from procedure reconciliation.
3. **F1.2c:** Goal-owner independent assessment (matched/unmet/unknown, evidence class, time window, approved outcome and criterion). Keep recurring cycles independent. Nonrecurring terminal lifecycle/retirement and reopening after correction require explicit review before introducing a new GoalStatus. Do not equate failed procedure or missing evidence with failed goal; no automatic parent achievement.

## Bounded contract

[task_outcome_contracts](../src/persona_agent/task_outcome_contracts.py) and [task_outcome](../src/persona_agent/task_outcome.py) implement an internal read-only evidence qualification. Only the dedicated trusted platform actor (task.outcome_verification.v1) may call it; scope and selected persona are rechecked in a consistent read-only PostgreSQL snapshot. No new public endpoint, operation, worker, model pass, mutation, schema migration or permission. Snapshot results are not durable and can immediately become stale.

The first supported criterion is exact text.statistics.v1 output for a bounded specified input (1–600 canonical characters) and max_words (1–20). The typed criterion renders into the existing explicitly approved Task completion_criterion. No new parser and no free-text inference; the exact text must already match the approved Task. This avoids changing old CreateTaskCommand fingerprints or adding a storage abstraction before the completion contract is reviewed. It is intentionally not a general structured criterion system or new behavior for existing free-text Tasks. The current tool operates on the pinned AGENT step instruction, not arbitrary supplied data; that exact input and approved max_words must match the Task criterion. Only a single-step registered read-only method qualifies; multistep or unrelated criteria abstain.

A positive or negative qualification requires current scoped Task plan (AGENT/OPERATION_RESULT/PLANNED), terminal COMPLETED/CONFIRMED P0 operation with exact claim result reference, reconciled stage with matching owner versions and capability, current verified step head and trusted result event, exact input, durable result row, current Memory/Procedure lineage, and the original effective prerequisite confirmation IDs. Missing legacy pins fail closed. No result or stale/unrelated evidence yields UNKNOWN; a qualified result that differs from the deterministic expected output yields MISMATCH; only exact output yields MATCHED. Reuse analyze_text outside the read transaction; no external tool, model call or second execution grant.

Proof pins include task/operation/run/step versions, selection generation, exact step event, claim generation, criterion/result digests, Memory revision and prerequisite confirmation IDs. A later write must revalidate under existing lock order and latest source policy, not merely trust those pins. No change to Task/Goal status, priority, procedure run, scheduler admission, outbox, dependency readiness, or counts. USER_CONFIRMED remains user testimony; verified AGENT output is not proof of goal attainment.

## Regression scope

Pure contracts: bounds and approval rendering, no fabricated matched result without proof, no completion/dispatch authority. PostgreSQL cases use real Task/Procedure/P0 commands: queued and unreconciled states, exact positive result, wrong input/limit, free-text criterion, wrong but nonempty tool output, current and finished run, unauthorized scope/actor, post-reconciliation Memory and step correction, transitive prerequisite correction/reconfirmation. Existing tests asserting PLANNED even after run success must remain green. All other Phase 3 and applicable P4 regressions remain required.

Local checkout still blocked by GitHub DNS; Psycopg and PostgreSQL are not installed locally. Tests are added but no local PostgreSQL run or formal acceptance is claimed. Candidate CI and independent review pending. No story promotions, Phase 2 waiver or deployment authorization.
