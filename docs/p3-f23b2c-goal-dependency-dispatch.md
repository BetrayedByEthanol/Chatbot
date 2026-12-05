# P3-F2.3b.2c — Dependency-aware Operation claim and dispatch

Baseline main 78d8ac09c4c79f6ee4a27095abc65108fd3dec3e; PR #195 merged with [Phase 0](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/47436102260) and [Phase 1](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/47436102133) passing. US-047, US-048, US-058, US-099.

## Scope

Reuse the existing registered Procedure AGENT gate for both Foreground and Background execution. For claim and dispatch only, resolve Task and independently bound personalized variant Goal IDs, hold Task graph/Run/Step/Task fences, then the relationship graph and sorted union of ancestry and reachable prerequisite Goal rows before the existing active-chain check. Contexts are transaction-local, not a stored permission. Apply current Goal dependency admission under the late Memory fence; do not infer authorization from a satisfied prerequisite.

Claim checks run after resource/group admission locks and before the RUNNING update. The candidate savepoint starts before its operation row lock. Every skip rolls back and releases its locks and any tentative resource reservations; blocked candidates consume no attempt, and keyset pagination continues. The existing final SQL deadline guard remains. Dispatch checks run again in the existing short pre-tool transaction, after the existing approval/Memory checks and before the final lease and Task deadline checks. The existing P2 post-preemption recheck uses the same path.

## Evidence and recovery

No new dependency gate for historical completion, reconciliation, stage-only consent or enqueue. A prerequisite change after dispatch does not retroactively erase an invocation or independently authorize another one; existing owner, result, epoch and evidence fences still apply. A denial after claim follows the existing no-invocation path and stale-claim recovery; it does not fabricate completion or a cancellation acknowledgment. No locks span tool execution. A committed gate cannot prevent a subsequent concurrent change after releasing its transaction; the controlled boundary remains the existing pre-tool admission check. No new external effects or capability, migration, scheduler, model call, formal story promotion or deployment authorization.

## Verification

Focused real PostgreSQL regressions cover root/child and dual variant bindings, late prerequisite closure and recovery, transitive reopening, a blocked older candidate with scan_limit=1, no attempt/reservation/concurrency-lock leak, reopening and source withdrawal between claim and dispatch, and historical result reconciliation when reopening occurs during invocation. P2-specific cases expire a prerequisite source after READY/ALIGN and enqueue, both before claim and after claim, without changing persona presence. Test claims are explicitly cancelled/acknowledged to release shared fixture resources. Existing P1/P2 authority/retry/lease/cancellation/claim tests remain required. Local Git DNS and PostgreSQL/psycopg unavailable; these tests have not run locally. Fresh CI and review required. Dependency-aware ALIGN-01 and Background certificate admission remain a separate increment.

## Merge checkpoint

PR #196 merged at f843f4cc2afa93396a1cf15e8ac608cd04d04261 after corrected [Phase 0](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/47463149482) and [Phase 1](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/47463149473) passed. Two initial test failures used the wrong reassessment reason string; fixed in de7dd9b. The next increment adds [ALIGN and P2 enqueue](p3-f23b3-goal-dependency-alignment.md) without changing the historical completion contract.
