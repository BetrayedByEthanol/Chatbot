# P2-R1.4d.3 — Historical R1.4a.3 artifact import

Follow-up to #169 (fc855c5). The original report, benchmark script and blank
blind-review export have now been supplied locally. This adapter is deliberately
pinned to the recorded R1.4a.3 run c7e51560706f4dcfa70ff6b57bb9a39d, not a generic
parser for future benchmark versions.

## Verified inputs and result

- Report p2-r14a3-20261129T221737Z-c7e515.json:
  SHA-256 1d51e9a2aef82739e07ed80d19dea3f86d91a84e377979df894ad3b5bd66d0ba.
- Script p2_r14a3_contract_benchmark.py:
  SHA-256 8c9347002106f5b49532db8bd1f26293b1a491474e1afe89871c1e29fa3860d1.
- Reconstructed complete 40-case scenario inventory canonical digest:
  6e645f1ed003dbd4635b098559b781b9f132710e9d5afa0b99673efa3c434611.
  The scenario definitions are embedded in the script. Read only literal
  CASES arguments with AST; never execute the supplied benchmark script.
- Supplied blank blind-review file:
  SHA-256 6df93b6c1adc0adb648da022475896b094b7683bd4ba2e27cff34deb06314b29.
  Verify each review's ID/context/items digest against the pinned report;
  the whole-file hash is recorded for provenance, not a previously pinned hash.

All 324 original request/response hashes and base evidence digests matched.
All 292 review entries matched their report-bound content digests and extracted
case contexts. All 18 selected cases had identical base evidence across the
matched arms/repeats. The adapter verifies counts and rejects unknown/missing
or duplicate attempts, mismatched source context, or already-rated blind data.
Omitted text remains redacted; no important-experience markers occur in these
selected cases. The adapter rejects markers that normalized source v1 cannot
represent. Historical date means report date, not event date.

| Inventory | Count |
|---|---:|
| Selected cases | 18 |
| Matched case/model/variant/repeat attempts | 324 |
| Valid drafts | 292 |
| Rejected attempts | 32 |
| Valid drafts with no ordinary or historical proposals | 47 |
| Ordinary proposals | 450 |
| Historical patterns | 22 |
| Total proposals | 472 |

Preserve canonical content from the verified original blind export; only rename
citation fields to the established normalized schema. Confidence remains in
the private normalized export and is excluded by the existing review projection.
Rejected attempts retain original failure codes. No draft repair, new model
calls, retrieval, owner admission, persistence or semantic ratings. The
pinned report establishes recorded canonical validation, not a new independent
runtime validation. The generic #169 preparation contract retains its
conservative NORMALIZED_OPERATOR_EXPORT_NOT_RAW_ADAPTER_VERIFIED origin
status; adapter verification is separately documented by this pinned import.

## Reproduce locally

Keep all original and generated data outside Git. From repository root:

~~~bash
python scripts/import_r14a3_review.py \
  --report artifacts/r14d3/p2-r14a3-20261129T221737Z-c7e515.json \
  --script artifacts/r14d3/p2_r14a3_contract_benchmark.py \
  --blind artifacts/r14d3/p2-r14a3-20261129T221737Z-c7e515-blind-review.json \
  --output-dir artifacts/r14d3/imported
~~~

This writes normalized-source.json, normalized-attempts.json and inventory.json
after validating the full original inventory and projected evidence.
Run the existing prepare command from [R1.4d.3](p2-r14d3-candidate-review.md)
using those three files and passing all three original inputs to --original.
Use a private seed, all cases and batch size 24 for 13 review batches
(12 of 24 drafts, one of 4). Verify each batch against its private checksum.

Generate a separate source-only packet from normalized-source.json with
create_cognitive_review_samples.py, using a distinct private seed and no
--attempts argument. It contains the 18 historical cases, not the unrelated
12 calibration cases. Send this packet to source reviewers who have not seen
candidate outputs, author labels or model identity. Reconcile with the existing
R1.4d.2b workflow and freeze the three-category reference before using it
for coverage metrics. Human adjudication remains deferred as authorized;
intrinsic candidate review does not depend on it. If using provisional labels,
explicitly label diagnostic metrics as provisional and never treat them as
independent acceptance. Distribute candidate packets to separate blind
reviewers; never share the private maps. LLM judgments remain provisional.

## Verification

Executed actual import and the existing candidate/source packet generators on
the supplied files locally. Result: 13 candidate batches with all 292 drafts,
472 proposals and 47 valid empty drafts; private map includes all 32 rejected
attempts; a separate 18-case source packet. All batch checksums and unique
review IDs verified. Eleven new synthetic regression cases plus 22 existing
candidate-review cases passed locally (33 total). No raw artifacts, generated
packets, seeds, mappings or reviewer identities committed. Full CI pending.
No final reference, actual candidate ratings, metrics or phase acceptance
claimed. R1.4d.4 remains open.
