# ADM-6A — Diagnostic configuration, logs, export and failure overview

Baseline: merged ADM-5B, `86919cfcd9067c61772f9cc18a255346985b4594`.
Scope: DBG-G1–G2, G7–G8 in the approved ADM plan.

| ID | Concrete gap / smallest change | Acceptance evidence |
|---|---|---|
| DBG-G1 | Startup-only application threshold; use existing buffer setter and synchronized readback through the existing same-UID supervisor, with epoch/revision and bounded audit | Actual buffer filtering, stale confirmation, unsupported worker, restart epoch, operator HTTP and owned socket tests |
| DBG-G2 | Existing unfiltered WebSocket and CLI tail; add exact turn/operation filters to bounded collected tail and fixed HTTP filter page | Real collection gap, filtered continuation, foreign scope, exact cursor tests |
| DBG-G7 | No explicit browser export; fresh audited metadata-only page, exact allowlisted JSON, explicit confirmation | Real access audit, scope, revoked token, no private export mode, frontend allowlist |
| DBG-G8 | No dedicated failure overview; bounded scoped actual failed/unknown operations and failed/rejected/stopped dispatches | Real terminal failure, external quarantine, budget denial, sanitized observations and timestamps |

## Operator configuration

Connect as the existing **local operator**, then Diagnostic configuration.
The only live-adjustable producer in the local supervisor is the application
buffer. Readback comes from its actual synchronized threshold, not launcher
environment or the last submitted value. TRACE, DEBUG, INFO, WARNING, ERROR
remain the fixed metadata vocabulary. Verbosity cannot enable prompts,
private text, model output or reasoning. No collector opt-in, worker restart,
new model call or persona authority. Workers are individually listed as
unsupported for live adjustment, with unknown effective thresholds; their
startup configuration is not proof of effective level. Existing startup
PERSONA_DIAGNOSTIC_LEVEL and collection-scope settings remain unchanged.

GET /api/v1/admin/runtime/diagnostics and POST
/api/v1/admin/runtime/diagnostics/action reuse the authenticated operator
boundary and same-UID control socket. The supervisor serializes the exact
epoch/revision/level change; the browser requires explicit confirmation.
Applied/no-change responses use actual readback. Stale epochs and revisions,
draining or unsupported producers are rejected; an interrupted result is
UNKNOWN, not success. No auto retry. Older/stopped/unreachable supervisors
have no readback. The journal stores previous/requested/effective threshold,
outcome, revision, time and local operator authority for the latest 32
valid commands reaching the supervisor. Truncation is explicit. Audit is
runtime-lifetime only, not a new durable owner receipt or retention policy.
Restart reloads startup configuration and resets the runtime journal.

## Filtered logs and metadata-only export

Connect an existing scoped inspection session and open Logs & failures.
POST /api/v1/admin/diagnostics/page accepts fixed minimum severity, domain,
trace/turn/operation UUID, aware since timestamp, decimal collection cursor.
Scan up to 64 retained rows before filtering. The existing CLI/tail cursor
semantics remain: scanned range = matching + filtered + unavailable collected.
An empty filtered page may have a continuation; unavailable means already
collected records lost to retention/eviction, not all producer-side loss.
No change to the live unfiltered WebSocket protocol. No unrestricted log
file, stdout, stderr, SQL or system journal access.

POST /api/v1/admin/diagnostics/export requires explicit confirmation and
the exact same query. It repeats the live scoped authorized read; the
result may differ from the displayed page. Export uses the existing
inspection READ_METADATA audit, committed before publication; this records
access, not a distinct export-purpose event or proof that a file was saved.
No private export mode, including for a private-consent holder. The
browser also projects only allowed fields before preparing a local JSON
download. No automatic download, browser persistence or server-side export
file. Correlation IDs and timestamps can themselves be sensitive. Saved
copies are outside runtime retention. No erasure claim.

Format persona-diagnostic-metadata.v1 contains metadata_only=true,
private_content_included=false, access_audit=READ_METADATA, page with
instance ID, exact filter/query, collection cursor/watermark, continuation,
filtered and unavailable counts and at most 64 records. Record fields:
collection_sequence, record_id, trace_id, recorded_at, severity, domain,
code, outcome, reason, turn_id, operation_id, duration_ms. Excludes user
identity, private source IDs/content, prompts, arbitrary payload, credentials,
raw provider errors, context and result references. Decimal strings retain
bigint precision. Export reauthorizes through the existing audited session
guard including live-bound consent; no new content/export authority.

## Failure overview

POST /api/v1/admin/diagnostics/failures uses two independent 32-row
timestamp/UUID keyset pages for current FAILED and OUTCOME_UNKNOWN operation
rows and FAILED/REJECTED/STOPPED model dispatch rows. Scope is fixed by
the inspection identity. Show owner timestamps, correlation IDs, attempt
counts and claim generation, effect class/status, error-presence flag only,
latest retained FAILED diagnostic observation (if any), and recognized
owner model reason and measured duration. An earlier diagnostic failure
does not establish terminal cause. Missing reason remains NOT_RECORDED;
unknown future reason is sanitized to UNKNOWN. OUTCOME_UNKNOWN remains
quarantined, not ordinary failure. Admission denials are not invocation
failures. No raw exception strings, worker ID, prompt or provider response.
No automatic retry, recovery, cancellation or reconciliation. Follow exact
operation logs or existing turn detail.

## Validation / rollback

```sh
pytest -q tests/test_admin_diagnostic_levels.py tests/test_admin_diagnostic_logs.py \
  tests/test_p35_f1_diagnostics.py tests/test_p35_f1b_collection.py \
  tests/test_p35_f6a_local_runtime.py tests/test_admin_runtime.py tests/test_admin_http.py
cd dashboard
npm test
npm run build
```

Local Node v22.16.0: four new frontend helper tests and three existing
stream tests passed; targeted strict TypeScript 5.8.3 passed (ES2022,
NodeNext, allowImportingTsExtensions, local Node types). Exact copied
Git blobs verified via git hash-object at `0f03689581ae40c98d0015d7a15e76b7182f6d6b`:
stream.ts `62004e6081f5451594094024644c2a9e65c62265`,
stream.test.ts `0d1dd375498dc19df45f36c3a6f8dd74efb22dfd`,
diagnostic_tools.ts `765904bcd321be7a178f536812d5aa725f8103d7`,
diagnostic_tools.test.ts `31cffd7a4b6f6f597454b98645232f95d59936b2`.
Subsequent view/docs changes do not alter these blobs.

Full checkout failed GitHub DNS and local Psycopg/React dependencies
unavailable. Python unit, actual Linux IPC, PostgreSQL/HTTP tests, full
dashboard build and manual browser/host checks remain pending exact-head
CI and acceptance. Full-collection Phase 0 shard includes new test files.
No production DB or actual provider calls.

No schema migration, dependency, collection retention, private capture,
provider logging, telemetry service or scheduler change. Revert additive
adapters/control and dashboard changes, restart supervisor deliberately
to reload startup level; never erase retained owner records or exports.
Disposition: implementation candidate, acceptance BLOCKED pending
exact-head CI/manual browser evidence. Runtime-only level audit and
metadata access audit semantics are explicit. No independent gate closure.
Next ADM-6B after validation and merge.
