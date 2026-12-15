# ADM-5B — Memory and workflow inspection

Baseline: merged ADM-5A, `99b09116368327af57bbda975f0df7aa0a62d4cf`.
Package: DBG-E5–E9. Read-only inspection; no new state tier, scheduler,
inference, execution authority, retention policy, database migration or dependency.

## Requirement mapping

| Requirement | Implemented | Regression evidence |
|---|---|---|
| DBG-E5 | Fixed memory categories, kind/state/related-ID filters, keyset paging, source/owner eligibility and retention metadata, explicit private content | Actual memory correction/retraction, page cursor, grant withdrawal, pattern support/counter and knowledge withdrawal |
| DBG-E6 | Stored summaries, summary/cognitive job ranges and independent conversation watermarks | Actual summary and cognitive jobs and source invalidation |
| DBG-E7 | Dialogue threads, pending acts and historical resolutions | Actual dialogue pending-to-resolved transition |
| DBG-E8 | Existing goal/subgoal edges, exact parent IDs, goal outcome/assessment/alignment evidence | Actual goal/strategy selection; frontend ancestry, off-page, missing-parent and cycle tests |
| DBG-E9 | Selected strategy, template/variant version history, recorded eligibility, run/step progress and event history | Actual version-pinned run and step transition, shared-template scope and private variant isolation |

## Dashboard

Open **Memory & workflow** in the existing inspection session. Three groups
contain 27 fixed metadata views. Memory covers records (facts/preferences/
personal meanings), episodes, entities, directed relations, evidence links,
patterns, supplied knowledge, extraction/model candidates, recall and feedback.
Conversation covers conversation heads, turns, summaries, summary jobs,
cognitive jobs, dialogue threads and acts. Workflow covers goals, relationships,
evidence, strategies, selections, tasks, approved templates, variants and runs.

The browse API uses fixed owner-owned table/field/predicate specifications,
16-row keyset pages and whitelisted filters only. Null content is withheld,
not evidence of deletion or nonexistence. NOT_CHECKED means no source
qualification was performed. Stored ACTIVE, pending, selected, completed and
retention-request status are not current eligibility or erasure certification.
Candidate and recall records and entity evidence links are metadata-only.
Knowledge private content is limited to the first retained passage of the
current qualified version, not an unrestricted document reader. No locator or
historical private fallback is returned. Exact pattern inspection reuses the
existing pattern owner query with the exact ID instead of performing search.

Summary/cognitive watermarks are owner commit positions; next_sequence is
allocation, not proof of completed processing. Job status and retained range
are reported separately. Dialogue uses the existing masked current views.

Goal trees use only exact parent edges with valid depth and complete ancestry
inside the current page; off-page, missing and cyclic chains remain explicit
unresolved records. Exact goal detail uses the existing owner outcome,
assessment and alignment projections. Latest recorded strategy selection is
distinct from current source eligibility. Shared approved template metadata
is restricted to the inspected instance's persona and excludes publisher
identity, source evidence and definition text. Private variant versions stay
instance scoped. Runs show pinned vs head versions, up to 20 steps, 32 retained
step events and 16 alignment checks with truncation flags. No progress
reconstruction or authority inference.

## API and private display

Seven fixed POST endpoints under /api/v1/admin/memory-workflow:
page, private, access, goal, run, run/private, versions.
Existing inspection session, live-bound consent, audited reads, concurrency
cap, Host/Origin checks, no-store responses and post-read browser-handle
checks are reused. Metadata has no private values. Private projections use
the exact MEMORY, CONVERSATION or WORKFLOW grant and owner historical fence.
Private display is explicitly requested, up to 30 seconds, with a tighter
returned evidence expiry when available; reauthorize every five seconds.
Hide on expiry, denial, navigation, hidden tab, or evidence revision change.
No automatic content refetch or browser persistence. This is not a new
privacy classifier: authorized eligible user text may contain secrets.

## Validation

Local Node v22.16.0: all four new frontend helper tests passed.
Targeted strict TypeScript 5.8.3 check passed for the exact helper and tests
against a matching type-only PrivateStamp declaration. Exact Git blobs
`41c47872f142292fe6294860840bce37295d51ba` (memory_workflow.ts) and
`3fc7b6b89fa643a806fd4e107f190c68263f06f6` (memory_workflow.test.ts)
at `65d670b59a381326f5eb39a354d5ea43ed6bbe0a`; subsequent changes to
integration tests/docs do not alter these blobs.

Seven new actual-owner PostgreSQL/HTTP tests are committed; not run locally.
Full checkout blocked by GitHub DNS and local Psycopg/React dependencies
unavailable. No production DB or provider calls. Exact-head CI, full
dashboard build and manual browser/host checks remain acceptance gates.

```sh
pytest -q tests/test_admin_memory_workflow.py tests/test_p35_f2b_private_diagnostics.py \
  tests/test_phase2_memory.py tests/test_phase2_summaries.py \
  tests/test_phase1_dialogue.py tests/test_phase3_goals.py tests/test_phase3_runs.py \
  tests/test_mvp05d2_meta_episodic.py tests/test_mvp05d4_document_knowledge.py
cd dashboard
npm test
npm run build
```

Rollback: revert additive adapters, views, tests, exact pattern query option
and opt-in browser consent parameter. Restart dashboard launcher deliberately.
Do not modify owner history or delete records. No schema migration.
Disposition: implementation candidate, acceptance BLOCKED pending exact-head
validation. No independent gate closure. Next package: ADM-6A.
