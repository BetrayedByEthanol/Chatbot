# C4-R8 — Background inference reliability and recovery

Baseline: `4ef5b43287a36bdd94362dab67c8741358ad97f3` (C4-R7 merged).
Live development evidence: summary range 1–8 exhausted 3 attempts with
approximately 25.13 seconds per claimed attempt; summary watermark remained
0, while cognition committed through sequence 9. Legacy model configuration
reported summary/cognition at 25 seconds, conversation at 90 seconds.
Timeout is a strong hypothesis, not a retrospectively proven error category.

## Contract

- Managed development legacy launchers default summary and cognition to 120s
  each, retain conversation 90s and existing thinking decisions. Explicit
  environment wins. No registry policy, direct-service default, goal evaluator,
  or provider/fallback policy is changed. The owning supervisor's existing
  model-configuration read remains the source of startup settings.
- Both background inference runners request 300s P0 leases. The existing
  300s hard operation timeout, three attempts, 5s retry delay, resource pool,
  authority/recovery rules and atomic owner commits are unchanged. A longer
  lease may delay crashed-attempt reaping; 120s transport limits leave margin,
  but no transport timeout constitutes an end-to-end response guarantee.
- Gateway failures carry typed metadata; plain and structured exception
  contracts and existing structured codes remain compatible. Worker failures
  persist only an allowlisted `background_inference:` reason, never arbitrary
  exceptions or model text. The scoped operation detail and failure overview
  show exact known categories; retained retry/failure events show their own
  category separately. Historical/general errors remain NOT_RECORDED. Registry
  admission denial without typed provider evidence remains MODEL_UNAVAILABLE.
  No diagnostic collection requirement and no new raw capture.
- The managed same-UID CLI `python -m scripts.retry_failed_inference UUID VERSION --confirm`
  verifies the managed database, journal, bootstrap scope and restore guards.
  It is deliberately not exposed to browser/inspection/application credentials.
  The existing domain owner locks selection, conversation and latest job,
  checks UUID/version/current generation/Foreground/current uncommitted range,
  FAILED status, NONE/PREPARED effect and absence of checkpoint/result/task/
  Background epoch; a revoked handover summary is not eligible. It stages a
  new admission with a new operation ID, same range, and explicit operator
  source; P0 rechecks admission. Prior FAILED history and counters remain
  immutable. Duplicate/stale commands fail closed. Ordinary owner scheduling
  and terminal recovery semantics remain separate; no automatic terminal
  retry. A crash between staging and enqueue uses existing reconciliation.
- Summary retry freezes the original range even if new turns arrive; cognition
  already did so. Successful owner commit (not the CLI or provider response)
  advances the corresponding watermark. No schema migration or reset.

## Verification

CI: existing gateway, development-profile, PostgreSQL summary/cognition and
admin diagnostic suites; dashboard typecheck/build. The extended PostgreSQL
regressions inject a typed transport timeout through the actual worker paths,
exhaust retries (zero test delay), then retry the exact range through the
operator owner path; assert no premature watermark movement, preserved failure
version/reason, exact range, duplicate/stale rejection and successful commit.

Live acceptance after merge: restart managed runtime; verify both 120s timeout
bindings. In Foreground inspect failed operation and exact version; invoke the
CLI once, inspect new operation, verify completion and summary watermark 8
for the reported failed range. Review subsequent summary/cognition progression
and sanitized metadata. Only then proceed with departure/return. C4 remains
open until live acceptance; this PR does not establish model quality or latency.
