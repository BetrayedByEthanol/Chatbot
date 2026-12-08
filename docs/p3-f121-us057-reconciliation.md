# P3-F12.1 — US-057 recurring Goal acceptance reconciliation

8 December 2026. **Bounded technical reconciliation; proposed US-057 P → I (implemented core). Documentation-only candidate; CI/review pending. Not formal story or phase acceptance.**

## Authority and original criteria

Reopened project master backlog `persona_v2_5_1_reconciled_master_backlog.md`, PPA-US-057 (Confirmed, P1, Goal / Evaluation), and Persistent Persona Agent Architecture v2.5.1 §§6.1–6.2, 22.1. Original story: review whether the user is making progress so advice alone does not count as success. Original criteria unchanged:

1. Progress records identify reported versus verified outcomes and evaluation windows.
2. Recurring goals remain active across cycles until their own completion rules are met.

Architecture requires recurring evaluation in cycles rather than terminal achievement after one success, suitable evidence or confirmation for real user actions, parent-owned outcome criteria, and Goal-owned evaluation distinct from method evaluation. It does not prescribe a wearable, a general metric language or a finite-series completion rule.

## Verified baseline and F10 evidence

Main `8f59902ff61b1d0682511c081edcfcd5b6b71e14` (#241), identical tree `2c004746fe167720e6d9cf48dbc265a0017af90f` to final tested head `e899220d2b4f3016f96278085c97709a9c97b7f7`. F11.5 US-047 implemented core now merged. Inspected exact PR metadata, workflow conclusions, Phase 0 job logs, current owner code and existing tests.

| Increment | Exact tested head | Phase 0 (PostgreSQL / no-driver) | Phase 1 |
|---|---|---|---|
| [F10.2 #233](https://github.com/BetrayedByEthanol/Chatbot/pull/233) | `568128b3def218aeb8623070a1ec0b85cbaa8e2e` | [47946425065](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/47946425065), job 147072988581: 3,801 / 1,538 passed | [47946425021](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/47946425021) PASS |
| [F10.3 #234](https://github.com/BetrayedByEthanol/Chatbot/pull/234) | `4b8f39a3727e2c1fb6116a8338243603e3fcbce1` | [47954086248](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/47954086248), job 147099450261: 3,827 / 1,549 passed | [47954086131](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/47954086131) PASS |
| [F10.4 #235](https://github.com/BetrayedByEthanol/Chatbot/pull/235) | `82e9365fe9fed34efdd9d9904ffaf1e978bfd767` | [48005725977](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/48005725977), job 147271351384: 3,829 / 1,549 passed | No separate run reported |
| [F11.5 #241](https://github.com/BetrayedByEthanol/Chatbot/pull/241) | `e899220d2b4f3016f96278085c97709a9c97b7f7` | [48149161077](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/48149161077), job 147771256843: **3,939 / 1,628 passed** | No separate run reported |

All four final PostgreSQL suites: 12 skipped, one warning. No-driver skips 584, 585, 586, 592 respectively, one warning each. F10.4 full-suite delta +2 matches its two PostgreSQL cases; full-suite success and inspected tests support bounded behavior, not independent per-case JUnit reconciliation. F11.5 corrected the initial documentation-count failure, not runtime behavior. F11.4b Phase 0/1 PASS as recorded in F11.5. No local execution, new field observation or independently adjudicated semantic assessment.

## Criteria and owner evidence

B = bounded implemented core supported by merged technical regressions, not formal PASS.

| Criterion | Assessment | Evidence |
|---|---|---|
| C1 — reported vs verified and evaluation windows | B | [goal_cycle](../src/persona_agent/goal_cycle.py) scopes current report and confirmation evidence to canonical day/week/month windows (UTC or approved Europe/Berlin), distinct occurrence identities and source timestamps. F10.2 uniformly checks plan/report/prerequisite and original lineage currentness and late slot admission for both calendars. [goal_recurring_assessment](../src/persona_agent/goal_recurring_assessment.py) computes stable exact evidence digests, requires closed canonical window, classifies MET only on target distinct user-confirmed occurrences without ambiguous direct Goal reports; otherwise UNKNOWN. [goal_outcome](../src/persona_agent/goal_outcome.py) persists explicit owner-approved exact-window RECURRING_USER_COUNT assessment, latest-head supersession, late Memory revalidation and historical correction. Reported includes confirmed subset; independently verified stays zero and is explicitly unsupported for this USER-only metric. Registered one-time result basis remains separate. [F10.2](../tests/test_p3_f102_recurring_evidence_currentness.py), [F10.3](../tests/test_p3_f103_recurring_metric_assessment.py), [F10.4](../tests/test_p3_f104_recurring_acceptance.py). |
| C2 — recurrence remains active across cycles until own completion rules met | B for ongoing count recurrence | [goal_cycle](../src/persona_agent/goal_cycle.py) bounds per-cycle target, excludes historical slots from new capacity, waits for current evidence and respects approved dates/authority; [goal_lifecycle](../src/persona_agent/goal_lifecycle.py) rejects one-time declaration/closure for known recurring count criteria or slot history. Outcome review grants no completion/dispatch authority. [MVP06C](../tests/test_mvp06c_goal_cycles.py) lifetime rollover, exact slot/interval, historical correction and date/DST behavior; F10.4 both calendars show two closed MET cycles with ACTIVE Goal, approved one-time declaration rejected, new cycle at zero and no terminal closure. Finite series completion remains unsupported, not inferred. |

| F10.1 finding | Disposition |
|---|---|
| M1 UTC evidence currentness | Closed in covered UTC/Berlin owner paths by F10.2. Exact original attribution, distinct reports, stale plans/prerequisites and late draft checks retained. |
| M2 durable cycle assessment | Closed in covered metric path by F10.3: immutable exact-window assessment, currentness, approved supersession and downstream Strategy/Goal Learning eligibility. |
| M3 verified metric | Explicit unsupported independent recurring measurement; no fabricated verification or USER-to-AGENT conversion. Required distinction implemented, positive independent recurring evidence not implemented. |
| M4 lifecycle | Ongoing count policy implemented; no finite completion rule, no automatic achievement from deadline or one successful cycle. |
| M5 history | Bounded exact-window read and cross-cycle correction isolation verified; no aggregate trend store, event-time sensor history or long-history target-host measurement. |

F10.4 uses two successive historical cycles in UTC and Berlin with synthetic historical timestamp placement, actual PostgreSQL owner approvals, exact report/confirmation evidence and a deterministic advice fixture. An unconfirmed report remains UNKNOWN; correction affects only the older assessment; its immutable recorded MET survives but current disposition becomes UNKNOWN until renewed. New advice and a planned occurrence give zero credit. No actual physical activity, independent device evidence or real elapsed multi-day trial was performed.

## Scope decision and residuals

I means central behavior with associated test coverage, not comprehensive verification. US-057's confirmed core is implemented for supported ongoing count Goals. Neither criterion demands a positive independently measured result for every Goal or an invented finite rule. Any independently verified recurring result requires a meaningful approved criterion, distinct observation identity/time, trusted evidence, scope, currentness and separate permission. Finite-series termination requires an explicit approved rule with closed-window evidence, correction/reopening and owner terminal approval. Reduction, duration, amount, abstinence, arbitrary cadence/calendar, event-time observation and generalized history aggregation remain outside the count adapter. Natural-language generalization and independent behavioral/target-host performance remain unverified.

**Decision:** propose US-057 P → I for bounded implemented core based on already merged F10 evidence; no new tests or runtime changes needed for this evidence reconciliation. Candidate CI/review required, no formal acceptance checkbox closed. US-047 and US-100 remain I, US-058 remains P. Confirmed Phase 3 **15 I / 1 P / 0 M**, proposed-only **0 I / 1 P / 3 M**, all Phase 3 **15 I / 2 P / 3 M**, canonical 124 **53 I / 56 P / 15 M**, confirmed/mixed 92 **50 I / 36 P / 6 M**. Before candidate merge main remains 14 I / 2 P confirmed. No new authority, priority, phase, migration, workflow or deployment change.

Next proposed **F12.2 — US-058 material contribution and affected-method alignment review**, not initiated. Inspect original criteria and actual G3b/c/B15 owner paths before selecting fixes. Independent G4/G5, C07/device, A/B/Q01–Q08 and applicable D/07B3/DEC-03 remain open. R1.4d.5a deferred, 5b/R1.5 unsatisfied; formal Phase 2 exit BLOCKED and Phase 3 exit OPEN with unmet prerequisite.

## Final evidence reconciliation — F12.2 (8 December 2026)

Merged #242 `205afeea9fdc2d113b16a40cc271ba00396f4fa5`, identical tree to tested head `6ecd762dbda04862fa9cf3024454a0b6ec38289b`. [Phase 0](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/48160016391), job 147809736985 PASS: 3,939 passed / 12 skipped / 1 warning; 1,628 no-driver passed / 592 skipped / 1 warning. No separate Phase 1. US-057 I merged; confirmed Phase 3 15 I / 1 P. [F12.2](p3-f122-us058-alignment-review.md) now reviews remaining US-058, no classification change.
