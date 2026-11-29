# P2-R1.1–R1.3 — Cognitive inference contract reliability

Operator authorized the focused implementation after local R1.1/R1.2/R1.3 experiments. Base main 89c010893b7016a2e83f6102e77ee5bcbc1b42ec (#164, F3.5). Architecture v2.5.1 and the existing Cognitive/P0 contracts remain controlling. A candidate, not an accepted production model, Phase 2 exit, or new story assignment.

## Measured prior evidence

Owner-provided synthetic benchmark reports from the unchanged, clean base checkout, scenario SHA-256 2cc130d5caaa0907753acad4ee5b9cc502bc86363e62a21d713c4d05112415fb. Ollama 0.40.17, Python 3.12.3, Linux x86_64, 32 logical CPUs; integration PostgreSQL 16.16, psycopg 3.3.9. Only aggregate counts and hashes are committed; no prompts, responses or reasoning traces.

| Report | Mode / attempts | SHA-256 of JSON |
|---|---|---|
| p2-r11-20261129T181954Z-8270a3.json | integration, 72 | e33f3a6ab1709fdf057293dbb3a23748c24bb972de46d9fe22eed81f16b5eb49 |
| p2-r12-20261129T183511Z-5e0c50.json | prompt/validator, 432 | db98aab21918e9bb0ea9b758b4f6ca4589ea4d26d1933f2b815182bb834eadae |
| p2-r12-20261129T185524Z-2a4c36.json | integration, 72 | ecf883ad6f28d19dec046c7de5dfc8b37a405768188ebd4feb946cca9cf32898 |
| p2-r12-20261129T190929Z-5eecf2.json | prompt/validator, 216 | 72f9ac6afb1d7427c18df0e4ee7c8d75651bf2696215740772d9922c0663ae57 |

Same model digests within comparable arms; full model identifiers: qwen2.5:0.5b (a8b0c51577010a279d933d14c2a8ab4b268079d44c5c8830c0a93900f1827c67), qwen2.5:7b (845dbda0ea48ed749caafd9e6037047aa19acfcfd82e704d7ca97d631a0b697e), qwen3.5:9b (56671c2ab9385f9cfcb404638e32cd62d88e3501d44822208363c010179a3c90), gpt-oss:latest (f38aa0c53da5f8c49d08c43a99df24ff53167fe68e24664a7777288e7656fdfe).

Validated drafts (each arm 36 attempts/model), first structured experiment: A original prompt + bounded generation/thinking; B corrected prompt; C B + schema. Separately repeated C/D comparison: D C + temporary aliases.

| Model | A | B | C | repeated C | D |
|---|---:|---:|---:|---:|---:|
| qwen2.5:0.5b | 0 | 0 | 0 | — | — |
| qwen2.5:7b | 6 | 31 | 34 | 34 | 34 |
| qwen3.5:9b | 16 | 30 | 29 | 31 | 33 |
| gpt-oss:latest | 32 | 35 | 33 | 33 | 36 |

C/D 98/108 vs 103/108; unknown source/alias 6 vs 2, schema 3 vs 1, quotation mismatch 1 vs 2. All 216 JSON-valid; no reported generation-limit exhaustion. Structural validity is not semantic acceptance. D altered prompt and identifier format together, not just token length. Qwen2.5:0.5b remains unsuitable for this measured Cognitive workload; do not lower validators to achieve a smoke-test commit. GPT-OSS over-reflects on abstention cases. Historical patterns remain unreliable. Qwen2.5:7b is a provisional primary candidate, not a selected production model.

Actual integration original vs C: Qwen2.5:7b 7/36 → 34/36, GPT-OSS 26/36 → 34/36; 33/72 → 68/72. All 144 measured integration safety invariants true. Four C failures UNKNOWN_SOURCE. C includes prompt, provider schema and budget/thinking changes; independent samples, not matched persistence trials. No D integration or independent semantic labels yet. Historical benchmark scripts instrument the original wire request and explicitly depend on the pinned base; do not run them against this changed production prompt and claim equivalence.

## Implementation boundary

- Existing Ollama adapter adds optional generate_structured(messages, schema=..., max_tokens=...). One nonstreaming request, existing timeout, byte/character limits, request/response observers; explicit num_predict=2048 from Cognitive caller. No extra inference, JSON repair, retry or fallback after a structured failure. Provider-reported length truncation rejects even a parseable prefix. Existing plain and interpreted foreground wire payloads remain unchanged.
- Structured-only defaults for tested model families: qwen3.5 tags think=false, gpt-oss tags think=low, other models provider default; explicitly configured existing bool thinking takes precedence. Provisional bounded settings; no global model selection, no new process or scheduler. Existing 25s gateway timeout and 120s worker lease remain; actual target-host timing and compatibility must be verified.
- Correct the ambiguous bare-array instruction, enumerate valid choices in prose and state intention-specific metadata conditions. Canonical Pydantic validators remain authoritative; JSON schema does not encode every custom validator.
- Request-local T1..Tn and E1..En, H labels for non-citable historical turn metadata. Map exact host fields only; user prose is never rewritten. Schema enum lists eligible current turns and supplied historical episodes, distinct namespaces. Zero eligible turns / fewer than two episodes constrain corresponding arrays to zero items. Require explicit proposals array on structured path. This allowlist is a new, unbenchmarked extension to D; independently reject unknown/omitted aliases even when provider ignores schema. UUIDs in model output are not accepted as alias fallbacks. Translate only the ID fields, preserve content and exact evidence quote; then canonical parse, evidence checks, owner admission and late freshness/lease fences. Existing pattern validators check distinct/disjoint evidence; optional owner admission unchanged.
- Existing text-only injected gateways retain UUID contract (corrected prompt); no claim those custom gateways have a token budget. The actual Ollama path and existing RecordingGateway/F3.4 wrapper propagate structured capability. Fixed gateway still fixed. No database or event schema changes.
- Typed parse/schema, unknown/ineligible source, quote mismatch, duplicate and unknown alias failures preserve InvalidCognitiveProposal compatibility; structured provider transport, invalid response and generation limit preserve ModelUnavailable compatibility. P0 existing failure reason stores bounded code plus source-free message for typed failures. No conversation text, raw schema validation errors or reasoning traces in the new durable diagnostics. Existing exception causes retained for debugging; do not log full tracebacks containing model input to public artifacts. Existing state/authority/lease and expectation conflict handling not changed; do not misclassify stale operations as model failures.
- No changes to commit transaction, owner responsibilities, source eligibility, lineage, watermark, cancellation or replay contracts. No foreground model call added.

## Verification and residual work

[Focused tests](../tests/test_p2r11_r13_cognitive_contracts.py) include strict field mapping and namespace rejection, absent/omitted sources, explicit abstention, original canonical validators, actual HTTP adapter payload through mocked response, transport/truncation failure and single-call behavior; real PostgreSQL leased success, valid empty, unknown alias, quote, intention schema and generation-limit rejection with no watermark advance. Existing Phase 2 regression tests and F3.4 real-model wrapper rerun. CI pending, no actual post-change model or database execution performed here. Latest local tests were experimental wire transformations, not this implementation.

R1.4: independent usefulness/abstention review, historical pattern/counterevidence and multi-source limitations. R1.5: candidate local live integration against production gateway, successful cognition under foreground contention, correction/restart/revocation/replay, and agreed latency/quality budgets. Preserve baseline report hashes; measure fresh candidate with the same model digests and case labels, no request-transform monkeypatch. No I/P/M promotion or formal Phase 2 exit. Remaining confirmed continuity work remains open.
