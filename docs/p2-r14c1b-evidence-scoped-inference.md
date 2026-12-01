# P2-R1.4c.1b — Evidence-scoped cognitive inference (candidate I)

Base main a82b9e677b04bacdbb2bf9291a374a99bcb4dd5d (#173).
H remains the structured runtime default. I is an explicitly selected
candidate for the existing structured request/resolve path and matched
offline probe; promotion requires review of real-model results. No new
production inference route, second call, model selector or fallback.

## Why this increment

The operator's R1.4c.1 target-host archive contained 64 valid attempts
(32 G, 32 H), 102 ordinary proposals and 10 historical patterns.
H reduced ordinary output from 55 to 47 and improved some correction
and greeting behavior, but retained unsupported substantive claims.
Direct inspection (not independent adjudication) identifies:

- R14-30 H Qwen2.5 attributed the user's tentative job application to
  the persona in both repeats.
- R14-33 H cited "I want to understand which conditions make it harder"
  for factual overtime/workout hypotheses supported, if at all, by episodes.
- R14-37 H attributed a German user piano-practice question to the persona,
  and in another repeat invented fatigue.
- R14-21 H inferred optimism bias from a correction that supplies no such cause.

A second issue was a scheduling bug: the previous alternating model
order and position-dependent arm order canceled each other. Every G/H
pair ran G first for Qwen2.5 and H first for Qwen3.5. The old timing
comparison is confounded by order/model-loading/caching. Preserve
the old report as diagnostic evidence; do not rewrite it.

## I wire representation

Keep G and H prompts, request representation, schema and resolver
behavior as exact controls. I changes the model-facing representation
and guidance together, so a G/H/I comparison estimates the package,
not each individual change.

Current input (illustrative structure):

~~~json
{
  "conversation_context_only": [
    {"turn_id":"T1","sequence":1,"user":"I finished chapter one.","assistant":"Good."}
  ],
  "current_claim_evidence": {
    "speaker":"USER",
    "allowed_output":"proposals",
    "spans":[{"evidence_ref":"T1-S1","turn_id":"T1","text":"I finished chapter one."}]
  }
}
~~~

The separate existing historical message retains historical_episode_data
and adds evidence_scope = patterns_only. Every eligible turn, delivered
assistant context, relevant attention marker, exact span and historical
episode remains available; no summarization or new retrieval. The flat
span catalog is derived from the same existing EvidenceSpan records.
Explicitly redact omitted turn user/assistant text in I. Context can
resolve references and identify corrections but is not a substitute for
substantive cited evidence. Historical data is not admissible ordinary
claim evidence. These labels help inference; a single model call still
sees all supplied data, so they are not an information-flow boundary.

The existing three disjoint kind branches and subject restrictions remain.
I puts evidence_ref, subject and kind before the claim text in schema
property and required-field order. This encourages evidence/actor-first
decoding, not a guarantee of JSON property order. Ordinary interpretations
and questions retain content. SELF_EVALUATION uses persona_assessment;
INTENTION uses persona_followup. The latter is a prospective conversational
act of the assistant, not a user's own plan or permission for an external
action. Both actor-specific fields preserve the canonical 1–600 character
bound. No new subject values or metadata. No extra fields, no mixed
legacy/new claim fields. A generic content field in an I intention or
self-evaluation is rejected, not repaired. I's prompt distinguishes the
actual user, interaction and assistant, including third-party reports.

The host validates the I branch, exact eligible span and snapshot,
restores the original UUID/quote, and renames the selected claim text
field to canonical content. The existing canonical parser, duplicate
checks, leases, lineage and owner fences remain authoritative. No new
persistent fields, source IDs, migrations, authorization, confidence
coercion or heuristic semantic filtering. A valid persona_followup
field may still contain an incorrect claim. Structural validation
does not establish actor correctness, entailment or historical roles.

## Matched target-host diagnostic

Use a tracked-clean checkout of this PR, the same imported normalized
synthetic source, exact installed candidate models and unchanged
2048-token limit/provider defaults. Default 8 cases x 2 models x
3 variants x 2 repeats = 96 attempts. Use a private seed rather than
reusing the published example for actual blinding.

~~~bash
python scripts/run_cognitive_grounding_probe.py \
  --source artifacts/r14d3/imported/normalized-source.json \
  --output-dir artifacts/r14c1b/scoped-probe \
  --models qwen2.5:7b qwen3.5:9b \
  --variants G H I \
  --repeats 2 \
  --seed 418731 \
  --batch-size 12
~~~

For a smaller H/I-only diagnostic, use --variants H I (64 attempts).
For exact full schedule cycles with all three variants and the eight
cases, --repeats 3 (144 attempts). Keep the selected arms, counts and
source frozen before inspecting outputs.

The v2 scheduler crosses model position with arm order using independent
rotation periods; over each len(models)*len(variants) blocks every
model has each arm first once at every model position. Alternate
direction across cycles. With the default two models and three arms,
a twelve-block cycle covers all six arm permutations at both model
positions for each model. The default sixteen blocks have a partial
cycle and residual imbalance; no claim of perfect balance, isolation
from caching or unbiased latency. Do not compare the old confounded
G/H wall times to this run as a speed improvement. Reports include
schedule version, block, zero-based model/arm positions and call index.

The runner reconstructs exact G/H controls, verifies I uses identical
source content, spans, eligibility and episode aliases, then exercises
the actual structured gateway, resolver, canonical parser and _checked.
It logs the original source-context digest across all arms, variant
specific system/schema/evidence hashes, ordered schema and reconstructed
ordered request hashes, exact detached outbound JSON and response text
when available, failure codes and elapsed wall time. One call per
attempt; no warm-up/repair calls, no database, no live retrieval or
owner admission. Model version/digests and checkout verified before
and after. All rejected attempts remain in the denominator.

The existing normalized attempt export and review packets are unchanged;
only canonical claim text enters the blinded candidate packets, not
I's wire field names. Keep exact original-source.json, probe-report.json,
normalized-source.json, normalized-attempts.json, inventory.json and
batches/PRIVATE_map.json private. Inspect the raw candidate prose for
accidental identity hints before sharing only review-NNN.json files.

Existing aggregator command (after complete reviews):

~~~bash
root=artifacts/r14c1b/scoped-probe
python scripts/aggregate_cognitive_reviews.py \
  --source "$root/normalized-source.json" \
  --attempts "$root/normalized-attempts.json" \
  --manifest "$root/inventory.json" \
  --original "$root/original-source.json" "$root/probe-report.json" \
  --batches "$root/batches" \
  --reviews "$root"/completed/*.json \
  --resamples 1000 \
  --output "$root/scoped-results.json"
~~~

The report version is p2-r14c1.grounding-probe.v2; v1 historical
reports are not modified. The aggregation manifest remains
p2-r14d.attempt-inventory.v1 with the selected variant inventory.

## Regression and promotion

Keep the exact measured G and H system prompt hash checks.
Tests cover identical eligible evidence/snapshot mappings, distinct
I scope projection, omitted-turn redaction, actor-specific schema
keys and canonical equality, invalid mixed keys, invalid subject,
unknown span, intention metadata, historical-only output, and stale
source rejection. The existing leased worker regression exercises I
via test-only injection through the real request and commit path,
including one call, intention, abstention and failure fences. Probe
tests cover all three arms, canonical follow-up export, rejected
attempts, existing inventory/packet reconstruction and the crossed
schedule. These are structural checks, not semantic acceptance.

Inspect actual generated claims before choosing the independent
review sample. Compare actor attribution, citation support,
historical-to-ordinary leakage, uncertainty, correct abstention,
ordinary/historical useful yield, and preservation of correction and
explicit follow-up controls. Require no structural regression in the
diagnostic; do not promote I merely for reduced output. No automatic
semantic acceptance threshold is adopted. Keep H default if the
candidate regresses or the evidence is inconclusive.

If I still fails materially, examine actual lost useful coverage and
whether bounded multi-source evidence (R1.4b), a different model or a
separate semantic verification step is justified; these are not part
of this increment. R1.4c.2 selectivity, R1.4c.3 historical reasoning,
human reference adjudication and R1.4d.5/R1.5 remain outstanding.
No roadmap or story acceptance status promotion.
