# P3.5-F5a — Administrative configuration boundary

Base b34350286c0fa6b8aa3a5b31925041ac98ba8f36: F4d #261 merged, repaired exact-head Phase 0 and Phase 1 passed. US-158/161 candidate; US-157/160 remain open.

## Fixed scope

Trusted local OS/runtime operator only, not a remote endpoint or an inspection bearer elevation. A host-supplied user, audit instance and principal identify the local operator; the principal is attribution under this trust boundary, not a separately authenticated human or primary-user approval. No generic command dispatcher or model-generated authorization. Registry and budget changes have USER_WIDE impact even when audited against an inactive instance. List owned scope metadata without selection; read current configuration; preview the exact typed action and SHA-256; require the same digest at apply. Digest binds principal, user, instance, command, request and expected version. Preview is inert, owner-specific validation remains pending until apply. Existing inspection ADMIN_MUTATION denial is unchanged.

Refactor existing registry and budget owner implementations into internal transaction entry points; public provisioning APIs retain their contracts. The admin facade uses those owners, existing user lock and one short transaction for mutation, revision/event/outbox and the new receipt (0125). Replay exact action returns historical owner revision and current revision; conflicting identity, stale version and mismatched approval fail. Direct provisioning receipts cannot be retroactively labeled administrative approvals. No LLM/network or execution/lifecycle authority. Receipt records committed actions; denials return redacted errors without committed receipt, durable denied-attempt audit remains future work. Existing trusted direct provisioning entry points remain available; they are not represented as F5a approvals.

## CLI (trusted local environment, no raw keys or inspection bearer)

Set PERSONA_ADMIN_DSN, PERSONA_ADMIN_USER_ID, PERSONA_ADMIN_INSTANCE_ID and PERSONA_ADMIN_PRINCIPAL_ID in trusted process configuration. The user and audit instance are not read from untrusted command JSON.

```sh
persona-admin scopes
persona-admin show
persona-admin preview < change.json
persona-admin apply --confirm <preview-sha256> < change.json
persona-admin receipt --request <request-uuid>
```

Change envelope: {"action":"REPLACE_BUDGETS","command":<existing ReplaceBudgets JSON>} or REPLACE_REGISTRY with ReplaceRegistry. Never commit private configurations or secrets. Only opaque credential refs are supported by the registry schema. The CLI has the same local operator trust boundary as persona-model-admin; not an isolation boundary against an OS owner with the DSN.

## F5 incremental sequence

- F5a: exact trusted local configuration preview/apply/readback, scope metadata, owner-linked receipts (this PR).
- F5b: separately authenticated user goal approval source; goal create/status/priority and evidence, no fake turns or platform-as-user substitution. Current goal schema requires real conversation evidence; design a compatible provenance extension and migration before enabling direct goals.
- F5c: task/operation cancellation and safe retry, tool/permission and operational health controls; existing owner authorization, reconciliation and lifecycle fences.
- F5d: private memory/reflection/affect review and correction/invalidation requests, provenance/consent/retention, persona configuration where supported; integrated admin regression and closure. F6 UI follows F5.

US-158 partial: model/budget configuration only; US-161 partial: scopes and configuration status only. No user goal approval, private writes, stable identity edits, tool authorization, task cancellation or retries included. No F5 closure. Existing F4 residuals and E5/E7 gates remain open, including target-host evidence and cloud-live block. No local-only waiver.

Tests: exact action mismatch, principal/scope, stale and replay, direct receipt isolation, owner validation, rollback on receipt failure, concurrent replay, lifecycle unaffected, CLI and redacted errors. Exact-head CI required; no target-host or local DB result claimed. Migration additive; preserve committed receipt evidence during rollback.
