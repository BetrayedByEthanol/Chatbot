# P3.5-F7b — OpenAI verification or explicit local-only acceptance

**Status: executable candidate; cloud-live BLOCKED; operator decision outstanding; formal exit OPEN.** Reviewed base `4a2a994647e58e65863a7083f5d8a7b0594cb777`. PR #272 merged; [Phase 0 run 48761831986](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/48761831986) and [Phase 1 run 48761831954](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/48761831954) passed. This is separate from target-host measurements and the F7c owner residuals. See [F3c cloud runbook](p35-f3c-validation-closure.md#4-provider-verification-runbook-operator-only), [F7 exit ledger](p35-f7-consolidated-acceptance.md), and [F7a target validation](p35-f7a-target-host-validation.md).

## 1. Scope and decision

Two mutually exclusive, explicit operator choices, recorded against an exact reviewed clean checkout:

| Decision | Required evidence | Meaning |
|---|---|---|
| VERIFY_OPENAI_SYNTHETIC | Two successful real registered synthetic probes, exact profile/usage/budget/started and finished audit, disposable scope unchanged, local reference disabled/revoked | Bounded real OpenAI connectivity and strict schema verification for the chosen model; not authorization for private cloud data, future costs, tool development execution, or formal E4/E7 closure |
| ACCEPT_LOCAL_ONLY | Exact explicit operator decision, zero cloud requests | Defer real OpenAI verification from the currently accepted deployment scope; adapter remains fake-transport-tested, not verified live. This is a scope record for review, not a deployment configuration change or approval of other gates |

Neither choice is inferred from implementing/merging F7b, a missing key, failed provider call, or a passing fake test. No authorization to use an ambient key has been provided in this development task. Cloud-live remains BLOCKED until real evidence or explicit local-only scope is supplied and reviewed. Local-only scope requires deployment review to ensure intended runtime configuration is actually local-only; this script does not read or modify the real deployment registry. A future cloud rollout must reopen the appropriate live-provider gate, and private cloud data additionally requires independent architecture/consent authorization.

## 2. Bounded live protocol

[`scripts/p35_f7b_provider_verification.py`](../scripts/p35_f7b_provider_verification.py) reuses the existing Model Registry, Execution budget, restricted OpenAI Chat Completions adapter and `probe_model` owner. No production transport, runtime, permission, migration or scheduler changes. F7a provides the clean-checkout, byte-hash, exclusive evidence and local empty-database preflight helpers.

