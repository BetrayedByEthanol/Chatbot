# P2-R1.4c.1 — Candidate H: semantic grounding

Base: main d54ac19133c54eda5e8c297ff086b9ab8f3ec9a5 (#172).
This increment changes the structured model-facing guidance only. It is
a candidate behavioral refinement, not semantic acceptance, a new owner,
or adoption of a multi-source persistence contract.

## Diagnostic evidence and decision

The historical G contract resolved all 108/108 structurally valid drafts.
The distributed review was provisional and evaluator severity differed.
The later shared calibration used 18 selected drafts / 33 proposals; after
excluding one altered proposal, 32 had comparable ratings from all four
evaluator families. Thirteen received grounding below 2 from all four,
including twelve ordinary proposals and one historical pattern.

Coordinator inspection of these unanimous failures found several distinct
mechanisms: episode-derived claims cited through a current question
(exercise, piano, cycling), a comparative strategy claim unsupported by
the cited evidence, invented motives (course completion, breakfast),
unjustified linkage of unrelated planning episodes, wrong actor (job
application, piano), and invented details or intentions. Merely adding
a second current-turn citation would not resolve these examples.
A disputed music/focus synthesis does illustrate the genuine limitation
of a one-span claim across several reports. Retain the single-span
contract now: prefer a useful narrower claim when the evidence cannot
support the broader synthesis. Reconsider R1.4b after the focused probe
and source-linked opportunity assessment demonstrate lost useful coverage.

This is a coordinator diagnosis, not an independently adjudicated reference
or a population estimate. Do not extrapolate the enriched sample's precision
or severity rates to live conversations. The historical pattern acceptance
rubric and evidence role semantics remain separate R1.4c.3/R1.4d work.

## Candidate behavior

H preserves all measured G guidance except its final ordinary-evidence
paragraph. Replace that paragraph with a grounding-first instruction:

- Choose an eligible user span before drafting. Context can resolve references
  and corrections, but not supply missing substantive claim evidence.
- Support the central actor, event, scope and proposed cause. Choose the
  whole eligible turn when a shorter span omits a qualification. Narrow or
  abstain when a claim requires evidence that cannot be represented.
- A historical inquiry is not evidence of the behavior being investigated.
  Supported recurring tendencies belong in the existing historical pattern
  channel. A current user report of a past event can still ground an
  ordinary observation.
- Hypotheses must have concrete evidence; hedging is not evidence.
  Questions must not presuppose invented causes or goals. Preserve the actor
  of user, third-party and persona reports.
- Keep useful corrections, explicit follow-ups and genuinely warranted
  tentative interpretations. Do not reward verbatim restatement or demand
  an output for every span.

The branch's structured_request default is H; explicit guidance_variant="G"
is the retained offline control. No new runtime config, gateway selection,
additional inference, repair call, schema field, source catalog, model
budget, database migration, canonical persistence or owner behavior changes.
The legacy UUID/quote text-only path is unchanged. Semantic sufficiency is
not deterministically established by a structurally valid citation. No
lexical-overlap filter, confidence coercion or heuristic rejection added.
H is not a semantic enforcement boundary.

## Focused paired diagnostic on the target host

Before promoting the candidate, compare G and H in the *same* checkout,
with the same installed candidate models and unchanged schema/evidence.
Do not rerun the previous D/F/G experimental adapter against today's
production structured_request; it used the earlier wire implementation.

From the candidate checkout with the project environment active, run:

~~~bash
python scripts/run_cognitive_grounding_probe.py \
  --source artifacts/r14d3/imported/normalized-source.json \
  --output-dir artifacts/r14c1/grounding-probe \
  --models qwen2.5:7b qwen3.5:9b \
  --repeats 2 \
  --seed 731829 \
  --batch-size 12
~~~

The default eight historical diagnostic cases (not a holdout) are
R14-01 greeting, R14-21 correction and motive speculation, R14-22
contrasting focus reports, R14-28 explicitly requested follow-up,
R14-30 undecided job plan/no authorization, R14-33 exercise history,
R14-37 German piano history and R14-40 distinct cycling experiences.
Two models x two arms x two repeats x eight cases = 64 attempted
inferences. Override --cases for other explicitly synthetic cases,
or --repeats 1 for a smaller pilot. Use a fresh private seed and
output directory for every experiment. Keep the candidate checkout
tracked-clean and the model tags/digests stable. Run from the installed
project virtual environment; the engine import requires Psycopg but
the probe does not connect to PostgreSQL.

The runner builds actual _messages and structured_request, verifies
G/H differ only in system guidance, executes one real structured
Ollama gateway call per attempt, and runs resolve_draft, _parse and
_checked. It preserves canonical normalized drafts and failed attempts.
It checks the checkout and Ollama version/model digests before and
after; captures exact synthetic outbound requests, response text
when available, hashes, elapsed time and failure codes. It does not
capture hidden reasoning or establish Memory-owner admission, actual
retrieval, durable commits, concurrent foreground behavior, or
provider token counts. It uses the normalized synthetic sources,
not the original historical experiment's runtime snapshot.

Outputs are self-contained in the new output directory:
original-source.json (exact input bytes), normalized-source.json
(selected cases), normalized-attempts.json, probe-report.json,
inventory.json, and batches/review-NNN.json plus PRIVATE_map.json.
The existing candidate-review preparation and aggregator enforce
the inventory and packet contracts. Review only the blank public
batches, not the report, original source, normalized attempts, seed,
or private map. Check packets for candidate prose identity hints.
Use the same rubric and the same reviewer stream across all batches
for the initial paired diagnostic; distributed scoring is supported
but risks evaluator confounding. Preserve truthful metadata. Never
change candidate content or silently repair ratings.

After receiving completed full reviews in completed/:

~~~bash
root=artifacts/r14c1/grounding-probe
python scripts/aggregate_cognitive_reviews.py \
  --source "$root/normalized-source.json" \
  --attempts "$root/normalized-attempts.json" \
  --manifest "$root/inventory.json" \
  --original "$root/original-source.json" "$root/probe-report.json" \
  --batches "$root/batches" \
  --reviews "$root"/completed/*.json \
  --resamples 1000 \
  --output "$root/grounding-results.json"
~~~

The probe writes the existing inventory/normalized-export format, not a
new semantic scoring system. No automatic labels or acceptance. The
private reports should stay outside version control.

## Diagnostic comparison and limits

Inspect ordinary grounding and semantic precision separately from
historical pattern metrics; compare useful nonredundant yield per
attempt, valid-draft coverage, correct/false abstention on reviewed
empty scopes, severity and elapsed time. The positive controls
(correction and explicit requested follow-up) should not disappear
simply because the prompt is more conservative. Inspect actor confusion
and unrelated historical citations directly. Treat fewer proposals
without useful yield/coverage as a regression, not success.
For these few repeated, enriched cases, paired differences are
descriptive only. No fixed acceptance thresholds are adopted by this
PR. Independent source adjudication and R1.4d.5 confirmation still
precede R1.5 integrated acceptance.

## Regression scope

Keep the measured G system prompt hash regression. New tests assert
H changes only system guidance, not the schema, span/episode maps,
user/assistant data, canonical translation or legacy text path. The
leased structured-gateway regression verifies H reaches the actual
outbound request with the original 2048 token budget and existing
lease/watermark behavior. Probe tests use a fake gateway and the
existing aggregator to verify matched requests, rejected attempts,
legitimate abstention, and exact review-compatible inventory.
These tests establish wiring and data integrity, not behavioral
grounding or actual model improvements. Live probe and CI verification
remain outstanding; no story status promotion.
