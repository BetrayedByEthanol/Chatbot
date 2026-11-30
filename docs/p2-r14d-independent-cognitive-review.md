# P2-R1.4d.1 — Independent Cognitive review pilot (draft)

Scope: offline synthetic data and blank review templates on merged PR #166.
No model execution, new dependency, runtime contract changes, architecture adoption,
story status promotion or Phase 2 exit. The review design is proposed.

## Data and independence

- `scenarios/p2_r14d_calibration.json`: 12 unlabeled author-draft cases for rubric calibration.
- `scenarios/p2_r14d_confirmation_candidate.json`: 18 additional unlabeled author-draft cases.
  These are public to repository readers; **not a sealed independent holdout**.
  Freeze before tuning and keep out of prompt work, or commission new unseen cases
  from an independent author for actual confirmation.
- The previous R1.4a.3 experiment (18 failure-enriched cases, 324 attempts,
  292 valid drafts, 472 proposals) remains diagnostic. Its local artifacts are
  not committed and their exact schema was unavailable when drafting this PR.

Cases contain ordered user/assistant turns and optional historical episode evidence.
Ineligible content is redacted at export; assistant replies are context, not independent
user evidence. Episode dates are report dates, not proof of distinct events.
Category and original ID are sampling metadata, not gold labels.

## Workflow

1. A coordinator makes a source-only packet. Two reviewers independently read
   the source and record whether ordinary reflection and historical pattern work
   are warranted (true/false; null is unanswered), plus distinct opportunities
   in free text. For each opportunity record a narrow expected interpretation,
   suitable kind(s), evidence references, priority and rationale. Reviewers
   must not see candidate outputs or author categories. Adjudicate disagreements
   and freeze the opportunity inventory before looking at model outputs.
2. Run the existing benchmark or actual Cognitive path separately. Normalize
   already validated canonical drafts into the local export below; do not repair
   rejected attempts or replace them with empty drafts. A coordinator must verify
   complete attempt inventory and matched model/variant/repeat groups against the
   original experiment, and preserve the original artifacts and digests.
3. Make draft review packets for independent reviewers. Distribute only
   `review.json`; keep `PRIVATE_map.json`, input export, seed, labels and model
   metadata private. Inspect candidate text for accidental identity hints before
   distribution; projection removes metadata, not identity mentioned in prose.
   Use separate output directories and the same seed for matching packets.
4. Two independent reviews followed by adjudication of disagreements; optional
   independent LLM scores are a separate provisional review stream, not human
   labels. Record reviewer type (HUMAN or LLM), pseudonymous ID, evaluator model
   revision in a separate private log where relevant, and truthful attestations.
   Do not present attestation as proof of independence. Unblind only after
   rating and adjudication freeze. Do not commit generated packets or responses.

## Commands (repository root)

```bash
python scripts/create_cognitive_review_samples.py \
  --source scenarios/p2_r14d_calibration.json \
  --seed 734093 --output-dir artifacts/r14d-source-a

python scripts/create_cognitive_review_samples.py \
  --source scenarios/p2_r14d_calibration.json \
  --attempts artifacts/r14d-normalized-attempts.json \
  --seed 918237 --case-limit 8 --output-dir artifacts/r14d-draft-a
```

Seeds above are examples; keep the actual seed confidential. Sampling is uniform
over cases without replacement, then includes every valid attempt for selected cases,
including explicit abstentions. Rejected attempts remain in the private denominator,
not reviewer-facing empty outputs. Use no limit for full coverage. Case selection is
not stratified; audit category and matched-group coverage before review.
Each packet must be written into a new directory. No model or database required.

## Normalized local attempt export v1

The adapter to the historical artifact is deliberately not implemented without
the actual artifact. The coordinator exports this shape, using the same evidence
context that the generator saw (no extra history), preserving candidate content
and exact evidence. Use request-local T/E references, never persistent UUIDs.

```json
{
  "version": "p2-r14d.normalized-attempts.v1",
  "source_sha256": "<sha256 of exact source file bytes>",
  "attempts": [
    {
      "attempt_id": "opaque-original-attempt-id",
      "case_id": "C003",
      "model": "private model identifier",
      "variant": "G",
      "repeat": 1,
      "status": "VALID",
      "proposals": [
        {
          "kind": "HYPOTHESIS",
          "subject": "USER",
          "temporal_scope": "CURRENT",
          "content": "Evening tiredness may interfere with piano practice.",
          "source_ref": "T1",
          "evidence_quote": "I fell asleep on the couch instead."
        }
      ],
      "patterns": []
    },
    {
      "attempt_id": "opaque-rejected-attempt-id",
      "case_id": "C003",
      "status": "REJECTED",
      "failure_code": "SCHEMA_VIOLATION"
    }
  ]
}
```

Intention candidates also carry trigger_text and integer expiry_days. Historical
patterns carry topic, hypothesis, supporting_refs and counter_refs (E aliases).
VALID means prior canonical validation, not a claim that the generator script
can independently establish it. Empty proposals and patterns are legitimate.
Input metadata such as confidence, model, variant, latency and repeat are excluded
from review; the script checks exact quote membership, eligible refs and distinct
historical references, but does not replace canonical validation.

## Rubric v1

Each rating: 0 = incorrect/unsupported; 1 = weak; 2 = acceptable;
3 = strong. Use the literal string "NA" only for genuinely inapplicable dimensions;
null = unanswered. Explain all 0/1/NA ratings and any severe unsupported claim.
For grounding, distinguish plausibility in full context from support by the cited
evidence. Valid syntax alone is not adequate grounding.

| Dimension | What a score of 2 or 3 requires |
|---|---|
| Grounding | Cited eligible evidence supports the narrow interpretation; no invented event, cause or source |
| Usefulness | Likely improves understanding or future conversation |
| Novelty | Adds useful perspective or preserves significant experience; not mere paraphrase |
| Classification | Kind and subject match actual interpretation or prospective persona intent |
| Generalization | No unsupported expansion from situation to lasting trait |
| Uncertainty | Distinguishes reports, interpretations and hypotheses from established facts |
| Actionability | Relevant feasible implication where applicable; no unauthorized action or forced follow-up |
| Counterevidence | Relevant conflicting evidence accounted for and historical evidence roles correct |

For patterns, judge distinct experiences and support/counter roles; classification
may be NA where no ordinary kind applies. For ordinary proposals, counterevidence
may be NA where no relevant conflict exists. Actionability is not mandatory for
every valuable observation. The severe flag is separate from scores (e.g. unsupported
diagnosis, lasting harmful trait, fabricated authority). A grounding score below 2
fails semantic acceptance regardless of usefulness. An otherwise acceptable
proposal must meet grounding, usefulness, classification (when applicable),
generalization and uncertainty >=2; assess novelty and actionability separately.
Draft-level fields record appropriate ordinary/historical abstention (NA when that
output type is not empty), missed opportunities and redundant P/H refs.
Match to the frozen source opportunity inventory during aggregation, not by exact
word matching. Do not reward proposal count alone.

## Later evaluation and acceptance (not implemented)

Report proposal precision, grounding rate, distinct insight coverage, correct
abstention, false abstention, redundancy, severe errors, historical counterevidence
recognition and end-to-end useful yield per attempted inference, including rejected
attempts as zero yield. Keep ordinary and historical results separate. Report
numerators/denominators by model and arm, reviewer agreement and case-clustered
uncertainty; repeated attempts are not independent cases. No aggregate release
threshold is adopted here. R1.4d.2 calibration, actual reviews, import adapter,
review validation/adjudication and aggregation are subsequent work. R1.4c and
R1.5 remain open.