- Prepare a new run UUID4 and exact checkout/decision/model/request and output limit protocol. Review it and approve its exact byte SHA256. One run authorizes at most two probe invocations; each invocation has a 128 completion-token maximum, one fixed constant synthetic input, 15-second existing probe transport timeout and no retry/fallback. Stop on first unsuccessful result. This is a request/output bound, **not an absolute currency budget or provider-side spending cap**. Use an operator-authorized restricted test project/key and review model pricing and supported endpoints before approval; provider-side charges or outcomes after interruption can be uncertain. The digest is an operator workflow confirmation, not a signature, global one-time ledger or remote attestation.
- Explicitly named local empty disposable PostgreSQL database with prefix `phase35_f7b_`; reuse F7a strict empty/local validation and cooperative lock. No production DB access, database creation or deletion. Apply ordered migrations only in the isolated database. Seed a synthetic user/persona, no selection, conversation, application session or worker. Configure a single official cloud provider, single exact profile (TEXT/STRUCTURED, SYNTHETIC only, TOOL_DEVELOPMENT only, no fallback, one concurrent request) with a new opaque credential reference, and Execution-owned two-request budget. Pure eligibility checks must deny PRIVATE and select the exact profile for SYNTHETIC. Direct profile probes are connectivity evidence, not actual workload authorization.
- Key entered only through a private interactive masked prompt after explicit approval and DB preflight. Pass it to the existing resolver using an explicitly injected one-use scoped verification adapter, not an environment/global key fallback, argv, protocol, files or logs. Never ask the operator to share keys in chat. No real API call in CI. The same process holds the key transiently; clearing references is not guaranteed process-memory erasure.
- Existing text probe accepts a valid nonempty bounded completion; structured probe requires exactly `{"ok":true}`. The actual adapter sends `store=false`, no tools, no redirect, no environment proxy, to the official endpoint. See the [OpenAI Chat Completions API reference](https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create) and [Structured Outputs guide](https://developers.openai.com/api/docs/guides/structured-outputs?api-mode=chat) for compatible models and strict schema support. Select a model actually available to the test project that supports both text and strict JSON Schema and the small output budget. No model or prices assumed here. The flag `store=false` is not a guarantee of zero provider retention.
- Read only fixed scope metadata: probe IDs, exact revision/profile/provider, capability, status, budget reservation and actual normalized input/output token counts, invocation duration, started/finished event IDs and outbox presence. Two matching successful records, distinct probe IDs, no owner result, unchanged no-selection/no-conversation/no-operation/no-application-session scope and exactly two reservations required. Missing usage, failed schema, missing audit or revoked-reference failure cannot PASS.
- Finally disable provider and revoke local reference via the existing registry owner even after an unsuccessful or interrupted probe (provided execution reaches the cleanup path). Retain scoped audit history, not raw response bodies, prompts or key. This does **not** revoke an OpenAI API key at the provider or confirm a remote request stopped. Unexpected process termination can prevent cleanup; do not auto retry/reconcile active dispatches. Verify actual provider-side activity and revoke/delete the test key in its provider account if appropriate.

## 3. Operator execution: choose one path

Use the reviewed merged checkout. Create a private evidence parent outside the repository:

```sh
python -m pip install -e '.[test]'
mkdir -p "$HOME/private-evidence"
chmod 700 "$HOME/private-evidence"
```

### A. Real synthetic-only OpenAI verification

Create a **new empty** database named e.g. `phase35_f7b_run1` using your trusted local PostgreSQL operator. Use an explicit loopback IP or local Unix socket DSN, no ambient PG variables, existing persona data, or other migration processes. Set its DSN confidentially. Use the actual authorized model, not an API key:

```sh
python scripts/p35_f7b_provider_verification.py prepare \
  --decision VERIFY_OPENAI_SYNTHETIC --model YOUR_AUTHORIZED_MODEL \
  > "$HOME/private-evidence/f7b-live-protocol.json"

python scripts/p35_f7b_provider_verification.py validate-protocol \
  "$HOME/private-evidence/f7b-live-protocol.json"
```

Review the printed scope and request bounds before deciding to approve. The command displays the exact protocol SHA256. Provide that value deliberately, not an automatically generated approval after measurement.

```sh
read -rsp 'Disposable verification DSN: ' P35_F7B_DB; echo
export P35_F7B_DB

python scripts/p35_f7b_provider_verification.py run \
  --protocol "$HOME/private-evidence/f7b-live-protocol.json" \
  --approve-sha256 APPROVED_PROTOCOL_SHA256 \
  --out-dir "$HOME/private-evidence/f7b-live-run1"

unset P35_F7B_DB
```

When prompted, enter the authorized synthetic-test key locally. No environment key or key command option. Keep the existing provider's production deployment untouched. No key or DSN in shared reports. On success the private `provider-report.json` records PASS / VERIFIED_SYNTHETIC and the bounded probe evidence. On failure it records the last stage, attempted invocation count and available scoped evidence; no fallback to local-only. If a probe outcome is uncertain, investigate the disposable registry/dispatch and provider activity before any new separately approved run using a new database and run UUID. A separate operator may inspect the retained audit using existing scoped read contracts; do not expose raw credentials or unrelated private data. Do not retry blindly on timeout or use the same evidence directory.

### B. Explicit local-only acceptance

If you explicitly choose to defer OpenAI for the current deployment scope, no database, key or network request is needed:

```sh
python scripts/p35_f7b_provider_verification.py prepare \
  --decision ACCEPT_LOCAL_ONLY \
  > "$HOME/private-evidence/f7b-local-protocol.json"

python scripts/p35_f7b_provider_verification.py validate-protocol \
  "$HOME/private-evidence/f7b-local-protocol.json"
```

Review and approve the exact local-only scope before running:

```sh
python scripts/p35_f7b_provider_verification.py run \
  --protocol "$HOME/private-evidence/f7b-local-protocol.json" \
  --approve-sha256 APPROVED_PROTOCOL_SHA256 \
  --out-dir "$HOME/private-evidence/f7b-local-run1"
```

Result is RECORDED / LOCAL_ONLY_OPERATOR_DECLARED, cloud-live NOT_RUN, zero calls, no registry mutation. Share the decision explicitly with the reviewer and verify the intended deployment uses local-only profiles/configuration; record that scope in the acceptance ledger. No automatic waiver of cloud-live criteria by CI or by local-only record generation without operator review.

## 4. Review and remaining gates

The new private report directory contains exact `approved-protocol.json` bytes and bounded `provider-report.json` (exclusive 0600 files). Exit 0 means successful live verification or recorded local-only decision (distinguished by report status); exit 1 failed/incomplete live verification; exit 2 blocked/preflight. Inspect and share only sanitized evidence; no key, raw provider output, DSN or private records. The artifact is an operator declaration and locally recorded evidence, not independent proof of API identity or legal authorization. Retain the exact checkout, run identity, approval hash, result scope and decision in follow-up review. Never commit secrets, raw debug logs or database dumps.

Tests use fake HTTP on actual PostgreSQL owner path (text/schema success, transport failure, invalid structured value, missing usage, exact request count, scoped audit/usage, reference revocation, unchanged persona scope) plus driver-free protocol, hash, checkout, CI denial, no ambient key, no DB/network in local-only and evidence rejection. Real OpenAI call is deliberately not added to CI. Candidate tests have not executed locally: PostgreSQL/Psycopg and GitHub DNS are unavailable. Exact-head CI required.

F7b does not close F7a target-hardware/physical contention or F7c administrative residuals. E4's other required configuration/provider lifecycle evidence and E7 formal scope acceptance still require review. No canonical story promotion or Phase 4 expansion. No production runtime or database migration changes in this candidate.
