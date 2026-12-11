# P3.5-F6b — Functional local administration UI

Base 243b9ee20f6ffaa102e4cbee64da2b315594f857: PR #268 merged; exact-head Phase 0 48669257237 and Phase 1 48669260042 succeeded.

## Launch

Install the existing runtime with `python -m pip install -e .` on a Linux graphical session with Python Tk support (on Debian/Ubuntu, install system `python3-tk` for the interpreter that uses it). Start the existing F6a runtime separately:

```sh
persona-local doctor
persona-local start
persona-local open admin
# equivalent direct client:
persona-admin-ui
# separate conversation terminal:
persona-local open chat
```

All support the same private `PERSONA_RUNTIME_DIR`/launcher `--runtime-dir` configuration. No HTTP listener, frontend service, persistent desktop store, additional database, new scheduler or automatic database provisioning. Tk is imported only by the desktop client; the headless runtime and terminal chat do not require it. Close the window without sending stop, presence, selection, consent or any owner mutation. Explicit runtime stop is separate; start/restart remain the F6a launcher commands.

## Authorization boundaries

Three separate connections are visible, never inferred from one another:

| Authority | Configuration | Use |
|---|---|---|
| Application bearer | PERSONA_APPLICATION_TOKEN or masked prompt | Existing local application socket; selected Foreground session/generation; exact user approvals and consent |
| Scoped inspection | PERSONA_INSPECTION_DSN, PERSONA_INSPECTION_INSTANCE_ID, PERSONA_INSPECTION_TOKEN or masked credential prompt | Existing audited read-only owner projections; metadata or explicit live private consent |
| Trusted configuration | PERSONA_ADMIN_DSN, PERSONA_ADMIN_USER_ID, PERSONA_ADMIN_INSTANCE_ID, PERSONA_ADMIN_PRINCIPAL_ID | Existing F5a local operator authority, user-wide model/budget revision replacement |
| Optional trusted session issuer | PERSONA_SESSION_ISSUER_DSN, PERSONA_SESSION_ISSUER_USER_ID, PERSONA_SESSION_ISSUER_INSTANCE_ID, PERSONA_SESSION_ISSUER_PRINCIPAL_ID | Existing owner issuance/withdrawal functions only; no user actor construction |

These are trusted local OS-account configuration, not remote authentication or a shared-user desktop. Never put secrets in command arguments, code, shared logs or persisted UI settings. Operator and inspection credentials/environment are now stripped from newly spawned runtime/worker children; existing runtime provider configuration remains intact. No application, inspection or configuration credential supplies session-issuer authority. Issuer and configuration operator scopes are explicitly separate environment settings. The client can work with only the permissions it needs; missing optional configuration fails without querying another path. A newly issued inspection bearer adopted into the window still requires the separate inspection DSN.

## Functional pages

- Runtime: cached supervisor health, dependency doctor, explicit graceful/forced stop, connect and verify user and inspection credentials. Health is liveness/snapshot evidence, not proof of worker progress, physical resources or cloud provider availability.
- Inspection: fixed existing read-only views (overview/instance/doctor, conversation and trace/context/retrieval, dialogue, summaries, memory/episodes, reflections/intentions/predictions, affect and relationship, goals/strategies/evidence, tasks and procedures/runs, tools/operations/notifications, Background alignment, models/routing/usage, budgets, event/outbox metadata and collected diagnostics). Target UUID/epoch when required, bounded page and next cursor where supported. No arbitrary SQL, flags or payload query. Owner metadata uses existing F2 canonical safe serialization. A metadata record picker copies only its exact UUID; no inspection result becomes a user authority.
- User controls: application status, operational health/capability policy, goals, arbitration, goal evidence, typed task/operation/private targets. Native typed forms for CREATE_GOAL, SET_STATUS, SET_ARBITRATION, CANCEL_TASK, CANCEL_OPERATION, RESUME_OPERATION, ENABLE/DISABLE_CAPABILITY, RETRACT_MEMORY, CORRECT_MEMORY_FROM_TURN, REJECT_REFLECTION, DISMISS_AFFECT, REQUEST_MEMORY_ERASURE. Select a current user-read target to populate ID/version or enter exact values; review owner result and confirm separately. Goal priorities remain existing pairwise arbitration semantics. Explicit primary activity requires verified application scope. No generic task execution, inferred permission, mutable confidence/mood, arbitrary source evidence or unverified physical erasure.
- Consent: exact principal, role, content class, TTL (1–900 s), no export/capture; explicit confirmation, exact request retry, owner grant receipt, monotonic revocation. A grant is not a bearer.
- Configuration: explicitly load operator scope and current owner revision; model registry and budget typed spec JSON editor (advanced, not graphical policy builder). Preview and apply exact replacement, CAS, receipt and historical/current revision. No raw secret retrieval or implicit model probe; stored credential references only.
- Credentials: explicit optional trusted issuance of selected Foreground application session (current generation, existing/new conversation, bounded TTL) or inspection session (metadata or exact consent grant/principal/role/content/TTL). No export/capture grant, no automatic private authority. Newly issued bearer returned once in a masked separate dialog; explicit reveal or adopt in this window. Never included in general result serialization, logs or persistent settings; no clipboard transfer of the bearer. For confidential delivery use the existing trusted issuance channel. Exact user-wide session withdrawal by kind and UUID is separate from selecting a persona. Issuance is not idempotent in the owner contract: uncertain issuance must not be automatically repeated; an unrecovered secret cannot be retrieved and the session expires under existing rules.

