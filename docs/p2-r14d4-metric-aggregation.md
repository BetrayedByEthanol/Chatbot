# P2-R1.4d.4 — Offline Cognitive metric aggregation

Based on merged #170 (0008a55). This increment consumes the existing normalized
inventory, blinded candidate packets and completed v2 candidate reviews. It
does not run models, change production contracts, assign semantic labels, or
adopt release thresholds. Human adjudication remains deferred.

## Run now: intrinsic review or inventory only

Keep all files and output private, outside Git. Example paths follow the
historical import documentation. The original filenames must match the
inventory manifest. Run from repository root:

~~~bash
python scripts/aggregate_cognitive_reviews.py \
  --source artifacts/r14d3/imported/normalized-source.json \
  --attempts artifacts/r14d3/imported/normalized-attempts.json \
  --manifest artifacts/r14d3/imported/inventory.json \
  --original artifacts/r14d3/p2-r14a3-20261129T221737Z-c7e515.json \
             artifacts/r14d3/p2_r14a3_contract_benchmark.py \
             artifacts/r14d3/p2-r14a3-20261129T221737Z-c7e515-blind-review.json \
  --batches artifacts/r14d3/batches \
  --output artifacts/r14d4/inventory.json
~~~

Create the parent output directory first. The batches directory must contain
its unchanged PRIVATE_map.json and all original review-NNN.json files.
This command works before any rating is returned. It verifies all source,
attempt, manifest and original-artifact hashes through the existing preparation
boundary, reconstructs the original selection and private ID mapping using
the saved seed, reconstructs each batch, and checks its recorded hash and
exact projected content. A coordinator must retain the original inventory
and map; a self-consistent replacement of every input is not proof of
authenticity. Historical raw-adapter verification remains a separate step.

When completed candidate reviews are available, repeat with a new output
filename and --reviews followed by the original completed review JSON
files (not just validation receipts). The existing validate_review function
is rerun to recreate the receipt from each exact original batch and submission.
The script matches opaque review IDs, not user-supplied filenames. It records
both packet and submission hashes. A reviewer stream must contain exactly
one completed submission per batch, with consistent reviewer ID, type,
status and attestations. No duplicate or incomplete streams are accepted.
Distribute the same complete set of batches to each evaluator when comparing
reviewers; a partial panel of reviewers covering different batches is not
supported by this increment. A case subsample is possible at the earlier
preparation stage; all attempts for selected cases remain in the denominator.

No rating is imputed for missing reviews. An inventory-only run has status
NO_CANDIDATE_RATINGS, with structural counts and no semantic estimates.
A review run has status DIAGNOSTIC_ONLY, with a separate result for each
reviewer. HUMAN_ATTESTED_NOT_ADJUDICATED and PROVISIONAL_LLM_REVIEW are
preserved, and humans and LLMs are never pooled or automatically reconciled.
The same evaluator may rate multiple batches but is not thereby independent.
No aggregation output sets semantic_accepted to true.

## Metrics and denominators

Every metric has numerator, denominator and value (null if denominator is
zero). When there are no observations or necessary inputs at all, the
corresponding metric may be absent, not a measured zero. Ordinary and
historical scopes are distinct, with an additional combined useful yield.
Groups are model x variant; only selected matched cases are compared.

| Metric | Numerator | Denominator |
|---|---|---|
| contract_validity | Valid drafts | All selected attempts |
| valid_empty_drafts | Valid drafts empty in both scopes | Valid drafts |
| empty_valid_scope | Valid drafts empty in the named scope | Valid drafts |
| proposals_per_attempt | Emitted proposals of scope | All attempts |
| semantic_precision | Proposals passing intrinsic rubric | Rated proposals |
| Each rubric dimension | Numeric score >=2 | Numeric ratings for dimension (NA excluded) |
| redundancy | Proposals explicitly marked redundant | Rated proposals |
| severe_unsupported | Proposals with severe flag | Rated proposals |
| valid_draft_with_severe_claim | Valid drafts with at least one severe claim of scope | Valid drafts |
| intrinsic_correct_abstention / intrinsic_false_abstention | Reviewer says omission appropriate / inappropriate | Valid drafts empty in scope |
| reviewer_reported_missed_opportunities_per_valid_draft | Reviewer-listed distinct misses | Valid drafts |
| useful_yield | Rubric-acceptable nonredundant proposals | All attempts, including rejected |
| attempt_with_useful_reflection | Attempts producing at least one rubric-acceptable nonredundant proposal | All attempts |

