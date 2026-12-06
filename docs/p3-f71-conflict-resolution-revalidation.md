# P3-F7.1 — Conflict-resolution evidence revalidation

Baseline merged PR #207, main 7ebfe13. Addresses G01 in [Phase 3 reconciliation](p3-f7-phase3-reconciliation.md), US-051/058, GAP-11. Technical candidate, not formal acceptance.

## Contract

- A non-resource conflict requiring clarification suppresses ordering for its own pair even when recorded RESOLVED. A current resolved conflict does not suppress a valid preference. Reuse existing exact event, source/approval and root-origin revalidation.
- Open-head structural budget, cycle rules and history pagination remain unchanged. Ordering reads only relevant resolved non-resource heads (unique scoped pair/kind, at most three per pair). History pagination does not control effective ordering.
- Background advisory ordering and contested P0 claim share the effective predicate. Task-only preferences include exact resolved conflict heads for at most 32 distinct direct peer Goal bindings. Uncovered roots cannot justify promotion but remain eligible for ordinary FIFO. This is a conservative bounded scheduling choice.
- Preserve graph/Goal/resource/late Memory lock order, revalidation at probe and promoted claim, ordinary authorization and FIFO fallback. No new scheduler, migration, permissions, goal/task status changes or running-work preemption.
- No automatic rewriting of recorded resolutions. A fresh explicitly approved resolution can restore a still-current preference.

## Verification

PostgreSQL regressions cover three non-resource kinds, source/approval withdrawal, history limit zero, unrelated-pair advisory ordering, unchanged Goal history, fresh resolution, Goal and Task-only contested claims, withdrawal before claim or after probe, no leaked claims/reservations and ordinary remaining FIFO admission. New tests not executed locally; CI and review required.

No classification or formal acceptance changes. Phase 2 exit remains BLOCKED and Phase 3 exit OPEN. P3-F7.2 remains separate.
