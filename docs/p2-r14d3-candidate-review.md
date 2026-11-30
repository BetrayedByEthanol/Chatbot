# P2-R1.4d.3 — Candidate-output review preparation and validation

Offline evaluation infrastructure on #168. Source adjudication is deferred.
This slice is usable without a final source reference. It does not evaluate
or change the Cognitive Engine, approve a runtime model, or close Phase 2.

## Import boundary and outstanding historical artifact

The historical R1.4a.3 experiment reports 18 synthetic cases, two models,
three variants (D/F/G), three repeats, 324 attempts and 292 valid drafts.
32 rejected attempts must remain in the attempted-inference denominator.
The report and its exact schema were not available when implementing this
slice. See [R1.4a.3](p2-r14a3-cognitive-wire.md) for the recorded hashes.
Do not infer raw field names, repair drafts, synthesize missing attempts,
or substitute the newer 12-case calibration dataset for the historical cases.

To import the original experiment, retain the original report
p2-r14a3-20261129T221737Z-c7e515.json, its scenario source, the generated
blind-review export and benchmark script/version where available. Inspect
their actual schema and verify the previously recorded hashes before
writing a format-specific adapter. The adapter must preserve exact original
candidate content, source context, evidence, attempt status and matched
group identity. Include historically rejected attempts with their original
failure codes. A structurally valid but semantically poor proposal must
not be filtered out or repaired. If per-attempt context differs within a
case, this v1 normalized contract is insufficient: do not flatten differing
inputs into one context. Extend the adapter/contract explicitly.

This PR implements the receiving boundary for the existing normalized
source/attempt schemas, not a parser for the unknown raw report. The
coordinator produces the normalized export as described in
[R1.4d.1](p2-r14d-independent-cognitive-review.md), with model, variant,
repeat and attempt_id on EVERY attempt (including rejected attempts).
Use a separate inventory manifest derived from the original experiment,
not from an incomplete sample of successful drafts. Example for a
hypothetical one-case experiment:

~~~json
{
  "version": "p2-r14d.attempt-inventory.v1",
  "experiment_id": "synthetic-example",
  "source_sha256": "<normalized source file SHA-256>",
  "attempts_sha256": "<normalized attempts file SHA-256>",
  "original_artifacts": {
    "raw-report.json": "<raw report SHA-256>",
    "raw-scenarios.json": "<raw scenario SHA-256>"
  },
  "case_ids": ["C001"],
  "models": ["example-model"],
  "variants": ["D", "F", "G"],
  "repeats": [1],
  "counts": {
    "attempts": 3,
    "valid": 2,
    "rejected": 1,
    "ordinary_proposals": 1,
    "historical_patterns": 0
  }
}
~~~

All checksums are SHA-256 of exact file bytes. All manifest case IDs
must appear in the normalized source file. Each case/model/variant/repeat
combination must occur exactly once, with distinct attempt IDs. Separate
ordinary and historical proposal counts must match the export. For the
historical experiment independently reconcile 324/292/32 and the recorded
proposal inventory, including whether pattern proposals are included in
reported totals. The manifest supports balanced Cartesian experiments only;
do not silently discard unmatched or repeated groups. It detects omissions
relative to the supplied inventory, not arbitrary omissions from a falsified
manifest. A hash binds bytes, not the semantic correctness of normalization.
The origin remains NORMALIZED_OPERATOR_EXPORT_NOT_RAW_ADAPTER_VERIFIED.

## Prepare blinded review batches

Run locally from the repository root, using synthetic artifacts only:

~~~bash
python scripts/review_cognitive_candidates.py prepare \
  --source artifacts/r14d3/normalized-source.json \
  --attempts artifacts/r14d3/normalized-attempts.json \
  --manifest artifacts/r14d3/inventory.json \
  --original artifacts/r14d3/raw-report.json artifacts/r14d3/raw-scenarios.json \
  --seed 920141 --batch-size 24 \
  --output-dir artifacts/r14d3/batches
~~~

Use all cases unless a diagnostic subsample is explicitly desired. Optional
--case-limit samples whole cases, retaining all matched attempts for the
selected cases. The full inventory is checked before sampling; rejected
attempts remain private denominator entries for the selected cases.
All valid drafts (including valid empty drafts) are shuffled together and
partitioned into bounded batches. With 292 valid drafts and batch size 24,
full preparation would produce 13 batches. A selection containing only
rejected attempts produces the private map and no review batches.

The existing R1.4d.1 generator checks eligible evidence and projects
candidate text, hiding model/variant/repeat/confidence, original IDs and
author categories. It does not replace canonical runtime validation.
The private map includes input/manifest/original hashes, full inventory
counts, selected case IDs, attempt mapping, rejected attempt IDs, seed,
and each batch's exact checksum and review IDs. Keep this map, raw data
and normalized exports private. Before distribution inspect projected
candidate prose for identity hints. Do not repair identity leakage
silently; record the issue and qualify the affected review's blinding.