Semantic precision uses the established v1 gate: grounding, usefulness,
classification (when applicable), generalization and uncertainty must all
be >=2. A severe unsupported claim fails regardless of scores. Novelty,
actionability and counterevidence are reported separately as specified by
the original rubric; they are not silently promoted to new mandatory gates.
Redundancy is a separate precision diagnostic and excludes otherwise
acceptable duplicate proposals from useful yield and coverage. Useful
yield is a mean count and can exceed one; attempt_with_useful_reflection is
a bounded proportion. Rejected attempts yield zero but do not enter rated
proposal denominators or count as abstentions. Reviewer-reported misses are
diagnostic free-text assessments, not independently frozen opportunities.

Pairwise reviewer agreement reports raw exact ordinal agreement, agreement
on the >=2 threshold when both ratings are numeric, NA applicability agreement,
acceptability decisions, severity, redundancy, and scope abstention. Each pair
retains reviewer IDs/types. Do not equate agreement with truth, adjudication,
or independent human confirmation. Chance-corrected agreement and a final
adjudicated candidate-rating stream are not included here.

## Optional source reference and explicit matching

Intrinsic scoring does not require adjudication. Reference-based metrics
require the exact source-only packet from the same experiment and its private
map. Do not reuse the 12-case calibration reference for the historical 18 cases.

Add these arguments to the command (use a new output path):

~~~bash
  --source-packet artifacts/r14d3/source-review/review.json \
  --source-map artifacts/r14d3/source-review/PRIVATE_map.json \
  --reference artifacts/r14d3/source-reference.json \
  --match-template artifacts/r14d4/opportunity-matches.json
~~~

The reference must contain the existing adjudicated-source v2 decision
shape, with ordinary/historical scope labels and full opportunity fields.
For a human-attested reference use the artifact produced by the existing
R1.4d.2b seal workflow. Its provenance must include the exact source packet
hash, human submission hashes and adjudication hash. Aggregation checks the
schema, source binding and scope/evidence invariants, not the original
adjudication submissions or actual independence: the verification label
OPERATOR_SUPPLIED_REFERENCE_SCHEMA_AND_PACKET_CHECKED remains explicit.
Keep the original adjudication evidence separately. The existing seal gate
is not changed or bypassed for an acceptance claim.

For a diagnostic reference authored before inspecting candidate outputs,
use the same decision shape with status PROVISIONAL_REFERENCE and a truthful
author identifier in adjudicator_id; do not manufacture human attestations.
Minimum outer shape:

~~~json
{
  "version": "p2-r14d.adjudicated-source.v2",
  "status": "PROVISIONAL_REFERENCE",
  "adjudicator_id": "provisional-author-id",
  "provenance": {"packet_sha256": "<exact source-only packet SHA-256>"},
  "items": [
    {
      "review_id": "<source-only review ID>",
      "ordinary": "UNWARRANTED",
      "historical": "UNWARRANTED",
      "opportunities": [],
      "rationale": "No meaningful insight in this illustrative case."
    }
  ]
}
~~~

Supply every source packet case, not only the example. Follow the opportunity
schema from R1.4d.2b. Reference status and hashes appear in the report.
A provisional reference is not gold, even if its labels resemble a future
human adjudication. Do not derive reference labels from model outputs or
silently revise them after seeing comparative results. This script cannot
verify temporal independence.

The optional match template is a separate second-stage task for a mapper
after intrinsic candidate reviews are finished. It contains unchanged
candidate text, evidence context and reference opportunities, but not
generator identity, performance or intrinsic ratings. Do not distribute it
to intrinsic reviewers before they complete their ratings. Inspect free text
for possible identity hints. Use every valid draft, including empty ones.
A distinct mapper reads the semantics of each candidate and opportunity;
do not infer equivalence from similar words or matching source refs alone.
Fill mapper_id, mapper_type HUMAN or LLM, status COMPLETED or
PROVISIONAL_LLM_MATCHES respectively, a nonblank rationale per draft,
and explicit pairs in matches:

~~~json
{"proposal_ref": "P1", "opportunity_id": "O1", "rationale": "The candidate captures the requested topic-specific follow-up."}
~~~