UI is a functional minimal native desktop with scrollable forms and bounded metadata/detail output, not a polished visual design, graphical policy editor or remote deployment. No ASR/TTS expansion.

## Exact approvals and private disclosure

User and operator configuration clients freeze a validated canonical typed change and generated request ID before preview. Preview is compared against the exact normalized draft and its returned approval digest; operational preview now includes authenticated instance/generation like goal preview. A mismatched or known-stale preview cannot be applied from the UI. Confirmation displays the full frozen owner preview, scope, request ID, expiry/validation semantics and fingerprint in a separate scrollable dialog. Later editor changes cannot change the approved request. Approval/receipt retries use the same request ID and digest, not a newly invented approval. Failed preview clears the prior digest. Explicit local discard does not undo committed actions; receipt lookup can be performed by request UUID. Server still validates authority, expiry, version, provenance, execution constraints and owner transaction. Pending/withheld/unknown remains distinct from success.

All IO requests run off the Tk event loop with one outstanding request per window; close does not send an action and cannot guarantee an already submitted request did not commit. No automatic replay. Results are in-memory bounded views, not a durable transcript. Explicit private read calls the existing owner API with export=False, consent/source/currentness revalidated at every read. No private export/capture button, file write or result clipboard copy. Metadata UUID copying is explicit only. Clear displayed private/user results on tab change or after 30 seconds; a late result on a different tab is dropped. This is a UI hygiene policy, not a guarantee of screen-memory erasure, immediate post-disclosure revocation, prevention of OS screenshots or external recording. Current consent is rechecked on next read. Pending typed approval state stays in memory so exact receipt recovery remains possible until discarded or window closed.

## F6 scope and verification

US-159 functional UI candidate, US-151 launcher/lifecycle candidate (F6a + F6b). No additional owner schema migration. Operational preview response is additive; existing CLI and transport semantics remain. Rollback removes desktop entry point/client and restores prior supervisor environment filter/preview metadata; no database reset.

Tests: fixed form contracts, immutable exact approval, lost preview retry, malformed/mismatched/stale scope, consent confirmation, secret/error redaction, worker environment isolation, native window initialization and tab switching/late private snapshot suppression; real PostgreSQL and Unix socket integration for user goals/capability, private consent + issuance + retraction + revocation, operator model/budget replacement and receipts, explicit credential scope and withdrawal. Phase 0 now includes a required Xvfb native-window smoke step (test-only Xvfb/xauth, installed when absent), separately archived with PostgreSQL results. No test provider calls. Local checkout GitHub DNS and PostgreSQL/Psycopg unavailable, so exact-head CI/review required. No manual target-host visual/physical workload acceptance claimed.

**Explicit remaining selected-persona control gap:** existing Lifecycle owner deliberately denies persona switch for an instance-bound application actor. This UI preserves that fence; displays selected state and can issue a credential for a separately selected Foreground instance, but does not manufacture a user actor or change selection. A bounded authenticated selection contract with distinct switch/reconnect/receipt semantics (old session invalidated at commit) needs its own review before this criterion is closed. Recommend a small F6c selection/lifecycle integration increment rather than silently broaden session authority. Reproducible live restart/worker recovery, provider health and latency evidence remain F7 gates. Wider F5 residuals (retention processing, independent individual grant revocation, specialized retry/reconciliation, stable persona configuration) and F4/E5/E7/cloud-live residuals unchanged. No F6 formal closure, canonical backlog promotion or Phase 4 expansion.

### Review correction: view-specific continuation

Diagnostics uses the scoped collection `next_after` watermark (`--after`), preserves it at the current end and across page navigation for incremental refresh, and exposes an explicit local reset to reread retained history. Next page is available only while `has_more` is true. Alignment uses `next_after_task` (`--after-task`) scoped to the exact Background epoch. Timestamp-based pages retain `next_before`. No cursor is reused across a different credential, instance, view or target. Tests exercise 105-record traversal, empty/retention-gap diagnostic pages, refresh after new collection, alignment epoch isolation, and existing timestamp pagination.

### F6c continuation

The previously open selected-persona control gap is addressed by [F6c](p35-f6c-authenticated-lifecycle.md): explicit authenticated switch/departure/return and one-time generation-scoped successor handoff. This does not broaden legacy instance-bound execution authority. Formal F6/F7 acceptance remains open.