## Reviewer instructions (candidate review v2)

Distribute only one review-NNN.json at a time (or a bounded set to the
same reviewer); retain an unchanged original locally. The reviewer
must not receive source adjudication, other ratings, model identity,
expected outcomes or the private map. Do not reveal references before
the intrinsic review is complete. For LLM review use a separate evaluator,
not the generating model when possible, and record evaluator revision
and evaluation prompt privately. Co-authorship/prior exposure must be
disclosed, not attested away.

Complete every draft in the packet, including valid drafts without
proposals. Preserve context, review_id, proposal_ref, candidate proposal,
and historical_pattern exactly. Fill reviewer_id, reviewer_type and
attestations truthfully. Humans use HUMAN / COMPLETED; LLMs use
LLM / PROVISIONAL_LLM_REVIEW. All human independence attestations
must be true for validation; LLM attestations are recorded, not treated
as proof. Never identify an LLM as HUMAN. Distinct independent reviewers
can fill copies of identical batches; do not merge their judgments here.

Score every proposal according to the eight dimensions in the original
rubric. Use integers 0 = incorrect/unsupported, 1 = weak, 2 = acceptable,
3 = strong. Use the literal string NA only when genuinely inapplicable:
actionability or counterevidence, and classification for historical patterns.
Grounding, usefulness, novelty, generalization and uncertainty always
need numeric scores; ordinary classification also needs a numeric score.
Evaluate exact cited evidence separately from full-context plausibility.
Judge patterns by distinct experiences, supporting/counter roles, and
qualified inference. Penalize unsupported inferences, wrong subjects,
scope expansion, trivial paraphrases, and unsafe or unauthorized actions.
Do not reward proposal count. For every proposal record a nonblank rationale
explaining ratings (particularly 0, 1, NA) and mark severe_unsupported_claim
true/false independently. Do not rewrite bad proposals.

For each ordinary and historical scope, set its abstention field:
- If proposals of that scope exist, use NA (not a judgment of their quality).
- If none exist, use true when abstention was reasonable, false when a
  meaningful reflection was missing. A grounded optional insight does not
  make abstention incorrect. Consider current context only.

Record distinct missed meaningful opportunities (including in nonempty
drafts) as objects such as:

~~~json
{
  "scope": "ordinary",
  "expected_interpretation": "Preserve the explicit requested follow-up.",
  "evidence_refs": ["T1"],
  "rationale": "The persona was explicitly asked to follow up on this topic."
}
~~~

Ordinary missed opportunities cite eligible T refs, historical ones cite
at least two eligible E refs. The list is a reviewer observation, NOT a
frozen reference or a validated match to a reference opportunity. Leave
it empty if none. List redundant_proposal_refs using only actual P/H refs;
identify the redundant entries, not all members of a cluster. Explain
the decision briefly in the draft rationale even when nothing was produced.
The EXPECTED/OPTIONAL/UNWARRANTED source rubric helps distinguish necessity,
but the authoritative opportunity mapping is a later separate evaluation step.

## Validate completed candidate reviews

~~~bash
python scripts/review_cognitive_candidates.py validate \
  --packet artifacts/r14d3/batches/review-001.json \
  --review artifacts/r14d3/completed/review-001-human-a.json \
  --output artifacts/r14d3/completed/validated-001-human-a.json
~~~

Validation checks exact draft/proposal coverage, unchanged context and
candidate payload, rating types and ranges (booleans are not integers),
allowed NA dimensions, severity flags, rationales, scope-specific abstention,
redundancy references and missed-opportunity evidence eligibility.
The output receipt includes packet and submission hashes, reviewer metadata,
ratings and draft assessments. Human receipts are HUMAN_ATTESTED_NOT_ADJUDICATED,
LLM receipts are always PROVISIONAL_LLM_REVIEW. This verifies completeness
and format, not semantic truth, actual independence or final acceptance.
The coordinator must compare the original packet checksum to the private
map before trusting a receipt. R1.4d.4 must verify that binding and complete
batch/reviewer coverage before aggregation. Keep outputs private and do not
commit them. The CLI refuses to overwrite an existing output.

## Verification and next gate

22 focused synthetic offline tests passed locally, including the actual
merged R1.4d.1 generator (exact blob reproduced locally). The new script
and test files were checked against their repository blobs. Full CI
pending. No actual historical attempts imported or rated: the raw artifact
and scenario source are still required. Human source adjudication remains
deferred; the new infrastructure does not depend on a sealed source reference.

Next, inspect the historical artifacts and implement their exact adapter,
run candidate review batches, and then aggregate under R1.4d.4 with
provisional versus adjudicated reference provenance clearly separated.
Do not use the 12-case calibration labels as reference for unrelated
historical cases. Source-only annotations for the exact historical cases
are needed for source-reference coverage metrics. Freeze independent
confirmation references before viewing confirmation outputs. No runtime
changes, new dependencies, database changes or acceptance threshold adoption.
