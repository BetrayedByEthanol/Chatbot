# P3.5-F6a — Persistent local runtime and conversation client

Base 91e7823b909e64f385238a4dcd9e54b04d4b77ee: PR #267 merged; Phase 0 48659500505 and Phase 1 48659500474 succeeded.

## Scope and usage

Linux first. No additional framework, TCP listener, general command dispatcher, credential store or database bootstrap/reset. Existing application/inspection credentials and trusted provisioning remain separate. F6a is the launcher and terminal conversation slice; F6b administration UI and remaining lifecycle/health integration follow. US-151 partial, US-159 open.

From the existing provisioned database with all ordered migrations applied, install `python -m pip install -e .`. Provide `PERSONA_APPLICATION_DSN` privately in the operator environment. Do not put credentials in command arguments, shell history, source files or shared logs. Legacy mode requires `PERSONA_APPLICATION_MODEL` naming a model listed by the existing local Ollama at 127.0.0.1:11434; optional SUMMARY_MODEL, COGNITIVE_MODEL, OLLAMA_MODEL override relevant worker model names. Registry mode explicitly sets PERSONA_MODEL_ROUTING=registry, retaining owner-specific routing/permissions/budgets. No provider probe with private data, automatic cloud call or implicit fallback. Legacy custom provider URLs are rejected by this launcher because existing workers have fixed default URL; registry profiles are the existing configuration mechanism.

```sh
persona-local doctor
persona-local start
persona-local status
persona-local open chat
# close chat with /quit; runtime continues
persona-local stop
persona-local restart
# explicit crash-style stop only if needed:
persona-local stop --force
```

Set PERSONA_RUNTIME_DIR (or --runtime-dir before action) to an absolute short private directory; default under XDG_RUNTIME_DIR, otherwise per-UID /tmp directory. Existing directory must be owned and mode 0700 or stricter; reject symlinked/untrusted ancestors, allow sticky /tmp. Sockets 0600, Linux SO_PEERCRED same-UID check on both ends. Per-directory exclusive flock, retained by owned worker subprocesses, prevents overlapping replacement after supervisor crash. Do not operate multiple runtime directories against the same deployment DB inadvertently: lock is local to directory, not global database ownership. OS account is a trusted host operator boundary, not a multi-user remote security boundary. Do not share that account with untrusted users. Stop/status control socket cannot mint user actors; app socket forwards the existing authenticated envelope. One bounded request per connection; 8 simultaneous application calls max, no automatic retries or ACKs. No request-body logs.

Chat prompts for existing application bearer (or confidential PERSONA_APPLICATION_TOKEN); requires private interactive terminal, never takes credentials in argv. /status and /resume TURN_UUID allow reconnect; /ack RESPONSE_UUID explicitly confirms delivery; /presence separately confirms primary activity; /retry reuses the exact uncertain message key in the current client, no auto replay after reconnect; /forget-pending discards only the local retry key after confirmation; /quit closes client only. A displayed response is acknowledged only after user confirmation. Status/open/close do not create presence, switch or activate a persona. No client-side transcript persistence. Actual user message activity retains existing Conversation semantics.

## Worker lifecycle

Default core workers: text tool/recovery, explicit Memory extraction, Affect/Relationship, summary scheduling/inference, cognition, Background preparation, notifications. Explicit PERSONA_LOCAL_WORKERS comma-separated allowlist selects workers; procedure and goal-evaluation are opt-in, not new permission grants. All reuse existing owner loops and P0 leases; no general autonomous tool dispatcher or automatic research provider worker. Resource pools, registry and user authorization remain existing owner configuration. Legacy model overrides retain existing deployment semantics. Client bearer environment variables are removed before launching the supervisor/worker children. Worker stdout/stderr discarded by supervisor; optional existing diagnostic collection uses explicit operator-configured scope. Status process liveness is not a heartbeat/progress certificate. Bounded restart backoff, max five starts per rolling minute per role then cooldown. Worker parent-death signal + inherited lock protects local replacement; crash recovery follows existing durable leases, attempt/effect fences and reapers, not forced READY. Supervisor never signals PIDs read from disk. Only direct children are terminated/killed. Graceful stop refuses new application requests, requests cooperative worker stop, drains active application requests and waits for children; CLI bounded wait returns unavailable/draining instead of silently killing. Explicit --force uses crash-style termination, not a claim that external effects stopped. DB, Ollama and unrelated processes are never stopped. Startup failure cleanup may kill only the supervisor process it just created. No physical effect duplication claim beyond existing P0 contracts.

## Health / remaining evidence

Doctor checks DB reachability and required schema feature sentinels, not a complete migration journal/checksum; never applies migrations. Legacy provider check bounded GET /api/tags on loopback, no generation; inventory present is not inference health. Registry reports owner probe required; existing explicit synthetic probe remains separate. Startup dependencies are cached in status and clearly labelled; use doctor for new checks. Process liveness and app listening are not end-to-end health guarantees. No automatic DB provisioning, user credential issuance, presence/selection scheduling, external research execution, persistent worker log files, cross-platform GUI or service-manager install. Admin UI in F6b should use separate scoped inspection credentials and fixed owner approval flows; explicit selection controls, richer progress health and deployment/restart acceptance remain open. Existing F5 residuals (retention processing, individual grants, stable persona config, specialized retry/reconciliation) remain visible; F7 integrated/live gates unchanged.

## Validation

Tests exercise private directory/sockets, exclusive lock, same runtime after multiple client connections, cooperative drain with active work, safe display and uncertain-message idempotency, explicit ACK, configuration, real authenticated socket reconnect/persistent delivery and schema probe. Candidate CI required. Local checkout GitHub DNS and PostgreSQL/Psycopg unavailable; no actual local provider/worker workload or full supervisor crash/recovery integration claimed by these tests. No formal US-151/159/F6 acceptance.

## F6b continuation

The separate native desktop administration client is documented in [F6b](p35-f6b-local-administration-ui.md). Launch with `persona-local open admin`. Existing application-session selection restrictions remain; no formal F6 acceptance is claimed.
