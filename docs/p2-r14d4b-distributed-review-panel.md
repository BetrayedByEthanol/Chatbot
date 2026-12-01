# P2-R1.4d.4b — Distributed provisional reviewer panels

Follow-up to #171 on main adafde2 (adafde22568aa2eda95147103af93c455bb78225).
The original complete-reviewer mode remains the default. This increment is
offline evaluation only; no production Cognitive Engine, runtime contracts,
canonical story status, dependencies, or acceptance threshold change.

## Why this mode exists

An evaluator need not review the entire experiment to contribute to one
distributed diagnostic assessment. Explicitly designate one primary
reviewer per original batch. Require all valid drafts to be reviewed
exactly once in the combined primary stream, retain all rejected attempts
in experiment denominators, and retain every submission's provenance.
Do not average disagreements, pool human and LLM ratings, or invent an
evaluator identity. A supplementary review is never a second primary vote.

The historical panel uses model-family attribution supplied retrospectively
by the operator. Exact model revisions and settings are unknown; family IDs
are not proof that all sessions used the same evaluator configuration.
Existing recovered ratings still need the two disputed drafts re-reviewed
before a complete primary stream can be aggregated. Preserve the recovery
log, raw submissions, and attribution log separately. Aggregation records
the actual supplied completed submission hashes, not the pre-recovery bytes.

## Panel configuration

Store panel.json privately alongside the other artifacts. The following
matches the operator-attributed historical review archive:

~~~json
{
  "version": "p2-r14d.reviewer-panel.v1",
  "panel_id": "historical-diagnostic-01",
  "mode": "DISTRIBUTED_PROVISIONAL",
  "assignment_timing": "RETROSPECTIVE",
  "assignments": {
    "claude-family-panel": [1, 2, 3, 13],
    "gemini-family-panel": [4, 5, 6],
    "deepseek-family-panel": [7, 8, 9],
    "chatgpt-family-panel": [10, 11, 12]
  }
}
~~~

Integer batch numbers refer to the unchanged original review-NNN.json
packets. Reviewer IDs must exactly match the completed review files.
Assignment timing defaults to RETROSPECTIVE; PLANNED is an operator
declaration, not an independently verified fact.

Optionally add candidate_map_sha256 containing the exact hash of the
PRIVATE_map.json used for these batches. When present it must match.
The report always records the verified candidate map hash and panel file
hash, even when the configuration omits the map hash.

An optional supplementary_assignments object uses the same reviewer-to-batch
number shape. For example, another LLM may independently rate batch 1
in addition to its designated primary reviewer. Explicitly declare such
assignments and supply the corresponding complete review files. A separate
human supplementary stream is allowed for agreement diagnostics only.
Every primary reviewer must have type LLM; humans are never pooled into the
provisional combined LLM stream. The same reviewer cannot be both primary
and supplementary for a batch. Undeclared extra submissions, unknown
reviewers, incorrect assignments, duplicates and gaps are rejected.

## Run

After completing the two outstanding re-reviews, restore their rated
fields to the corresponding original full batch reviews and set the
status to PROVISIONAL_LLM_REVIEW. Keep the existing reviewer IDs and
truthful metadata. All ratings, scope flags, evidence and immutable
candidate fields must pass the existing validator; the new mode never
repairs or fills missing ratings. Preserve separate re-review provenance
locally. Do not copy the single-draft re-review packets into the full
batch submissions directory.

Use the original candidate packets generated with the seed matching the
completed review IDs (920141 for the recovered historical reviews), their
unchanged private map, and all three original experiment inputs:

~~~bash
mkdir -p artifacts/r14d4

