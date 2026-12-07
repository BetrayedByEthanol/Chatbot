# P3-F9.3 — Navigation boundaries and correction

Baseline merged #229 main `00e13613143571937f77f455e325490e663a8762`; corrected head `472120f7bb08c3976617fae9180d4d3f7009c084`, [Phase 0](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/47894756943) **3,759 passed / 12 skipped / 1 warning**, [Phase 1](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/47894756959) success. F9.1 N3/N4/N5; candidate US-100 implementation, not acceptance.

## Boundaries

BACK from an unresolved optional-decision boundary reviews the latest selected prefix step; BACK from all-confirmed but active run reviews the last selected step. Subsequent BACK/REPEAT/CLARIFY/explicit review recovery uses the independently versioned delivered head. SKIPPED/AWAITING_DECISION never becomes a review instruction. NEXT returns to existing branch/finish-state behavior; no auto-finish. Paused/finished/cancelled runs retain existing lifecycle rules. A plain SKIP cannot complete required, reported, AGENT or already included optional work. Existing separately approved branch decisions remain authoritative.

## Confirmed USER correction

Existing CORRECTION proposal and separate CONFIRM_CORRECTION approval support the current delivered review of a confirmed USER step, including an earlier step or last completed step in an active run. The existing guidance association's anchor column pins the exact navigation head. Recheck current source, exact head/run/step, delivered adjacent challenge, authenticated proposal and approval, and latest superseded event. Recheck at delivery and owner commit; competing navigation, step changes or withdrawn sources invalidate the challenge. No navigation change performs correction. Use the existing owner command, evidence event, graph writer lock and rollback boundary. Correction reopens the step, leaves other step records intact, invalidates the dependent optional decision by its existing prefix evidence gate and requires fresh observation. No conversational AGENT-result correction or terminal-run reopening added. Existing typed owner correction policy unchanged. No migration.

## Verification projection

`ProcedureRunStepView.independently_verified` is a boolean computed by the run owner. True requires current exact AGENT VERIFIED step event, trusted reconciled result event, scoped authorization, completed confirmed operation, matching claim-generation and result reference, nonempty fenced result, current grant/run-base/step evidence. User testimony never sets this flag. Historical VERIFIED status can remain while evidence is withdrawn and the flag becomes false. This is operation-result verification of the pinned step, not independent proof of an external real-world outcome or Task/Goal completion. No dispatch grant or operation locks are added. Read-side Memory fence follows run lock.

## Validation

Boundary, confirmed-step correction, competing delivery/approval, stale source/version, optional-choice invalidation and recovery regressions use real owner commands. Existing AGENT integration tests now assert positive verification, denial of conversational AGENT correction and revocation after Memory/step correction. No local execution or pre-fix reproduction. Full CI required. F9.4 consolidates the original US-100 criteria and integrated long-interruption evidence. Independent behavioral validation and target-host evidence remain open. No story promotion or formal phase exit.
