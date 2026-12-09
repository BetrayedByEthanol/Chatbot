# P3.5-F2c — Advanced processing diagnostics

9 December 2026. **Status:** merged [#254](https://github.com/BetrayedByEthanol/Chatbot/pull/254) as `267c05f565236992c5b5c5790274c6463da5dd33`; exact tested head `f29bf32e6b94a6aad80e7ac48c3d15e62281fd77` passed [Phase 0](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/48393789409) and [Phase 1](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/48393789520). Base main `ab082ee2520c0d580442a091e237d953c0f1e435` (merged #253). [F2a](p35-f2a-developer-cli.md) · [F2b](p35-f2b-private-diagnostics.md) · [Closure ledger](p35-f2-closure.md).

## Implemented

- [Conversation](../src/persona_agent/conversation.py) records the converged standard context assembly by measured character allocation, budget, gate/empty/truncation/replacement decision and attempt. The initial identity/dialogue/authority/temporal prefix is one measured BASE group. Only the converged preparation is reported; earlier provisional passes are not summed. Model usage and provider augmentation remain unknown. Specialized early-return contexts without a ledger are explicitly UNRECORDED, not guessed.
- [Processing diagnostics](../src/persona_agent/processing_diagnostics.py) uses a local typed observation ledger, not a second prompt store. [Memory retrieval](../src/persona_agent/memory_retrieval.py) records actual eligible bounded topical FTS ranking, source caps, result caps, complete-value budget exclusions, and actual formatting inclusion/abridgement/exclusion. Rows excluded by owner policy before ranking are not fetched again to invent explanations. Canonical recall uses existing recorded observations; other routes without ranking evidence remain unknown. Candidate selection and final prompt inclusion are separate decisions. NO_CONTENT is not proof that no memory exists.
- [Goal outcome](../src/persona_agent/goal_outcome.py), [lifecycle](../src/persona_agent/goal_lifecycle.py), and [recurring assessment](../src/persona_agent/goal_recurring_assessment.py) reuse their exact assessment/closure predicates with a scope-only read core. The inspector uses the existing graph/Goal/evidence lock order and historical fence; no synthetic execution identity or writes. Recorded MET/ACHIEVED is not effective achievement after evidence withdrawal. A current recurring MET assessment is not terminal achievement.
- [Goal autonomy](../src/persona_agent/goal_autonomy.py) records actual evaluation attempt, inference, committed acceptance/pending review or abstention, completion/failure. [Procedure runner](../src/persona_agent/procedure_agent_state.py) records actual gate, tool invocation, staged attempt result and completion; background worker records observed direct reconciliation. Existing durable owner state supplies recovery evidence; not every worker or recovery stage is instrumented. No inference added, scheduler created or authority relaxed.
- [Inspection projections](../src/persona_agent/inspection_views.py) and [subsystem diagnostics](../src/persona_agent/subsystem_inspection.py) surface bounded retained processing records and durable goal/procedure operation references. [Private affect](../src/persona_agent/private_inspection.py) correlates the last eligible acknowledged delivery, distinct from intended reaction guidance, baseline, persistent mood and tentative user estimate. Actual expressed affect remains NOT_RECORDED: delivery is not evidence of an affect label or playback. Adding an output classifier or mandatory structured output solely for inspection would change the behavioral contract; not done.
- [Migration 0118](../migrations/0118_processing_diagnostics.sql) extends the existing typed metadata envelope and collector. Existing scope/consent/audit, bounded collection, TTL and redaction remain the boundary. No raw model capture, unrestricted SQL, arbitrary exception prose or provider credentials. Metadata diagnostics are best effort; missing observations are unknown, not proof of no processing.

## Developer use

Use the existing local trusted CLI setup and scoped credentials from F2a/F2b. Enable DEBUG collection for conversation and the existing goal/procedure workers when collecting detailed observations. The same text/JSON inspection projections apply.

```bash
persona inspect context --turn TURN_UUID
persona inspect retrieval --turn TURN_UUID
persona trace --turn TURN_UUID --format json
persona inspect goal-status --goal GOAL_UUID
persona trace --operation OPERATION_UUID
persona inspect emotions --private
```

Character counts are actual measured host-side counts, not token estimates or cost. Compare attempt IDs and processing decisions; do not sum candidate rank allocations as prompt characters. Replaced blocks are historical assembly observations, not final inclusion. Models/budgets remain unavailable where the F3/F4 contracts do not exist. Private affect requires AFFECT consent; no expression inferred from the text.

## Verification

New/extended regression coverage: [processing contracts](../tests/test_p35_f2c_processing_contracts.py), [CLI actual turn trace](../tests/test_p35_f2a_developer_cli.py), [private diagnostics](../tests/test_p35_f2b_private_diagnostics.py), [one-time Goal closure](../tests/test_phase3_goals.py), [recurring assessment](../tests/test_p3_f103_recurring_metric_assessment.py), [Goal proposal worker](../tests/test_mvp03a4_goal_autonomy.py), [background Procedure](../tests/test_phase4_autonomy.py), [documentation consistency](../tests/test_documentation_consistency.py). These check owner parity, withdrawal/reassessment, selected value preservation, actual allocation totals, proposal and execution gate evidence and inspection without state mutation. Local executable validation is blocked by repository clone DNS and missing PostgreSQL/Psycopg. Exact-head CI and owner merge have now been verified; see the closure ledger. No performance threshold or deployment acceptance claimed.

## Boundaries for continuation

F2 is a bounded developer inspection surface, not exhaustive instrumentation of all runtime and owner internals. Uninstrumented specialized context/retrieval reasons, validated expressed-affect output, remaining producer/recovery observations and live multiprocess performance remain explicit residual work. F3 implements model registry/routing; F4 actual usage and budgets; F5 authorized admin actions; F6 launcher/UI and host integration; F7 target-host and consolidated acceptance. Preserve the existing isolated terminal review/injection harnesses; no new replay/reset command against persistent state. See [closure ledger](p35-f2-closure.md).
