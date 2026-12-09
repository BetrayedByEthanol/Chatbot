# P3.5-F1 — Bounded infrastructure closure

**Decision:** 9 December 2026, owner approved closing the bounded F1 infrastructure workstream and proceeding to F2. **Status:** CLOSED FOR CONTINUATION, not formal Phase 3.5 E1/E7 acceptance or deployment approval.

| Slice | Merged | Exact tested head | Verified workflows |
|---|---|---|---|
| F1a | [#250](https://github.com/BetrayedByEthanol/Chatbot/pull/250), a0832d84 | ddedfb38a58af142a84fd5029a4c3ce4b827bf7e | [Phase 0 PASS](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/48321078954), [Phase 1 PASS](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/48321078940) |
| F1b | [#251](https://github.com/BetrayedByEthanol/Chatbot/pull/251), dc351730 | 15c46dc496a923d47f02a7dff1ac1feb5390911b | [Phase 0 PASS](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/48336102384), [Phase 1 PASS](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/48336102419) |

Verified via GitHub workflow metadata; no new tests executed for this closure. No pass asserted on a different commit. [F1a](p35-f1-inspection-observability.md) and [F1b](p35-f1b-consent-collection.md) are the implementation records.

| US criterion | Closed bounded foundation | Still required before integrated acceptance |
|---|---|---|
| 145.1 | Scoped local credentials, revocation and explicit class-specific consent; server-derived scope | F2/F6 client surfaces, local trust model limitations |
| 145.2 | Durable bounded-redacted access decisions, consent provenance and maintenance, separate sensitive actions | F2 owner-specific source eligibility; F5 mutation audit; privacy/deletion/backup policy |
| 145.3 | Inactive and selected metadata inspection, withdrawal without activation or persona work | F2 regressions for expanded read views |
| 146.1 | Typed envelope, application trace and event/outbox correlation, shared collection contract | Actual context/model/owner decisions as instrumented in F2–F4 |
| 146.2 | Levels and strict metadata-only schema; explicit short-lived capture opt-in, expiry and revocation | No raw prompt capture/export enabled; owner-safe implementation if needed |
| 146.3 | Nonblocking producers, bounded collection/read/maintenance and loss accounting | F2/F6 live host integration and F7 target-host contention/overhead evidence |

The closed scope is a foundation, not a declaration that all US-145/146 criteria are fully accepted across future clients and owner paths. Keep original canonical 124-row matrix, supplemental IDs, Phase 0–6 gates, TDEV and DEC-03/07B3 decisions unchanged. Raw private capture, export, administrative mutation and remote deployment are not authorized by this decision. F2 must exercise the guarded contracts before any additional sensitive content exposure.
