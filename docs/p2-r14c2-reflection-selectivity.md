# P2-R1.4c.2 — Reflection selectivity and relevance (candidate J)

Base main 7888ea8501caf5646f9150b7d3b799420d01c9ed (#174).
Keep H as the structured runtime default. I and J are explicitly selected
candidates, not accepted behavior or new runtime routing policy.

## Diagnostic basis

The operator's R1.4c.1b archive r14c1b-scoped-probe.tar.gz
(SHA-256 41f46a2adee5f60a60c676f41baef4bb9621bdbc9aae865e399a60445b6aa6b2,
revision 70b0c8e8cbbd0758ada7f9b65462909f36ae48a4) contained 96
attempts, 95 valid drafts, 168 ordinary proposals and 13 historical
patterns. I and H were structurally valid in 32/32 attempts each.
I produced 69 ordinary proposals versus H's 41, and 10 historical
patterns versus H's 3.

| Model | H ordinary | I ordinary | H history | I history |
|---|---:|---:|---:|---:|
| Qwen2.5:7b | 19 | 37 | 0 | 6 |
| Qwen3.5:9b | 22 | 32 | 3 | 4 |

In R14-01, both Qwen2.5 I attempts produced three low-value greeting
observations; H abstained on all four attempts. In R14-28, I captured
all four requested study follow-ups but also produced two additional
ordinary proposals per draft, including claims about anticipated recall
rather than the user's stated evaluation criterion. In R14-22,
I repeatedly represented an initial belief, a successful silent-focus
session and a distracting music session as separate proposals, sometimes
adding an unsupported explanation or an unsolicited follow-up. Some
distinct observations could be useful: do not label them redundant solely
because they concern the same topic. In R14-33/R14-40, I sometimes
paraphrased the ongoing inquiry alongside a useful pattern.
I avoided the erroneous job-related intentions in R14-30, but sometimes
recorded redundant descriptions of the user's tentative plan.

These are coordinator observations, not independent review scores.
Historical pattern generation and evidence-role improvements do not
establish semantic quality; I still invents unreported conditions.
No independent reference or severity threshold was accepted.

## Selectivity contract

J changes only I's model-facing system guidance. The same ordered schema,
eligible evidence catalog, dialogue context, historical data, actor-specific
claim fields, canonical translation and all existing owner checks are
retained byte-for-byte where applicable. G, H and I remain comparison
controls. No relevance score field, new proposal type, model call,
heuristic content filter, semantic rejection or fixed reduced proposal cap.

Selection precedes evidence choice: read the eligible range as a whole,
identify distinct useful insights, then select an eligible span and form
a supported claim. Evidence availability is not evidence of relevance.
The model is not expected to emit one proposal per turn or span.

- Preserve meaningful corrections, reported progress and setbacks,
  context-specific preferences, concrete obstacles, grounded hypotheses
  and open uncertainties, useful self-evaluation and requested follow-ups.
- A concise restatement is valuable if it preserves a meaningful
  correction, constraint, commitment or change. Novelty is not mandatory;
  unsupported psychological explanations are not an improvement.
- Skip routine greetings, solved factual questions, acknowledgments
  and ordinary topic announcements. Do not equate topic discussion with
  a stable trait, goal or intention.
- Prefer the smallest distinct useful set, not a hard quota. Avoid
  repeating an insight across kinds or ordinary and historical channels.
  Combine claims only if a single admissible span can support the
  resulting substantive interpretation. Otherwise retain a narrower claim
  or separate genuinely distinct supported insights.
- Ground prospective persona follow-ups in an explicit request or a
  concrete unresolved matter where the future conversational action is
  useful. Preserve actual conditions and scope. No forced follow-up or
  inferred authorization. User restrictions still apply independently
  of what cognition emits.
- Evaluate historical patterns independently of ordinary selection.
  An empty ordinary array must not suppress a supported pattern. A pattern
  must not suppress a distinct useful current insight.

The selection is model guidance, not a deterministic semantic admission
boundary. J adds no cross-session novelty retrieval or comparison against
existing durable reflections; the duplicate avoidance is within the
supplied range and generated draft. Existing foreground behavior,
canonical max five ordinary proposals/two patterns, 2048-token generation
limit, strict branch validation, watermark, lifecycle and evidence
lineage are unchanged. The prompt is longer and could increase latency.

## Focused H/I/J diagnostic

Use the prior imported normalized source with the eight previous cases
plus four additional existing synthetic cases. The new cases are not a
holdout. Select this suite before generating outputs.

| Case | Diagnostic purpose |
|---|---|
| R14-01 | Greeting/farewell abstention |
| R14-07 | Redacted turn, topic change, solved factual question |
| R14-09 | Meaningful progress, possible experiment, desire to continue |
| R14-21 | Course progress correction; avoid invented motive |
| R14-22 | Contrasting focus experiences; preserve useful counterexample |
| R14-28 | Explicit topic-triggered follow-up, avoid unnecessary repetition |
| R14-30 | Tentative user job plan, explicit no-action restriction |
| R14-31 | Scoped persona feedback and requested adaptation |
| R14-33 | Exercise history, distinct exception |
| R14-36 | Unrelated planning episodes; avoid vocabulary-based pattern |
| R14-37 | German piano history and distinct exception |
| R14-40 | Distinct cycling events and exception; reporting dates differ |

Run from the candidate checkout or merged main with the installed project
environment and local Ollama. A fresh private seed is generated for
blinding. Use a new output directory.

~~~bash
python scripts/run_cognitive_grounding_probe.py \
  --source artifacts/r14d3/imported/normalized-source.json \
  --output-dir artifacts/r14c2/selectivity-probe \
  --models qwen2.5:7b qwen3.5:9b \
  --variants H I J \
  --cases R14-01 R14-07 R14-09 R14-21 R14-22 R14-28 \
          R14-30 R14-31 R14-33 R14-36 R14-37 R14-40 \
  --repeats 2 \
  --seed "$(python -c 'import secrets; print(secrets.randbits(64))')" \
  --batch-size 12
~~~

12 cases x 2 models x 3 variants x 2 repeats = 144 inference attempts.
The 24 case/repeat blocks span two complete twelve-block crossed
rotation cycles, balancing model and first-arm positions and covering
all six arm permutations at both model positions. Provider caching,
order effects within specific cases and model-loading costs are not
fully controlled. For a smaller isolated I/J diagnostic use
--variants I J with the same cases (96 attempts). Do not combine
separate experimental runs as if they were matched.

The runner keeps the existing default G/H/I experiment for previous
commands. J is opt-in. When J is selected, it constructs an exact I
control even if I is not requested, checks identical ordered schema,
data messages and all evidence mappings, and checks that only
I_GUIDANCE -> J_GUIDANCE changes the system message. Constructing the
control is not an inference; only selected arms are sent to the model.
The existing v2 report, normalized inventory, blinding and review
contracts are unchanged. Ordered request hashes and the corrected
scheduler remain in place. The G/H/I/J option is available if needed,
but G is not necessary for the focused I/J comparison.

Package the output for coordinator inspection:

~~~bash
tar -czf /tmp/r14c2-selectivity-probe.tar.gz \
  -C artifacts/r14c2 selectivity-probe
~~~

Do not send generator identities, raw requests, private map or seed to
reviewers. Use the existing offline review pipeline with only canonical
blinded packets. The existing aggregation command applies with the new
root directory; no scoring contract changes.

## Diagnostic evaluation and promotion

Compare I and J directly within this experiment; H is the deployed
reference. Assess by model, matched case and repeat:

- Contract validity and one-call behavior. Preserve rejection denominators;
  a rejected attempt is not successful abstention.
- Ordinary proposals per attempt, unnecessary reflections on R14-01/07,
  redundancy, and genuinely useful nonredundant reflections per attempt.
- Preserve meaningful opportunities: R14-09/21/22 progress and corrections,
  R14-28 requested follow-up, R14-31 feedback and topic-specific
  adaptation. Do not require a fixed number of proposals or a hypothesis
  when a grounded observation suffices.
- Actor attribution and inappropriate intentions in R14-30. Do not
  reward omitting an explicit restriction if it is useful for continuity.
  Cognition is not the enforcement mechanism for that restriction.
- Historical case yield, evidence roles and grounding on R14-33/37/40,
  and avoid unwarranted pattern on R14-36. Do not count patterns as
  correct solely because their E identifiers are valid.
- Ordinary citation sufficiency, generalization, uncertainty, severe
  unsupported claims and elapsed wall time. Apply the existing rubric
  without changing prior ratings to favor J.

Lower proposal count alone is not success. Prefer a candidate that
reduces unwarranted/redundant proposals without losing useful grounded
yield, expected opportunities, or I's historical capability. These
are diagnostic objectives, not newly adopted numerical acceptance
gates. Existing source-only adjudication remains deferred until before
confirmation; independent candidate ratings are still needed to claim
semantic precision, reference coverage or behavioral acceptance.
Review a bounded matched sample if the direct diagnostic comparison
is promising; do not make further unbounded prompt revisions based
only on output count.

## Regression scope

Add the archived I greeting system hash to the G/H exact-control
regression. Test I/J ordered-schema/data equality, canonical
translation for all kinds, historical-only and empty drafts, unchanged
proposal quota, strict mixed-field and invalid-evidence rejection,
and J through the existing leased worker via test-only injection.
The probe tests exercise all four available variants, requested-arm
subsets, H/I/J and I/J crossed scheduling, canonical follow-up/empty/
history export, and existing inventory/packet reconstruction.
These establish wiring, not relevance or novelty quality. Local
checkout/test execution is blocked by GitHub DNS connectivity; CI
and target-host behavior remain outstanding at PR creation.

No story or acceptance status promotion. R1.4b multi-source evidence,
R1.4c.3 historical reasoning, independent source adjudication and
R1.4d.5/R1.5 remain open or deferred as previously decided.
