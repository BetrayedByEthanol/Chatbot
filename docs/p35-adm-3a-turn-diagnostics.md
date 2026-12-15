# P3.5-ADM-3A — Conversation processing diagnostics and per-turn timelines

Baseline: `fcaccb0a77701b96babe7122a853c57294adaf1f` (merged #311).
Scope: DBG-D1–D6 and D11 in P35_ADM_Development_Plan_v1. ADM-DEC-07
controls interpretation: report observed decisions and measured timings,
never use another inference pass to explain behavior.

| Requirement | Implemented evidence |
|---|---|
| DBG-D1 | Bounded turn keyset list and chronological timeline of durable input/ready/ACK timestamps, existing correlated owner events, retained diagnostic trace IDs, dispatch admissions/finishes, exact linked tool operations and tentative interpretation signals. Correlation is not causal ordering. |
| DBG-D2 | Actual rule preflight result separate from later selected response path; existing persisted intent kinds, confidence, epistemic/proposal state and exact source references. No rule-route confidence invented. |
| DBG-D3 | Existing actual component/gate decisions with typed reasons, actual inference completion/explicit direct-path omission, selected route and observed associated operations. Missing telemetry is NOT_RECORDED, not skipped. |
| DBG-D4 | Actual selected plain, interpreted, goal-suggestion, structured cognitive-goal and proactive gateway branches, direct meaning/goal/procedure skips and context retry attempts. General multi-level depth policy UNAVAILABLE. Gateway method choice is not proof of actual provider dispatch. |
| DBG-D5 | Inline invocation/direct route, bounded tool await and deferred reply, actual linked async admission policy and range overlap; no generic passive/delayed scheduler mode invented. Passive policy UNAVAILABLE. |
| DBG-D6 | Recorded committed direct/deferred tool reply mode, actual wait result and duration, admission/follow-up state, exact response-linked dispatch IDs where available. General dependency ledger NOT_RECORDED; range overlap is not response-required work. |
| DBG-D11 | Existing owner input-to-ready/input-to-ACK/follow-up intervals; measured ingress/validation, preflight, context, invocation, commit, offer, ACK and tool schedule/await durations; recorded eligibility/claim times distinguished from total queue delay. First token NOT_MEASURED. |

## Existing ownership and deployment

Reuse `observability._read_turn_trace`, fixed inspection pagination,
`inspection_views._event_metadata` and `_diagnostic_refs`, existing
dispatch, tool and intent owner records. No new ledger, dependency
scheduler, activation gate, classifier, model optimizer, schema migration
or dependency. Diagnostic producer additions use only existing allowlisted
fields and codes, emitted best-effort through the existing injected
bounded DiagnosticSpan. No new inference, synchronous persistence,
external I/O or required domain sweep on the foreground path.

Start the existing dashboard and sign in with the scoped **inspection**
credential. Select Turn diagnostics, choose a recent turn or enter a
turn UUID. A live diagnostics row with a recorded turn ID links to that
turn. Explicit Refresh observation re-reads current durable/retained
evidence. The display is metadata-only, not a conversation replay or
an explanation of hidden model reasoning. Configuration, runtime operator
and application sessions cannot inspect these views.

Durable timeline data is available without diagnostic collection. For
additional retained observations, use the existing trusted runtime
configuration (same user and instance as the inspection target):

```sh
export PERSONA_DIAGNOSTIC_LEVEL=DEBUG
# Set existing PERSONA_DIAGNOSTIC_COLLECTION_USER_ID and
# PERSONA_DIAGNOSTIC_COLLECTION_INSTANCE_ID to the intended scope.
```

The supervisor/worker environment is startup configuration. Enabling or
changing these settings uses the existing runtime lifecycle; no new
dashboard activation control. The default INFO level can omit DEBUG
records. Collection, retention, filtering and producer drops remain
unchanged. No private diagnostic capture is enabled. Missing/expired
observations are not retroactively reconstructed.

## Producer semantics (existing typed diagnostic fields)

- Conversation DECISION with SELECTED, route, no category, measured
  duration: the actual deterministic preflight route returned by
  decide_response. A subsequent DECISION with route and no processing
  decision records the dispatched response path, which may differ for
  adjacent entity clarification. Neither alone proves inference.
- Conversation DECISION with SELECTED, category, route, and attempt:
  actual existing gateway method selected immediately before its invocation.
  INTENT = interpreted; PROACTIVE = cognitive goal suggestion; GOAL_REFLECTION
  = goal suggestion (MODEL) or structured draft (GOAL_DIALOGUE);
  OTHER_SYSTEM = plain. No new depth levels, classifier or policy.
  A fallback inside that gateway is not misrepresented as its actual route.
- Existing CONTEXT_PREPARED, CONTEXT_COMPONENT, RETRIEVAL_STAGE,
  INFERENCE_FINISHED, CONTEXT_RETRY and RESPONSE_COMMITTED are preserved.
  Additional RESPONSE_COMMITTED duration measures the existing owner
  commit call. Existing direct branches emit INFERENCE_SKIPPED after
  successful non-replayed direct reply, without inference to explain it.
  Context component omission is exactly its recorded decision (for
  example GATE_SKIPPED vs NO_CONTENT vs BUDGET_EXCLUDED); never a proof
  that an entire domain did not execute.
- TOOL DECISION, TEXT_ANALYSIS, CAPABILITY, AUTHORIZED: observed existing
  scheduling return (may reuse a prior admission), measured elapsed
  scheduling call. TOOL DECISION, TEXT_ANALYSIS, CAPABILITY, SELECTED:
  actual bounded _await_result return and measured elapsed wait,
  SUCCESS if an outcome was available, DEFERRED otherwise. The selected
  branch is not a new wait policy. The committed response mode is
  projected using exactly the existing tool owner's direct/defer response
  identities, without exposing raw model_id; reconciled initial_reply_mode
  remains distinct. Direct means a tool outcome was used by that reply,
  deferred means acceptance-sufficient reply, not completion.
  Existing application-session denial of async tool admission is unchanged.
- Application TURN_ADMITTED/TURN_VALIDATED/RESPONSE_OFFERED/
  DELIVERY_ACKNOWLEDGED now include monotonic elapsed milliseconds for
  their existing calls. Replayed observations retain REPLAYED reason;
  never interpreted as a second model invocation.
- All existing diagnostic timestamps are observation times, not
  fabricated stage-start times. Invocation duration is measured by the
  existing gateway/dispatch instrumentation; durable admission/finish
  timestamps are not transport start/first-token time. Do not sum
  overlapping stage durations or separate attempts. ACK is recorded
  delivery acknowledgment, not proof of perception or TTS playback.

## Read and privacy boundaries

- POST /api/v1/admin/turns/page: fixed 32-row keyset page with optional
  typed timestamp/UUID cursor. No arbitrary filters, actor or scope.
- GET /api/v1/admin/turns/{turn_id}/timeline: exact scoped turn read.
- GET /api/v1/admin/turns/access: small scoped access revalidation while
  displaying a snapshot (5 s browser interval, no timeline rebuild).

All three reuse the existing audited inspection READ_METADATA guard
with live-bound consent checks and session expiry recheck. HTTP adapter
rejects a changed/superseded browser handle after owner read. Existing
host/origin, no-store, same-origin and sanitized error boundaries apply.
At most four concurrent diagnostic reads per launcher. On denial,
logout, disconnect/read failure or navigation/unmount, clear the view
or prevent stale responses from publishing. No browser persistence.

The owner query fences every record by user/instance and exact turn or
explicitly linked operation. It uses existing event owner limit (32,
reported as limit reached rather than fabricated known loss), 100 stage
observations, 100 separate component/stage activation observations,
32 dispatch records, 16 intent signals, 32 cognitive range associations
and at most 256 timeline rows. Candidate ranking detail remains ADM-3B.
Pages and related owner reads can observe concurrent changes; read
started time is labeled, not an atomic historical snapshot. Order
uses actual timestamps and deterministic tie-breaker, not inferred
causation. Durations and sequence strings preserve integer precision.
Never return prompt, input/response text, intent labels, raw model
candidates, arbitrary provider/model ID, retrieval content, tool result,
event payload, exception or credential. Cognitive range overlap is
not proof a turn caused a reflection or a later response used it.
Only exact owner_result_id equality links a dispatch to a response.
A missing first token, depth selector, passive policy or dependency
observation remains NOT_MEASURED/UNAVAILABLE/NOT_RECORDED respectively.

## Validation

Tests added: actual application ingress/preflight/model/direct clock,
retained component observations, response commit and ACK, replay and
tentative rule/model confidence without extra inference; real registered
dispatch/owner response association; real trusted async tool admission
and deferred await; no collected telemetry, cursor and scope isolation,
HTTP auth/validation/origin, live revocation. Existing direct tool,
context, diagnostic collection and inspection tests remain unchanged.

```sh
pytest -q tests/test_admin_turns.py tests/test_p35_f2a_developer_cli.py \
  tests/test_admin_stream.py tests/test_admin_http_integration.py \
  tests/test_phase1_tools.py tests/test_mvp01b_model_intent.py
cd dashboard
npm test
npm run build
```

Three new frontend helper tests passed locally on Node v22.16.0, using
exact Git blobs `d44b96d789f3aacea572e0bc972a3b33b727f6da` (turns.ts)
and `42ea3114464cd31758a31659fa74ea9e60c8c02d` (turns.test.ts).
Targeted strict TypeScript 5.8.3 typecheck of those two files passed
with NodeNext module/target ES2022 and allowImportingTsExtensions.
Full repository checkout failed DNS; Psycopg and React types unavailable
locally. Full Python integration, production dashboard build, manual
browser and target-host acceptance are pending. No actual provider call
or production DB access. No independent gate closure.

Rollback: no migration. Revert additive views and producer observations;
existing collected records use unchanged typed vocabulary, expire through
existing retention and do not alter owner history. Restart launcher/
runtime deliberately after code changes. No removal of historical records.

Disposition: DBG-D1–D6/D11 implementation candidate; acceptance BLOCKED
pending exact-head CI and manual browser/host checks. General adaptive
depth/dependency/passive policy remains unimplemented by the underlying
runtime; no new behavioral architecture is approved by this diagnostic
slice. ADM-3B is next.
