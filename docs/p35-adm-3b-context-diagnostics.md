# P3.5-ADM-3B — Context composition, retrieval, model routing and asynchronous evidence

Baseline: `150173187fa49aef6d42795a44f02c0de41addcf` (merged #312).
Scope: DBG-D7–D10 (H), P35_ADM_Development_Plan_v1. ADM-DEC-07
requires actual recorded decisions, not reconstructed explanations.

| Requirement | Implemented evidence |
|---|---|
| DBG-D7 | Actual retained component inclusion/exclusion, budget reasons, attempt/trace, host character allocation and category limits. Reuse final dispatch accounting, separate schema characters, configured/estimated reservation bounds and provider-reported token counts. |
| DBG-D8 | Recorded retrieval gates, actual bounded ranks/scores/selection and later formatting decisions; one explicit consent-gated eligible current source read by recorded candidate ID. No retroactive ranking or retrieval. |
| DBG-D9 | Actual ordered admission decisions, registry and budget revision, workload, capability, data class, exact provider/profile IDs, fallback/optional enrichment decisions, denial and dispatch outcome. Exact owner result linkage, not current route plan or proof of provider receipt. |
| DBG-D10 | New bounded successful-response-linked observations for actual formatted topical sources; exact episode-to-summary-job and subjective intention-to-cognitive-producer associations, recorded response lineage, recall owner references, tool follow-up delivery and completed linked operation. Broader/raw/range associations are not proof of incorporation. |

## Ownership and UI

The selected Turn diagnostics view now offers **Read context evidence**.
The explicit read is separate from the existing timeline/periodic
authorization check; no new query is performed during inference just to
populate a dashboard. Reuse the existing `_diagnostic_refs`,
`dispatch_metadata`, owner turn trace, source policies and inspection
guard. No new ledger, dependency, migration, retrieval pipeline, model
router, optimizer, prompt capture, or execution policy.

Composition shows retained observations per trace and attempt. A selected
ranked candidate can later be excluded during formatting; a whole
assembled block can be replaced. Do not sum observations as a single
prompt. Owner-components or message-role allocations are the existing
dispatch-specific character accounting basis; schema characters are
separate. No allocation of provider tokens to semantic categories, no
token estimate obtained by dividing characters. Reservation bounds,
reported tokens and cached/reasoning subsets are distinct; unknown is
not zero. A rejected dispatch can carry a proposed allocation and profile
identity, but does not demonstrate invocation. Usage remains unavailable
where no provider report exists.

Ordered decisions are from the immutable recorded dispatch revision,
including lower preference, capability limits, optional enrichment
fallback, capacity and budget denial. No live re-planning. Profile and
provider UUIDs are intentionally shown rather than current mutable
configuration names or arbitrary legacy model IDs. The exact owner
result ID must match the selected response, and source must be TURN,
before the UI labels a dispatch response-linked. Associated tool
operation dispatches are separately identified as OPERATION. No model
calls, automatic retries or new authority.

## Recorded late evidence

After a successful actual model-method invocation and a non-replayed
response commit, the existing diagnostic span emits at most four
additional RETRIEVAL_CANDIDATE records with the exact committed response
ID, attempt and existing formatted source identity, **only** when the
final TOPIC_RECALL component survives and its formatting observation
is INCLUDED or TRUNCATED. No rank-only selection, excluded candidate,
replaced block, failed inference, stale commit or replay qualifies.
Existing diagnostic schema, codes, retention, collection levels and
best-effort loss semantics remain unchanged. No new DB work on the
response commit path. This observation establishes the source was
supplied as context for the model call associated with the successful
response commit, not that the wording depended causally on it.
Optional enrichment fallback restores the final owner context before
this observation.

A recorded EPISODE can link to its exact scoped producing summary job
and source turn if retained; mutable memory versions are not inferred
from current state. Exact existing subjective expectation/intention and
approach response-lineage IDs are exposed. A retained subjective
intention links to its exact cognitive reflection operation and evidence
turn; the lineage context anchor is labeled separately. Owner recall
observations expose only recognized typed references, not private query
keys, quotes, hashes or unrecognized JSON. Direct and deferred follow-up
owner records expose source and delivery-turn IDs: separate delivered
follow-up is not primary reply incorporation. A COMPLETED linked tool
operation is association only; its recorded update timestamp is not an
invented completion timing. Raw lineage IDs can include inherited
dependencies. Cognitive ranges already shown by ADM-3A remain association
only. Generic historical summary, reflection, passive-state or tool
content incorporation not captured by an exact owner reference or
retained observation remains NOT_RECORDED. No retrospective search,
inferred dependency, extra model call, or behavioral redesign.

## API and private boundary

- GET /api/v1/admin/turns/{turn_id}/context: metadata only; existing
  inspection guard with live-bound consent and session expiry recheck.
  Each component/retrieval page is bounded to 200 retained observations,
  dispatches to 32 per exact source, evidence to 64 and recall references
  to 16. Truncation is explicit. Current reads may observe concurrent
  changes; no historical snapshot or perfect coverage implied.
- GET /api/v1/admin/turns/{turn_id}/candidates/{record_id}: explicit
  READ_PRIVATE / MEMORY content class with existing live consent and
  late historical read fence. Caller supplies a retained exact scoped
  retrieval observation, not an arbitrary source ID. Only the current
  eligible source value/description (maximum 1000 characters) is returned;
  the candidate can be expired, retracted, disputed or otherwise withheld.
  Candidate retention expiry and owner eligibility are rechecked before
  release. Current memory version is labeled; historical excerpt,
  original prompt and raw model output are not reconstructed. No content
  on the metadata endpoint. No new consent grant or private export.
  Authorized current source text may itself contain sensitive user data.

Reuse ADM-3A's four concurrent reads, bounded DB statements, same-origin
browser boundary, audited scope, post-read browser-handle check and
periodic live reauthorization. The UI explicitly reads a candidate,
shows its current projection transiently (five seconds), and clears it
on hide, refresh, scope change, disconnect or navigation. No automatic
private refresh or browser persistence. Missing/revoked consent denies
content; a metadata-only session can continue reading its permitted
metadata. An unavailable source is not proof it never existed.

## Validation and rollback

Added pure tests for formatted/selected/replaced evidence and bound,
real PostgreSQL/HTTP tests for actual ranked retrieval, committed source
link, no extra inference or replay duplicates, current private projection,
scope/consent/expiry denial, exact async episode origin, actual ordered
fallback after disabled profile, character reconciliation and hard budget
rejection. Existing tests and safety gates unchanged.

```sh
pytest -q tests/test_admin_context_contracts.py tests/test_admin_context.py \
  tests/test_p35_f2c_processing_contracts.py tests/test_p35_f2b_private_diagnostics.py \
  tests/test_p35_f4d_integrated_accounting.py tests/test_admin_turns.py
cd dashboard
npm test
npm run build
```

Local Node v22.16.0: all three new frontend helper tests passed, with
exact Git blobs `1746ceb9ccf1391e8717ecfe2432e79c3a76ad3f`
(context_diagnostics.ts) and `e1512ed9c63f81aa961bbb5fd7231d24f221ee89`
(context_diagnostics.test.ts). Targeted strict TypeScript 5.8.3 check
of both files passed (NodeNext, ES2022, allowImportingTsExtensions, local
Node types). Full repository checkout DNS failed; Psycopg and full React
build dependencies unavailable locally. Full Python tests and dashboard
typecheck/build remain CI evidence; manual browser/host checks pending.
No production DB or actual provider calls.

Rollback: no migration. Revert additive views/observations and restart
launcher/runtime deliberately. Additional collected metadata expires
under existing retention; historical owner records are not rewritten.
No independent gate closure. Disposition: implementation candidate,
acceptance BLOCKED pending exact-head CI and browser/host acceptance.
Next ADM-4A (DBG-F1–F4, F6, F8).