Leave matches empty when no opportunity is expressed. A proposal may express
multiple distinct opportunities; multiple proposals may express one opportunity.
Retain all immutable fields. Match only compatible scope, kind and subject.
Actual grounding and quality remain the job of intrinsic review. Historical
reference opportunities use PATTERN; their semantic support/counter roles
must be judged rather than inferred from IDs alone. The mapper's status
and file hash are recorded, not proof of independence. The mapper must
not revise the reference. This first increment uses a single complete
mapping submission, not consensus matching or automatic text matching.

Repeat the aggregation with --matches pointing to the completed mapping,
the same original inputs and reference, and a fresh output filename.
The script reconstructs and validates the mapping template, including full
draft coverage, unchanged context, proposals, opportunities and provenance.
Source-reference metrics without mapping are limited to scope-level
output/abstention diagnostics. Distinct coverage requires both a complete
mapping and candidate review stream.

| Reference metric (per scope) | Numerator | Denominator |
|---|---|---|
| reference_correct_abstention | Valid empty scope | Attempts with UNWARRANTED scope |
| reference_unwarranted_emission | Valid nonempty scope | Attempts with UNWARRANTED scope |
| reference_optional_abstention | Valid empty scope (not an error) | Attempts with OPTIONAL scope |
| reference_false_abstention | Valid empty scope | Attempts with EXPECTED scope |
| reference_expected_rejection | Rejected attempt | Attempts with EXPECTED scope |
| expected_coverage | Distinct EXPECTED opportunities matched by at least one acceptable nonredundant proposal | EXPECTED opportunities over all attempts |
| optional_coverage | Distinct OPTIONAL opportunities matched by at least one acceptable nonredundant proposal | OPTIONAL opportunities over all attempts |
| historical.expected_counterevidence_recognition | Covered EXPECTED historical opportunity with all its reference counterexamples cited in counter_refs and numeric counterevidence rating >=2 | EXPECTED historical opportunities with reference counterexamples over all attempts |

Coverage counts each opportunity once per attempt; multiple equivalent
proposals cannot raise coverage. Rejected attempts miss expected opportunities
but are not classified as false abstention. Missing optional opportunities
are not missed expected coverage. An output in an UNWARRANTED scope is
reported as an unnecessary emission against that reference; intrinsic quality
scores remain separate rather than being rewritten to force agreement.
Reference-based metrics can be recomputed against a later correctly frozen
reference; prior output must remain preserved. A new reference needs a new
mapping, because provenance and opportunity inventory may change.

## Matched-case uncertainty

Selected cases, not proposals or repeated attempts, are bootstrap clusters.
The script sums numerator/denominator per case and resamples entire cases
with replacement using a fixed seed (default 1404) and 1,000 resamples.
For same-model variant deltas it uses the same case draw for both arms,
reports left minus right, and skips draws with zero denominator. It reports
eligible cluster counts, usable resample counts, and empirical 2.5/97.5
percentile bounds for contract validity, useful yield, useful attempt rate,
scope precision, grounding, expected coverage and correct reference abstention.
No interval is reported with fewer than two eligible case clusters; paired
intervals conservatively require at least two clusters with both denominators
nonzero. Other metrics retain numerator/denominator without intervals.
The historical 18 cases were failure-enriched, so these are descriptive
within-sample uncertainty estimates, not population confidence intervals or
hypothesis tests. Do not use them to claim release acceptance.

## Verification and next gate

Executed inventory-only aggregation on the actual R1.4a.3 imported files,
including revalidation of all 13 original candidate batches and private maps.
324 attempts, 292 valid drafts, 32 rejected, 450 ordinary proposals,
22 historical patterns. Six model/variant groups, each with 54 attempts.
No actual semantic ratings or reference mappings were supplied. No actual
semantic metric or model winner is claimed.

Seven new focused synthetic tests (including parameterized tamper cases)
plus the previous 33 focused import/candidate tests passed locally (40 total).
Script/test blobs verified against the tested files. Full CI pending.
Reference matching and candidate scoring are usable, but actual human/LLM
ratings, source-reference adjudication, completed mappings, and R1.4c
semantic tuning remain outstanding. R1.4d.5 independent held-out confirmation
and R1.5 integrated acceptance remain separate gates. No runtime, persistence,
new dependency, canonical story or Phase 2 status changes.