python scripts/aggregate_cognitive_reviews.py \
  --source artifacts/r14d3/imported/normalized-source.json \
  --attempts artifacts/r14d3/imported/normalized-attempts.json \
  --manifest artifacts/r14d3/imported/inventory.json \
  --original \
    artifacts/r14d3/p2-r14a3-20261129T221737Z-c7e515.json \
    artifacts/r14d3/p2_r14a3_contract_benchmark.py \
    artifacts/r14d3/p2-r14a3-20261129T221737Z-c7e515-blind-review.json \
  --batches artifacts/r14d3/batches \
  --reviews artifacts/r14d3/completed/*.json \
  --panel artifacts/r14d4/panel.json \
  --resamples 1000 \
  --output artifacts/r14d4/panel-results.json
~~~

Use a fresh output filename. Omitting --panel preserves the existing
full-reviewer mode, including independent human and provisional LLM
streams. Optional --source-packet, --source-map, --reference and --matches
retain their original behavior for combined experiment-level metrics.
Intrinsic scoring still works without a source reference.

The CLI now identifies the submitted filename and, when matched, the
original batch and violated review contract (e.g. candidate changed,
incorrect completion status, invalid rating, or mismatched batch IDs).
It avoids printing source or proposal content. Schema failures are not
silently repaired; inventory and other unrelated failures retain a
generic error.

## Output semantics

The existing aggregate.v1 report gains a panel object only when --panel
is supplied; top-level status becomes PROVISIONAL_DISTRIBUTED_PANEL and
semantic_accepted remains null.

- panel.groups / panel.paired_variant_comparisons: combined primary
  assessments, using the existing full experiment denominators and
  case-cluster bootstrap. Every rejected attempt counts once as zero
  useful yield and is not an abstention. Each valid draft is scored once.
- panel.primary_batches and primary_reviewer_by_draft: exact assignment,
  packet/submission hashes, primary counts, supplementary attribution and
  opaque draft IDs. The panel and private map hashes are recorded.
- reviewers: individual submitted ratings and coverage, never assumed
  to cover the full experiment. Includes available/rated valid drafts
  and proposals by model/variant, case, and model/variant/case, plus
  primary and supplementary draft counts. Unrated valid drafts and
  rejected attempts never become individual reviewer failures.
- Reviewer intrinsic metrics are restricted to reviewed valid drafts.
  Useful-yield names are explicitly changed to
  useful_per_reviewed_valid_draft and reviewed_draft_with_useful_reflection
  (including ordinary/historical prefixes). No individual reviewer
  experiment-level contract validity, reference metrics, paired variant
  deltas or bootstrap intervals are reported in panel mode.
- agreement: compare only common draft IDs and proposal references.
  Report overlap_drafts and overlap_proposals. No overlap is NO_OVERLAP
  with no agreement metrics, not zero agreement. Supplementary ratings
  may enter agreement but never inflate the primary panel's metrics.

For family-attributed streams, preserve each batch's exact attestations
in its submission metadata. The stream-level flags are their conjunction,
not newly asserted facts. Different declared reviewer types or statuses
for one ID still fail. Original complete-reviewer mode still requires
consistent metadata and full coverage.

## Statistical interpretation and limits

Treat this panel as one provisional assessment distributed across evaluators,
not four independent replications. Different model families may apply the
rubric differently. Even balanced draft counts do not guarantee balanced
allocation across generator model, variant or scenario. Report individual
coverage and scoring distributions; do not infer evaluator bias from
unmatched candidates or adjust scores to force agreement.

With no common ratings there is no estimate of inter-reviewer agreement.
A subsequent explicitly assigned overlapping sample can provide some
agreement information. Supplementary batches must be complete under this
increment; arbitrary single-draft supplementary packets are not supported.
The combined case-cluster bootstrap is descriptive only and does not model
uncertainty due to evaluator assignment, identity or rubric calibration.
It is not a population confidence interval or a release gate.

## Regression coverage and remaining gates

Tests cover disjoint primary streams, exact full denominators including
rejected attempts, individual rated-only metrics, overlap restricted to
common drafts, supplementary exclusion from primary scores, invalid
assignments/provenance, batch-specific attestations, unchanged default
strict mode, full CLI execution and actionable failures without candidate
text leakage. No new semantic scores or independent acceptance are claimed.
The two disputed historical drafts, actual distributed aggregation,
historical source reference/opportunity matching, deferred human
adjudication, R1.4c tuning, held-out confirmation and integrated
acceptance remain separate work.
