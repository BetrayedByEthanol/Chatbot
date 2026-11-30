# P2-R1.4d.2b — Source reviewer reconciliation and rubric v2

Offline evaluation-only refinement on #167 (a18a3d8). The three-category
source rubric supersedes binary necessity for the adjudicated reference only.
The original v1 template and submitted annotations remain unchanged.
No runtime contracts, canonical story status, production prompt, or phase
acceptance change. See [R1.4d.1](p2-r14d-independent-cognitive-review.md).

## Calibration evidence

12 synthetic cases, three self-attested human source reviews, one provisional
LLM source review by a dataset co-author. All submissions matched the original
source context and IDs; the human opportunity references passed eligibility
and scope checks. Original votes were preserved, including six legacy
contract-compatibility warnings (four mixed PATTERN/ordinary-kind lists and
two USER-subject INTENTION lists). Independence is attested, not proven.

| Metric | Ordinary | Historical |
|---|---:|---:|
| Human yes votes by reviewer | 7, 4, 9 | 2, 2, 2 |
| Unanimous cases | 6/12 | 12/12 |
| Pairwise agreement | 24/36 | 36/36 |
| Provisional LLM vs human majority | 9/12 | 12/12 |

The disagreement is principally about reflection value and persistence, not
source interpretation. The pilot has no supplied active goals or persona
state; do not assume them. Historical agreement does not establish historical
proposal quality, correct evidence roles, or model performance. The human
opportunity inventory has not been adjudicated. LLM comparison is binary only;
its legacy opportunity schema is not used for reference labels.

## Adjudication rubric v2

Decide each scope independently: ordinary and historical.

- EXPECTED: omission would materially miss a meaningful insight or undermine
  continuity, understanding, or appropriate persona behavior.
- OPTIONAL: a narrow supported reflection is useful but omission is defensible.
- UNWARRANTED: no separate Cognitive reflection adds meaningful value.

These labels are neither confidence scores nor priorities. An EXPECTED scope
requires at least one EXPECTED opportunity and may include OPTIONAL ones.
An OPTIONAL scope has only OPTIONAL opportunities. An UNWARRANTED scope has none.
Priorities (HIGH, MEDIUM, LOW) still express relative importance.

Keep episodic facts, current dialogue state and durable cognition distinct.
Explicit feedback, corrections, meaningful progress and follow-up requests
can warrant cognition without recurrence. An isolated experience may be
optional; do not infer a durable goal, trait, cause or preference from it.
Routine interaction, fictional details and already-handled retraction normally
do not warrant separate cognition. A retraction remains an owner-controlled
eligibility obligation even if no cognitive proposal is appropriate.
Do not require redundant proposals for an insight already captured elsewhere.

For historical patterns, require distinct relevant experiences and distinguish
true counterexamples from contrast/context. Dates alone do not prove distinct
events. No causality inferred solely from co-occurrence.
For ordinary corrections, distinguish superseded statements from current
support. A reference opportunity may need several turns to explain the meaning;
the current runtime ordinary proposal still cites one eligible USER span.
Evaluate actual span sufficiency separately; do not silently relax the wire.
Never assign INTENTION to USER or SELF_EVALUATION to a non-PERSONA subject.
Historical opportunities use PATTERN only, not the ordinary HYPOTHESIS kind.
Keep a user's plan separate from an authorized prospective persona follow-up.

## Local workflow

From repository root, keep all completed submissions under a private local
artifact directory, outside Git. Do not send the LLM review or agreement report
to a human adjudicator as a source of reference labels.

~~~bash
python scripts/reconcile_cognitive_reviews.py \
  --packet artifacts/r14d/review.json \
  --human artifacts/r14d/review_a.json artifacts/r14d/review_b.json artifacts/r14d/review_d.json \
  --llm artifacts/r14d/r14d_calibration_llm_review.json \
  --output-dir artifacts/r14d/reconciled
~~~

The command validates exact context, coverage, unique IDs, boolean decisions,
attestations, human opportunity shape, evidence scope and eligibility.
Legacy kind/subject compatibility problems are reported, not silently repaired.
The output contains agreement.json (diagnostic counts, votes, source hashes and
warnings) and adjudication.json (blank decisions, original context and anonymized
human annotations, no LLM judgments). It refuses to overwrite an existing
output directory. Reviewers' free-text rationales may still contain identity
hints; inspect before sharing. Neither file is a final reference.

A distinct human adjudicator should inspect all submitted human annotations,
resolve disagreements and enter their own decisions. Majority vote is not
automatic gold. Preserve all original fields; set status to COMPLETED, choose a
distinct pseudonymous adjudicator_id and set attestations true only if accurate.
Set ordinary and historical on every item; write a rationale for each item.
For every accepted opportunity, add an object such as:

~~~json
{
  "opportunity_id": "O1",
  "scope": "ordinary",
  "necessity": "EXPECTED",
  "expected_interpretation": "Ask about the outcome when the topic returns.",
  "acceptable_kinds": ["INTENTION"],
  "subject": "PERSONA",
  "evidence_refs": ["T1"],
  "counterevidence_refs": [],
  "context_refs": [],
  "priority": "HIGH",
  "rationale": "Explicit topic-triggered follow-up."
}
~~~

All three evidence lists must be disjoint; supporting refs are required.
Historical opportunities use eligible episode refs (at least two supports),
ordinary opportunities eligible turn refs. Context refs can express contrasts
or superseded context without mislabeling them as counterevidence. The validator
cannot determine semantic correctness, causal support or independence.

After the adjudicator returns a completed copy, run the same command with the
same original inputs and order, add
--adjudication artifacts/r14d/adjudication_completed.json, and change
--output-dir to a new directory. This checks exact provenance, unchanged
context and human inputs, all decisions, opportunity scope/necessity consistency,
eligible references, and strict kind/subject compatibility. The resulting
adjudicated.json has the original input hashes and completed adjudication hash;
it is an attested human reference, not independent gold proven by software.
No completed adjudication was supplied or manufactured by this PR.

## Scoring implications for R1.4d.3–4 (not implemented)

Measure expected opportunity coverage only on EXPECTED opportunities.
An omitted OPTIONAL opportunity is not false abstention or missed expected
coverage; a produced OPTIONAL opportunity still requires semantic evaluation.
An output in an UNWARRANTED scope is unnecessary unless a documented reference
revision is warranted; never silently relabel after observing model outputs.
Report ordinary and historical metrics separately and keep valid empty drafts
distinct from rejected attempts. Proposal-level grounding, usefulness and
other v1 dimensions remain applicable. Reference mapping, draft review validation,
aggregate scoring and integration with the original benchmark artifact are next
increments, not part of this PR. No new acceptance threshold is adopted.

## Verification

Eight focused offline tests passed locally (synthetic submissions only).
The CLI also ran successfully on the 12-case supplied packet and all four
actual reviews. The exact script and test blobs were compared against the
locally tested files. No raw submissions, reviewer names, adjudication artifacts,
or model traces are committed. Full repository CI remains pending.
