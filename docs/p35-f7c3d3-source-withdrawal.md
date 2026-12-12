# F7c3d3 — Source-level withdrawal and dependency invalidation

## Scope and authority

A pending Memory erasure request is not authorization to hide a whole user turn. The prior inventory deliberately includes conservative same-slot and shared sources; none is automatically selected. A separate exact trusted local operator command `WithdrawMemorySource` is limited to one scoped turn linked by a Memory revision or corroborating support to the exact current retracted requested version. Requires explicit `WITHDRAW_ENTIRE_TURN`, separately attested action authorization and source/shared-evidence disposition UUIDs. These are references, not verification of external approval contents. A known other active Memory identity with a current source or support on the same turn blocks the action. Independent sources are not withdrawn. The disposition must account for unrelated statements and cross-owner dependencies that cannot be distinguished by existing turn-level lineage. If only a span or claim should be erased, do not approve whole-turn withdrawal; span-level source redaction is a different unresolved owner contract.

## Atomic boundary

Existing local PERSONA_ADMIN_* authority, exact scoped request/turn/expected historical revision and principal-bound digest. Preview repeatable read only; apply locks the pending target Memory row and existing historical revision exclusively, revalidates exact link and sharing, appends the immutable withdrawal, advances the existing historical revision once, writes event and outbox atomically. No model/tool work, scope switch or new execution authority. Replayed exact receipt has no second mutation. No automatic unblock or removal. Existing original Memory request remains pending; no raw source, owner record or historical receipt removed.

## Dependency and late-write contracts

- Existing raw and extraction SQL source policy checks the withdrawal through entity_turn_current; Memory record visibility, explicit-report/raw historical search and episode source eligibility also check the exact turn. The existing summary/cognitive/affect, dialogue, goal/task/procedure and notification lineage gates inherit the changed eligibility where they already use those predicates. Broad response/predictive fences observe the historical revision increment; exact response lineage also excludes the response's own withdrawn input.
- Direct Memory and entity evidence lookup rejects withdrawn source. Late database guards serialize new Memory record/revision/support/candidate and entity revision/relationship/evidence-link inserts with the historical revision; existing metadata-only Memory edits and retraction remain possible. Existing extraction/model/summary/cognitive owner fences continue to reject stale prepared work through source/revision checks. Historical receipt replay is not new admission. No universal database write trigger on all owners.
- Foreground response preparation refuses an explicitly withdrawn current turn, and response commit and delivery recheck it at their late historical lock boundary. Raw and broad tracked dependencies remain independently fenced. Already disclosed text cannot be recalled from recipients. Other specialized transport and untracked/legacy paths require review.
- Same-source derived eligibility may be lost even for unrelated text on the withdrawn turn. The explicit whole-turn disposition is required; no destructive cascade or automatic change to Goal/Task/Procedure status, no deletion of shared definitions. Independently authored evidence remains available subject to existing owner rules.
- Read-only planning inventory v2 lists each bounded source anchor with its conversation UUID, direct revision/support flag and existing withdrawal status. No candidate is preapproved. It still cannot certify closure or count all copies. No policy period, deletion schedule, provider action or backup handling enabled.

## Operator workflow

Use the F7c3d2 inventory to locate candidates; verify actual direct evidence, request/version, and source/shared-evidence disposition. Supply exact typed JSON with all fields, including expected_historical_revision from a fresh inventory and actual authorization/disposition references.

```sh
persona-admin source-withdrawal-preview < reviewed-source.json
persona-admin source-withdrawal-apply --confirm SHA256_FROM_PREVIEW < reviewed-source.json
persona-admin source-withdrawal-receipt --request REQUEST_UUID
```

No default source or auto-apply. Re-preview after a revision conflict. The source tombstone must survive restores and migration rollback; restore-time replay and physical erasure are not implemented. Future work must close every owner-specific late-write/delivery path, audit and external-copy handling and approve actual retention/erasure contracts before deletion. This is eligibility withdrawal, not erasure certification.


## Validation

One driver-free exact-command contract test passed in an isolated local copy of the retrieved contract/test source and existing Contract base. Added real PostgreSQL regressions cover exact request and direct support provenance, scope and principal isolation, stale revisions, shared-active-Memory denial, immutable receipt replay and outbox, pending current-turn denial, exact raw/response/workflow and extraction eligibility, independent source preservation, late direct Memory/support writes, inventory v2, CLI receipt, and stale prepared Summary/Cognition work. Existing expanded SQL/Python raw predicate parity regression remains mandatory. The local runtime lacks PostgreSQL/Psycopg and a full repository checkout; no integration/GUI tests executed locally. New exact-head CI required. Source withdrawal mutation is headless through the explicit trusted CLI; native Retention continues to expose the read-only planning inventory v2. No deployment approval or withdrawal applied.


### CI follow-up: fixture queue isolation

Phase 0 run 48992747533 (job 150690825192) at `bc356562717a7ea6f985e518a45f8688db5d693c`: 4367 passed, 9 failed, 16 skipped. All new withdrawal regressions passed; the failures are in downstream Background preparation/claim tests. Phase 1 run 48992747532 passed. The stale Summary/Cognition fixture cleanup released its claim using fail_operation with zero delay, leaving a globally claimable RETRY_WAIT job. Downstream failures show unrelated jobs being claimed and the intended handover waiting. Fix the fixture by using P0's scoped cancellation after worker failure, and assert terminal status and released reservations/locks. No production scheduler or withdrawal contract changes, and no global queue reset added to cleanup. The causal explanation is based on the job logs and actual P0 implementation; confirmation requires the corrected-head suite.
