# P2-R1.4a.3 — Candidate typed Cognitive wire contract

Operator authorized implementation of variant G on main 7707abb15c119324360df4ec45ba90b33f32820e (#165). This replaces only the structured Cognitive model-facing representation. No new persistence schema, model selection, independent behavioral acceptance or Phase 2 exit.

## Evidence and limits

Local synthetic report p2-r14a3-20261129T221737Z-c7e515.json SHA-256 1d51e9a2aef82739e07ed80d19dea3f86d91a84e377979df894ad3b5bd66d0ba; script hash 8c9347002106f5b49532db8bd1f26293b1a491474e1afe89871c1e29fa3860d1; scenario hash 6e645f1ed003dbd4635b098559b781b9f132710e9d5afa0b99673efa3c434611. 18 failure-enriched synthetic cases, two models, three arms, three repeats, 324 attempts. Stable checkout/model digests; 108 matched groups; one inference per attempt. Ollama 0.40.17, default provider sampling, timeout 25s, 2048 tokens. D = prior semantic guidance and original structured wire; F = typed wire; G = F + exact host-resolved spans.

| Model | D valid | F valid | G valid | D/F/G reflection opportunities | D/F/G correct abstention |
|---|---:|---:|---:|---|---|
| Qwen2.5:7b | 52/54 | 53/54 | 54/54 | 40/42,41/42,42/42 | 6/9,6/9,4/9 |
| Qwen3.5:9b | 38/54 | 41/54 | 54/54 | 26/42,26/42,38/42 | 7/9,8/9,6/9 |

D/F/G quote failures 15/14/0; schema failures 3/0/0; unknown spans/aliases and generation-limit failures zero. G 108/108 canonical projections after wire validation, not 108 database commits. Reflection counts 130/118/202. G over-reflects on trivial interactions and still makes claims unsupported by selected evidence; historical support/counterevidence roles remain unreliable. All 292 validated drafts have blind-review entries; semantic ratings not completed. No owner admission/retrieval, PostgreSQL, actual contention, fresh held-out or production acceptance measured. Candidate G is adopted for structural reliability, not a behavioral quality pass. Abstention target failed.

## Contract and scope

- Structured Cognitive path only: preserve the G guidance and disjoint kind branches, required explicit proposals array, five ordinary/two optional pattern limit, one inference with existing gateway options. Text-only injected gateways retain the original UUID/quote prompt and canonical contract. No automatic fallback, retry or repair inference.
- Model chooses one request-local evidence_ref. Host builds immutable span records from eligible prepared USER input only; assistant/omitted turns and historical episodes cannot enter the span catalog. Historical episode aliases and pattern contracts remain unchanged.
- Whole trimmed turn (when <=400 characters) and distinct sentence-like substrings; long segments split at whitespace where possible. Exact Python Unicode character offsets and text, no normalization or paraphrasing. For exceptionally punctuation-heavy turns, fall back to contiguous trimmed 400-character chunks if more than 64 spans would be generated. This bounds the catalog on admitted input (12,000 characters, max 16 turns) without dropping later non-whitespace evidence. Chunk boundaries may split words/graphemes. This is a new safeguard beyond measured G; long-range prompt size and model behavior require live testing.
- Independently validate kind/subject, field presence/absence, intention trigger and integer expiry. Other content constraints continue through existing canonical Pydantic validators. No extra fields, no automatic subject coercion, no partial salvage. Unknown span, ineligible source or invalid exact mapping reject the entire draft. Resolve selected span against prepared work, restore original turn UUID/quote, then canonical parse and existing owner checks. Restored non-intention metadata defaults to null in the canonical model. New source-free diagnostic codes; no raw user text in durable failure reasons.
- Canonical proposal fields, existing legacy data, commit_cognition, watermark, transaction, operation authority, historical candidate fence and retry policy unchanged. No Memory, Goal, Emotion or Relationship owner changes; span IDs are not persisted. No authority or evidence sufficiency implied by syntactic validity.

## Candidate regression and acceptance

Updated existing production boundary tests cover actual mocked Ollama HTTP schema, strict span/branch rejection, exact canonical UUID and quote persistence, intention persistence, explicit abstention, no fallback, stale lease rollback, and unchanged transport/truncation behavior. Added Unicode/long/punctuation-heavy span tests, snapshot rechecks, empty eligible text, and exact measured G greeting prompt hash. Existing correction/revocation/restart/replay/lease/foreground regression suites remain relevant. CI pending; no claim of executed PostgreSQL or actual Ollama verification on this candidate.

R1.4b multi-source persistence deferred. R1.4c historical semantic reasoning, R1.4d independent review and R1.5 live integrated acceptance remain open. Next verify actual G commits with candidate models on target host, including long sources and concurrent foreground response, then assess independent adequacy, false reflection, citation sufficiency and counterevidence. Existing 0.5B CI model is a structural smoke probe, not the chosen production Cognitive model. No story status promotion.
