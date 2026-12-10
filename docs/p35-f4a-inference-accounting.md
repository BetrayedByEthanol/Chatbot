# P3.5-F4a — Normalized inference usage and persistent accounting

**Status:** bounded implementation candidate; review and exact-head CI pending. Base `78830fe707ca4f8f084f11ea5d6e110ab8fd9e9c` (merged #257).

## 1. Scope and prior acceptance

F3c merged #257; exact tested head `854863f3a62d7c9bf1a41f510ce758b354a122d1` passed [Phase 0](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/48522214592) and [Phase 1](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/48522214596). The operator requested F4a implementation. This is not authorization for private cloud processing, a real OpenAI call, local-only deployment acceptance, or formal E4/E7 promotion. Real cloud-live evidence remains BLOCKED.

F4a implements a bounded portion of [US-155](phase3-5-user-stories.md#ppa-us-155--account-for-inference-usage-and-context-allocation). US-156 budgets, reservations, configured rates, and enforcement remain subsequent increments. No extra inference, new scheduler, authority, or independent accounting service.

## 2. Contract and persistence

- [InferenceUsage](../src/persona_agent/inference_usage.py): strict nonnegative bounded integer counts; each optional field independently unknown when unavailable. Ollama prompt_eval_count/eval_count; OpenAI prompt_tokens/completion_tokens and validated optional cached/reasoning subsets. Provider totals are not independently added; subsets are never added to input/output totals. No raw provider JSON, prompt, output, reasoning text, credentials, or model-supplied accounting authority is persisted.
- [Provider adapters](../src/persona_agent/registered_model_gateway.py) and [Ollama transport](../src/persona_agent/model_gateway.py) observe only normalized numeric metadata at the parsed response boundary, before output validation, so reported usage can survive generation-limit, schema or other rejected results. Per-invocation observer is attached to the actual registered adapter. Uninstrumented injected test gateways yield unknown usage.
- [Migration 0121](../migrations/0121_model_inference_usage.sql) extends the existing model_dispatches row, preserving exact immutable registry revision, profile, provider, workload, instance, source and claim attribution. One dispatch ID = one attempt. Historical, rejected, active and stopped attempts remain NULL (unknown/not finalized); no retroactive estimates.
- [Dispatch finalization](../src/persona_agent/model_admission.py) updates outcome and usage in the same short conditional transaction. Duplicate or stale finalization cannot overwrite or double count. A subsequent independently admitted attempt is a separate record. Lost or explicitly stopped requests retain unknown usage; a late completion cannot reopen STOPPED or commit an owner result. Usage is not evidence that an owner accepted the result.
- Host monotonic invocation duration measures local invocation elapsed time, not first-token latency, provider compute time or GPU use. No price/rate/currency is inferred; no actual billing or estimated-token claim. No new lock spans network IO.

Apply migration before running the new host/workers/inspection code. Old code can still use the additive schema (unmetered writes remain unknown). No destructive backfill; prefer rollback of binaries while retaining the additive metadata.

## 3. Read views

Existing F1-authorized metadata views expose the usage columns with dispatch status and attribution. `persona inspect models --format json` includes all-retained-attempt totals for the authorized instance and up to 64 historical revision/profile/provider/workload/data-class groups. Counts of known fields accompany partial sums: unknown is not zero. Rejected admissions are excluded; failed, active and stopped admitted attempts remain visible in attempt counts. Synthetic probes are identifiable separately in grouped results. Exact committed turn linkage supplies token_usage; operation traces expose their dispatches. Legacy turns remain unknown.

Existing context_chars and output_tokens fields are admission size and configured output cap, not actual tokens. Existing context processing diagnostics remain unchanged. Exact per-category context allocation, time-windowed aggregation, rate currency/version, cost estimates/reconciliation, unknown-usage reservation policy, and target-host performance evidence remain open. The aggregate scans retained rows in one instance; group response size is bounded, query-window/index optimization needs measured evidence.

## 4. Verification

- [Normalization and transport contracts](../tests/test_p35_f4a_usage_contracts.py): malformed, missing, zero, optional subset, and generation-limit response cases for both providers.
- [PostgreSQL accounting regressions](../tests/test_p35_f4a_usage_accounting.py): exact turn/claim attribution, replay and duplicate completion, revision replacement, scope denial and empty scope, failed and unknown usage, stopped late-result fencing, synthetic OpenAI probe and authorized CLI/trace reads.
- [Existing real Ollama acceptance](../tests/test_p35_f3b_runtime_routing.py) now checks measured invocation duration and provider-reported generated-token count. No real OpenAI credential is required or used.
- Local checkout and full execution blocked by repository DNS and absent PostgreSQL/Psycopg. These authored tests and migration require exact-head CI; no claim of pass. No canonical story or formal exit promotion.

## 5. Next boundary

F4b/F4c: define scoped, versioned rate/budget configuration and atomic reservation/reconciliation against the same admitted dispatch; explicit estimate/unknown accounting with conservative limits, no automatic private cloud access, no duplicate charge, and preserve P0 resource admission. F4d: context-category accounting, windowed diagnostics, integrated acceptance. Do not equate reported token metadata with invoiced cost.
