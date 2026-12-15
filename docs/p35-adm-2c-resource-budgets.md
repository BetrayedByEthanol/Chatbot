# P3.5-ADM-2C — Resource budgets, reservations and model usage

Baseline: `f43008868a14d2bd986c6a21dcbc0d99579e2eec` (merged ADM-2B, #310).
Scope: ADM-C8 (H) and ADM-C9 (M), as specified in P35_ADM_Development_Plan_v1.

| Requirement | Implementation | Evidence |
|---|---|---|
| ADM-C8 | View/edit supported budget rules and P0 reservation configuration through existing Execution/configuration owner. Complete user-wide window observations, active slots, historical reservation/actual records. | Typed edits, strict authority/approval/replay, stale budget and registry fences (including a race before commit), actual hard admission denial and P0 quota/slot headroom, reserved versus reported reconciliation, bounded windows, existing inspection privacy tests. |
| ADM-C9 | Retained per-workload/source/data-class measured invocation latency (ms, mean/min/max/sample counts), provider reports with known/missing counts, separate configured/estimated/unclassified reservation bounds; cost unavailable without a rate source. | Real PostgreSQL accounting with synthetic transports, unknown historical consumption, cross-user exclusion and sibling scope, exact frontend count tests. |

## Existing ownership and deployment

No new budget ledger, migration, provider, scheduler, reservation owner,
accounting algorithm or dependency. Existing `BudgetSpec`,
`execution_budgets.reserve_live_dispatch`, dispatch lifecycle, priority,
resource and hard-limit enforcement remain authoritative. Existing
`apply_configuration` commits the complete Execution budget revision,
owner event/outbox and durable configuration receipt. Target and slot
validation is extracted from the existing owner and reused in preview.
The existing admission-window calculation is shared with the new view;
instance-only inspection keeps its old response fields and privacy limits.

Use the existing explicitly enabled local configuration authority:

```sh
persona-admin-web --enable-credentials
```

Sign in with the separate launcher configuration credential. The new
Budgets & usage page contains Budget settings, Window accounting, and
Model usage. This is the trusted **user-wide** administrative view, not
instance inspection. Runtime operator, inspection and application/lifecycle
sessions cannot use the endpoints. No new flag or default grants.

## Configuration

Supported scopes are GLOBAL (one owning user), PROVIDER, PROFILE, WORKLOAD,
INSTANCE and OPERATION. Metrics: REQUESTS and TOKENS. Existing fixed UTC
epoch-aligned windows: 60 seconds to 31 days. Each rule has optional hard
and soft limits (at least one present), and a P0 reserve within its hard
limit. Zero is a real hard limit, not absent. Rule identity is the existing
(scope, target, workload, metric, window_seconds) key; edit the limits in
place, or explicitly remove then create to change identity. No cascade.
Profile settings expose P0 reserved slots within configured profile
concurrency and the operator-attested maximum input token demand
(nullable; no invented tokenizer bound). Operation target is an existing
UUID verified by the owner; there is no generic operation discovery or
mutation in this slice. The existing bounded persona scope picker is
reused. The actual owner validates every target against the user and
current registry. If earlier trusted configuration has multiple invalid
targets, repair the complete document through the existing trusted
configuration CLI rather than bypassing owner validation.

The dashboard uses one compact typed edit per approval (upsert/remove
rule or upsert/remove profile reservation settings), not an unrestricted
replacement. The adapter reconstructs the complete spec preserving other
rules and order. Preview pins both budget and model registry revision and
uses the existing owner approval digest; the browser HMAC binds the entire
nonsecret plan. Apply rechecks the reviewed registry revision under the
same user lock used by registry/configuration/admission and revalidates
the budget revision and targets through the existing owner transaction.
A committed exact replay returns the original receipt without a new
mutation or renewed authority. Revisions and aggregate counts are sent as
decimal strings to avoid JS precision loss (existing owner receipt
integers remain unchanged).

A budget change governs subsequent admission, not cancellation of
already admitted work. Reservation records and historical usage are not
rewritten. Removing a rule or reserve can relax admission; removing a
configured bound can deny future hard-token requests. A revision of
zero retains existing unconfigured admission behavior.

## Observation semantics

- Window accounting: complete owner-wide totals for the configured
  rule, reusing the actual admission window/query and hard/non-P0
  remaining formula. Show unknown token accounting, incomplete reports,
  active reservations in that window, soft-limit state and time bounds.
  Unknown hard-token accounting remains fail-closed. Null does not mean
  zero, and accounted tokens are not all provider-reported tokens.
- Profile occupancy: all currently ACTIVE dispatches for the user,
  including work admitted in earlier windows. Show current configured
  concurrency, P0 reserved slots, active and non-P0 counts, observed
  remaining slots. Historical profile IDs are retained when observable;
  removed profiles have no current configured limit. No claim about
  physical GPU usage, model health or authorization. Truncated groups
  never imply omitted profiles are idle.
- Usage: all retained admitted dispatches (not rejected attempts),
  grouped by workload, data class and source kind. Direct profile probes
  have null workload. Report normalized input/output tokens, cached and
  reasoning subsets, counts of known and missing samples, and min/max/
  mean measured invocation duration in milliseconds. Failed/stopped/
  active attempts retain their actual recorded status and unknowns.
  Invocation duration is not queue delay or first-token latency.
- Reservation bounds: separately sum configured input bounds, estimated
  input bounds, historical unclassified input bounds and output bounds,
  with sample counts. These cumulative admission bounds are not measured
  consumption, and completed reservation records are not active capacity.
  Show latest 32 dispatches (including rejection reasons) with exact
  registry/budget revision IDs, priority, reported/reserved counts,
  recorded soft findings and invocation time. Current model names are
  display labels only; historical IDs/revisions remain controlling.
- Monetary cost, currency and rate revision are null/unavailable. No
  approved pricing table or measured bill is present; no invented price,
  cost estimate, or zero-cost assumption. No provider requests to collect
  usage or pricing.

Every observation uses a bounded read-only repeatable-read transaction
with existing connection/statement timeouts, user scope guard and a
transaction observation timestamp. No admission lock, external I/O or
state changes. Window pages contain at most 16 rules, workload groups
at most 100, occupancy at most 128, recent dispatches at most 32, with
explicit next-page/truncation indicators. These are explicit refresh
snapshots, not a live stream or an exhaustive historical export. Each
page has its own observation time; no promise of one snapshot across
multiple pages. The UI checks the registry/budget revisions and reports
stale observations rather than merging them with other revisions.

## HTTP contracts

All are under /api/v1/admin with existing host/origin/session constraints:

- GET /budgets: current spec and both revision strings.
- POST /budgets/preview: both expected revisions + typed edit.
- POST /budgets/apply: exact bound plan + strict confirmed=true.
- POST /budgets/receipt: read historical exact owner receipt.
- POST /budgets/windows: both expected revisions, offset (0–128).
- GET /budgets/usage: measured groups, occupancy, latest dispatches.

No generic SQL, provider secrets, prompts, model output, private memory
content, raw exceptions, replay/cancel buttons, resource mutation or
automatic probe calls. The existing trusted configuration receipt recovery
remains available after session loss. Budget/read failures are sanitized.

## Validation

```sh
pytest -q tests/test_admin_budget_contracts.py tests/test_admin_budgets.py \
  tests/test_p35_f4b_budget_reservations.py tests/test_p35_f4c_budget_enforcement.py \
  tests/test_p35_f4d_integrated_accounting.py tests/test_p35_f4a_usage_accounting.py
cd dashboard
npm test
npm run build
```

Node v22.16.0 executed all three new frontend contract tests successfully
with exact Git blobs `84184ac3e20fe8758f11850e1cda5898b9e3c426`
(budgets.ts) and `2a8084f878cd784ca2a34acd9a60fdbf25c6b834`
(budgets.test.ts). No real provider requests or production database were
used. Full local checkout failed DNS; Psycopg is absent. Exact-head Python
suite, complete dashboard typecheck/build and manual browser/host checks
remain outstanding. All existing gates/tests are retained.

Rollback: no migration. Revert additive adapter/UI and restart the
launcher. Already committed budget revisions and reservation/usage
history remain; restore limits only by a new reviewed owner command.
No automatic rollback of limits, deletion of accounting, independent
gate closure or new cloud permission.

Disposition: ADM-C8/C9 implemented, acceptance blocked pending exact-head
CI and manual browser/host acceptance. Next package ADM-3A.
