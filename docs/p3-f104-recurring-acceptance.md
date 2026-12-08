# P3-F10.4 — Consolidated recurring Goal acceptance (US-057)

8 December 2026. **Technical acceptance candidate, not a phase exit or architecture amendment.** Baseline merged #234 main `b8f5db2e9e87cedd5e597564d7df5af5e860ccfa`, exact tested head `4b8f39a3727e2c1fb6116a8338243603e3fcbce1`. [Phase 0](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/47954086248), job 147099450261: **3,827 passed / 12 skipped / 1 warning**, +26 vs F10.2; no-driver 1,549 passed / 585 skipped / 1 warning. [Phase 1](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/47954086131) SUCCESS. Workflow metadata and Phase 0 logs inspected, not independently rerun. See [F10.1](p3-f101-recurring-evidence-contract.md) and [F10.3](p3-f103-recurring-metric-assessment.md).

## Original acceptance criteria and scope

Reopened canonical PPA-US-057 (Confirmed, P1, Goal / Evaluation), architecture v2.5.1 §§6.1–6.2, 22.1. No changes to the criteria:

1. Progress records identify reported versus verified outcomes and evaluation windows.
2. Recurring goals remain active across cycles until their own completion rules are met.

A confirmed user report is not an independent measurement. Advice, planning, a successful unrelated Task/Operation or an assistant-generated statement does not demonstrate real-world progress. Missing or withdrawn evidence yields UNKNOWN, not failure. Ongoing count goals have no implied series termination; approved dates constrain admission rather than establish achievement.

| Criterion | Existing executed regression evidence (merged baseline) | F10.4 candidate |
|---|---|---|
| C1: source/evidence levels and windows | [MVP06C](../tests/test_mvp06c_goal_cycles.py): scoped recurring occurrence, report/confirmation, correction, canonical windows, duplicate handling, no cross-goal roll-up, date and DST gates. [F10.3](../tests/test_p3_f103_recurring_metric_assessment.py): exact immutable closed-window snapshots, evidence pins, independently verified count zero, UNKNOWN for insufficient/ambiguous evidence, correction/review-source withdrawal, stale head, explicit supersession, open-window denial, late fence and downstream learning. | Two distinct closed assessments for a single Goal, historical correction and exact supersession while the other window remains current; advice and a planned occurrence earn no credit; a new cycle starts at zero. |
| C2: ongoing recurrence and completion | MVP06C: historical slot capacity, rollover, date-bounded admission; [Goal lifecycle](../tests/test_phase3_goals.py): known recurrence cannot become one-time; F10.3: review does not close Goal or authorize dispatch. | Two successful closed cycles do not close Goal; even separately approved one-time declaration is denied; subsequent slot remains available, no achievement closure or Operation created. |

## New integrated regression

[Two parameterized cases](../tests/test_p3_f104_recurring_acceptance.py), UTC and explicit Europe/Berlin, use F10.3 helpers and actual owner commands with exact user approvals:

- Start with a confirmed closed cycle and explicit MET review; create a distinct subsequent occurrence with its own ordinal and window. Report alone is UNKNOWN; confirmation permits explicit MET review.
- Both immutable assessments remain current. Reject one-time declaration even after two MET cycles.
- Correct the first Task outcome; first assessment becomes REQUIRES_REASSESSMENT / UNKNOWN while its historical MET is retained. Second assessment is unchanged. Review UNKNOWN with exact prior-head supersession.
- Give advice using a deterministic model fixture; current-cycle count remains zero. Create an approved slot without progress credit. Goal stays ACTIVE; no operation or terminal closure; three immutable assessment rows.

Historical timestamp placement and scoped Task clock override are synthetic, matching F10.3. No real-time multi-day trial, independent model adjudication, live device evidence or new provider verification is claimed. Candidate tests have not executed locally; CI must pass before any implementation-matrix promotion.

## Scope decisions

Retain `RecurringGoalView.independently_verified_count: Literal[0]` and the USER-only recurring adapter. No meaningful approved existing independent recurring criterion was supplied; the registered one-time text-statistics completion route is not recurring activity evidence. Do not invent a metric DSL, provider, sensor, Task conversion, or blanket verified count. A future adapter must bind an approved exact criterion, independent source identity, observation time, distinctness, scope, currentness and authorization.

Retain ongoing count recurrence and explicit pause/abandon; finite completion (e.g. consecutive successful cycles) remains unsupported, not an implicit rule. A future finite rule requires approved policy, exact closed-window evidence, lifecycle ownership, terminal approval and correction/reopening semantics. No runtime/migration or permission changes.

## Disposition

C1 has implemented core for reported/confirmed counts and exact windows; positive independent recurring measurements remain unsupported. C2 has implemented core for supported ongoing count recurrence; finite series completion remains unsupported. Recommend reassessment against the original criteria after successful candidate CI, without silently narrowing confirmed requirements or promoting unsupported metrics. US-057 remains Partial in this candidate; no classification changes. Confirmed Phase 3 13 I / 3 P / 0 M; proposed-only 0 I / 1 P / 3 M; canonical 124: 51 I / 58 P / 15 M; confirmed/mixed 48 I / 38 P / 6 M.

Outstanding: independent behavioral evaluation, representative long-history performance and target-host acceptance; Phase 2 formal exit BLOCKED (R1.4d.5a deferred, 5b/R1.5 unsatisfied); Phase 3 OPEN; no deployment approval. After green CI and reconciliation, revisit residual US-047/058 planning and semantic contribution scope and the existing independent acceptance work before Phase 4 formal exit decisions.

## Final evidence reconciliation — F12.1 (8 December 2026)

Merged #235 main `e47346e5499be5b5c8f424fda8562e36ccc65a2c`, exact tested head `82e9365fe9fed34efdd9d9904ffaf1e978bfd767`. [Phase 0](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/48005725977), job 147271351384 SUCCESS: 3,829 passed / 12 skipped / 1 warning; 1,549 no-driver passed / 586 skipped / 1 warning. Two-case full-suite delta; no separate Phase 1 run. Subsequent merged #241 Phase 0 3,939 passed. [F12.1](p3-f121-us057-reconciliation.md) now proposes US-057 implemented core on this verified scope; candidate CI/review pending. Earlier candidate annotations historical. Independent recurring measurement and finite-series policy remain unsupported; no formal phase acceptance.
