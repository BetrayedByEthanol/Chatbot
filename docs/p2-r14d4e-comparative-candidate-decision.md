# P2-R1.4d.4e — Comparative Cognitive evaluation and provisional candidate decision

Decision date: 1 December 2026. Base main:
`34125c1e72ca5147bb6d7adc93fb5bde857aa3a4` (merged #176).
Operator authorized recording the R1.4d.4d comparison and provisional
selection. This is a source-free diagnostic evidence record, not a
runtime promotion, architecture amendment, semantic acceptance,
deployment approval or story status change.

## Decision

| Role | Candidate | Model |
|---|---|---|
| Primary confirmation candidate | K | qwen3.5:9b |
| Runtime baseline/control | H (existing default) | Existing configured runtime model; use matched qwen3.5:9b for primary comparison |
| Ordinary-reflection challenger | I | qwen3.5:9b |
| Historical development control | J | Retain exact implementation and evidence; no new tuning |

Keep both tested model tags available for diagnostics. Qwen2.5:7b is
not disqualified; model choice is provisional, with small denominators
and no hardware/quality acceptance decision. Prioritize a matched
same-model confirmation comparison of H/I/K. If a smaller model
is required for resource suitability, evaluate it on the frozen
confirmation protocol rather than extrapolating from these results.

K is J's relevance-first ordinary guidance plus explicit historical
episode roles. With fewer than two historical candidates it has J's
model-facing request. Its historical advantage does not establish
superiority for ordinary reflection or across all scenarios. I remains
a serious challenger because its useful ordinary yield was highest
in the H/I/J comparison. Do not silently combine I and K into a new
candidate or route models by task; that would be another unmeasured
variant. Retain H's runtime default and the existing model routing,
single-call, canonical validation, Memory owner and persistence
contracts. No further general prompt optimization before confirmation
unless a reproduced defect requires correction.

## Evidence provenance

Original target-host archives and the coordinator's selected sample
were inspected again for this record. The two original runs used
Ollama 0.40.17 and exact installed model digests:

- qwen2.5:7b: `845dbda0ea48ed749caafd9e6037047aa19acfcfd82e704d7ca97d631a0b697e`
- qwen3.5:9b: `56671c2ab9385f9cfcb404638e32cd62d88e3501d44822208363c010179a3c90`

| Run | Revision | Attempt inventory |
|---|---|---|
| R1.4c.2 selectivity | `4fd1e1dc6bde020ebe4999404ce3a5b06341d476` | 144 attempts, 143 valid, 271 ordinary, 26 historical |
| R1.4c.3 history | `c62c46ea4cf460e712c4cc73cb7e0bb772ebbe3a` | 64 attempts, 62 valid, 79 ordinary, 37 historical |

Artifact SHA-256 fingerprints (private operator/coordinator artifacts;
do not commit the underlying packets, seeds, maps, ratings or source
text to the public repository):

| Artifact | SHA-256 |
|---|---|
| r14c2-selectivity-probe.tar.gz | `6f7658fda8f86813c47dcdce8f0f8599733636555a39d74139f5a47d1b615cc3` |
| r14c3-historical-probe.tar.gz | `438ce060254ad70d77a0850da66d5f14756839b7a2d45c965d75f29a89321fc6` |
| r14d4d_comparative_review_packets.zip | `762e938cf96180dba18856f9491974ee22c8253ba5d528983aa56ee835983698` |
| PRIVATE_comparison_map.json | `89f56ffcf99504683ab41517651e79cf7a3da092fc802f8090f188f58212be5c` |
| reviews.zip | `b3cb0d12f1685ebc1539e448073e74798ebb0751e1ea87ee9679d16022599009` |
| r14d4d_validated_reviews.zip | `7d24e7bbc342ba18b45ab657ed398bb30ab9339db7c74d66a6335e1a602afa7d` |
| r14d4d_comparative_results.json | `6b68f04dd9792c2874b0e7057992c89c35ca3cd2af78a7783cf49e960261c5b5` |

The coordinator independently rechecked both archive hashes, manifests,
source/attempt/report digests, all 208 attempt identities, request/response
hashes, recorded one-call counts and schema hashes, and all 18 original
review packet hashes. Selected rows were matched to their original
attempt IDs, exact original review context/candidates, and six new
packet hashes. All twelve completed packets were checked for complete
draft/proposal coverage, unchanged context and proposals, permitted
ratings, abstention metadata, eligible evidence refs and rationales.
Core acceptance counts and intersections below were recomputed from
the two review streams, not inferred from proposal volume.

This was a separate local Python verification reproducing the repository
review contract, not execution of its full validator or aggregator CLI.
A current git ls-remote attempt failed to resolve github.com; repository
files were inspected through the GitHub connector. Archive checks
establish artifact consistency, not independent attestation of live
inference or fresh canonical parsing of every original response.

## Sample and review procedure

Two separate matched blocks (not a pooled experiment):

| Block | Cases | Arms | Matched groups | Attempts |
|---|---|---|---:|---:|
| Selectivity | R14-01, R14-21, R14-28, R14-31, R14-33 | H/I/J | 10 | 30 |
| Historical | R14-33, R14-35, R14-36, R14-37, R14-39, R14-40 | J/K | 12 | 24 |

One selected repeat per case/model, alternating repeat with randomized
initial parity per block, according to the recorded selection policy.
All arms of each group are retained, including two rejected attempts.
Cases were deliberately selected from previous diagnostic experiments;
selection is not a sealed holdout or proof of independence from earlier
inspection. The repeat rule did not select individual outputs by quality.
54 attempts, 52 valid drafts (including seven wholly empty), 81 ordinary
proposals and 23 historical patterns. Each of two LLM evaluator-family
streams (Claude, Gemini) rated the same six blinded packets: 104 draft
assessments and 208 proposal assessments total. Exact evaluator model
revisions and actual independence are not independently established.

Recovery: normalize reviewer IDs using the operator-provided file
attribution; extract the final JSON from one Gemini submission that
included a Python transcript, without executing that code. One Gemini
draft had a changed actor-bearing intention text; replace the whole
draft's ratings with the operator-supplied re-review of the original
candidate, not a silently repaired rating. The validated archive retains
correction and recovery provenance. Attestations are self-reported, not
proof of independence. No human adjudication is claimed.

## Metrics

Existing proposal acceptability: no severe unsupported claim and
grounding, usefulness, classification (historical NA permitted),
generalization and uncertainty all at least 2. Novelty, actionability
and counterevidence remain separate dimensions. A separate stricter
historical diagnostic requires acceptability and a numeric counterevidence
score at least 2, including assessment of distinct comparable events,
evidence roles and actual qualification of exceptions in the hypothesis.
Do not change the original semantic precision metric retroactively.

Consensus means both evaluators accept a proposal. Consensus useful
yield excludes proposals marked redundant by either evaluator; denominator
is every selected attempt, including rejected attempts as zero yield.
Scope abstention agreement concerns only valid drafts with that scope
empty, not rejected attempts or positive output. These are sample
descriptives, not statistically independent proposal observations or
release confidence intervals.

### H/I/J: ordinary reflection

Each arm has 10/10 valid attempts, five per model.

| Metric | H | I | J |
|---|---:|---:|---:|
| Ordinary proposals | 16 | 29 | 16 |
| Claude acceptable | 7/16 (43.8%) | 17/29 (58.6%) | 9/16 (56.3%) |
| Gemini acceptable | 9/16 (56.3%) | 17/29 (58.6%) | 10/16 (62.5%) |
| Both acceptable | 7/16 | 15/29 | 8/16 |
| Both acceptable, nonredundant | 6 | 14 | 7 |
| Consensus useful ordinary yield/attempt | 0.60 | 1.40 | 0.70 |
| Severe flags by either evaluator | 2 | 0 | 0 |
| Historical patterns | 1 | 1 | 2 |
| Strict consensus historical acceptance | 0/1 | 1/1 | 1/2 |

| Model (five attempts/arm) | H useful ordinary | I useful ordinary | J useful ordinary |
|---|---:|---:|---:|
| Qwen2.5 7B | 2/5 | 6/5 | 3/5 |
| Qwen3.5 9B | 4/5 | 8/5 | 4/5 |

Counts per attempt can exceed one. J suppresses both unnecessary and
useful ordinary proposals relative to I; the gain in Gemini precision
is not sufficient to establish overall improvement. I's output misses
some topic-specific feedback/follow-up opportunities (Claude reports two
missed ordinary opportunities, Gemini one; H/J zero in this block).
These are evaluator-reported missed opportunities, not coverage of a
frozen reference inventory.

### J/K: historical reasoning

Each arm has 11/12 valid attempts, one rejection (Qwen3.5) retained.
J and K results here are separate from the H/I/J block.

| Metric | J | K |
|---|---:|---:|
| Historical patterns | 10 | 9 |
| Claude acceptable | 1/10 | 5/9 |
| Gemini acceptable | 3/10 | 4/9 |
| Strict consensus historical acceptance | 1/10 | 4/9 |
| Strict consensus useful historical yield/attempt | 1/12 | 4/12 |
| Ordinary proposals | 8 | 12 |
| Consensus useful ordinary reflections | 4 | 6 |
| Severe flags by either evaluator | 0 | 0 |

| Model (six attempts/arm) | J valid | K valid | J strict consensus history | K strict consensus history |
|---|---:|---:|---:|---:|
| Qwen2.5 7B | 6/6 | 6/6 | 1/7 patterns | 2/6 patterns |
| Qwen3.5 9B | 5/6 | 5/6 | 0/3 patterns | 2/3 patterns |

K improves the strict historical diagnostic for both models. On
Qwen3.5 only three K patterns were reviewed; two were strictly accepted
by both evaluators, and one attempt was rejected. Its strict historical
yield is 2/6 attempted inferences, not 2/3 attempts. Qwen2.5 K also has
two strict consensus useful patterns across six attempts. Thus the
model recommendation is a provisional quality/confirmation preference,
not a demonstrated superior historical yield or suitability result.
K does not solve semantic event deduplication, unrelated experiences,
or unsupported causal/conditional inference.

### Agreement across the two blocks (not a candidate ranking)

47/104 both acceptable, 37/104 both unacceptable, 4/104 Claude only,
16/104 Gemini only. Binary acceptability agreement 84/104 = 80.8%.
Abstention agreement 46/48 = 95.8% (17/18 ordinary, 29/30 historical).
Severity agreement 102/104; two flags from Claude, none from Gemini.
Strict historical consensus acceptance 7/23; strict decision agreement
19/23. No human adjudication or frozen opportunity reference; agreement
does not establish accuracy. Prior historical four-family calibration
and this two-family sample use different selection and coverage, so do
not infer evaluator improvement from their agreement percentages.

## Remaining acceptance work

- **R1.4d.5a:** complete source-only human adjudication before candidate
  outputs are examined. Use the existing ternary EXPECTED/OPTIONAL/
  UNWARRANTED reference format and distinct evidence-backed opportunities,
  preserve truthful reviewer/adjudicator attestations, freeze reference
  and hashes. The 12-case calibration work and public 18-case confirmation
  candidate are not sealed independent confirmation data. Prefer fresh
  independently authored cases unseen during development, with positive
  and negative ordinary/historical opportunities, repeated-event controls,
  exceptions, corrections, scoped feedback, meaningful intentions,
  omitted sources and mundane conversations. If public candidate cases
  are used, disclose that limitation rather than labeling them independent
  holdout.
- **R1.4d.5b:** agree the exact candidate/model/digest, source, sampling,
  reviewer assignments, generation options and numerical acceptance
  gates before generation/unblinding. No numerical gate is adopted here.
  Use the existing source/reference/validated-review pipeline; add only
  the minimal support needed for a matched confirmation comparison and
  explicit opportunity matching. Compare K, I and H within one experiment,
  not by chaining the two diagnostic blocks. Independently rated proposals,
  reviewer disagreements and reference-linked coverage must accompany
  structural validity, severe-error counts, appropriate abstention,
  nonredundant useful yield, historical evidence roles/qualification and
  latency/resource results. Keep rejected attempts in denominators. Do
  not repeat prompt tuning on frozen confirmation cases.
- **R1.5:** real target-model integrated Cognitive Engine acceptance,
  including actual eligible retrieval and owner admission, complete
  source lineage, correction/withdrawal, cancellation/recovery,
  authorization, versioning, latency/contention and foreground response
  continuity. Distinguish provider/contract tests from semantic acceptance
  and integrated target-model results. Retain R1.4b multi-source evidence
  as deferred until justified by actual residual failures.

No gate, story status, runtime default or formal Phase 2 exit is
promoted by this record. Current comparison status:
`PROVISIONAL_DIAGNOSTIC_ONLY`; `semantic_accepted = null`.
See [candidate K](p2-r14c3-historical-reasoning.md),
[review rubric](p2-r14d-independent-cognitive-review.md) and
[candidate review contract](p2-r14d3-candidate-review.md).
