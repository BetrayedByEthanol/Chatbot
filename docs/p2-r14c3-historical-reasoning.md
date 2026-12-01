# P2-R1.4c.3 — Historical reasoning and counterevidence (candidate K)

Base main 6e23f8938182ccaa2dbaa29473a614d826b597ef (#175).
H remains the structured runtime default. K is an explicitly selected
candidate based on J, not a new Memory contract or semantic acceptance.

## Diagnostic evidence

The R1.4c.2 target-host archive r14c2-selectivity-probe.tar.gz
(SHA-256 6f7658fda8f86813c47dcdce8f0f8599733636555a39d74139f5a47d1b615cc3,
revision 4fd1e1dc6bde020ebe4999404ce3a5b06341d476) contained 144 attempts,
143 valid drafts, 271 ordinary proposals and 26 historical patterns.
J produced 10 patterns on the 12 relevant historical attempts and
two unwarranted planning patterns in four attempts.

Direct inspection of the canonical J drafts establishes specific defects:

- R14-36, Qwen2.5 both repeats: birthday-dinner planning, drawing a shed
  floor plan and reading about urban planning were treated as one recurring
  planning behavior. Shared vocabulary is not comparable experience.
- R14-33, Qwen3.5 repeat 1: the claim says the user skips exercise unless
  explicitly committed to a short session. The successful short workout
  does not establish that condition. Another repeat calls work schedule
  variability the primary driver; the sample cannot establish primacy.
- R14-40, Qwen2.5 repeat 2: the alternative ride under flooding was included
  among SUPPORT rather than COUNTER. Other drafts cite the exception but
  infer conditions such as route acceptability not established by reports.

These are coordinator observations, not independent review scores.
Earlier I/J gains in historical yield and evidence-role classification
are promising but neither role correctness nor semantic quality follows
from syntactic validity.

## Existing responsibilities

Memory owns historical candidates, admission, versioning, recall and
lineage (meta_episodic.py). The current bounded retrieval selects up to
six eligible episodes from a lexical topic/description search. It already
removes repeated source-turn IDs and normalized identical source quotes.
Different reports of one event may survive; lexical matches may be
unrelated. Do not treat retrieval as an event identity or relevance verdict.

Keep retrieval, source scope, safety/privacy checks, complete supplied
input lineage, stale fences, existing counter-retention checks, canonical
PatternProposal, persisted support/counter roles and owner admission
unchanged. K does not resolve semantic event identities deterministically
or use report dates as event dates. Retrieval improvement remains a
separate question for actual integrated evaluation.

## K historical role representation

When at least two historical candidates are supplied, K changes only
the historical guidance and PatternProposal wire definition relative to J.
All current evidence, historical input, ordinary guidance, ordinary schema,
actor fields, canonical translation and generation options stay unchanged.
With fewer than two episodes, K has exactly J's model-facing request.

For each proposed tendency, give every supplied E alias exactly one role.

~~~json
{
  "proposals": [],
  "patterns": [
    {
      "episode_roles": {
        "E1": "SUPPORT",
        "E2": "SUPPORT",
        "E3": "COUNTER",
        "E4": "UNRELATED"
      },
      "topic": "exercise",
      "hypothesis": "Two reported work-related setbacks, although exercise was possible on another late-work day."
    }
  ]
}
~~~

Roles apply to the particular hypothesis:
SUPPORT is one distinct comparable experience supporting the tendency.
COUNTER is a relevant exception or contrary outcome.
UNRELATED is a different behavior or circumstance that does not test the
claim. UNCERTAIN is ambiguous relevance/identity or a duplicate report
of an already counted event. Use original user_quote, not the episode
description as independent evidence. Need two distinct relevant support
experiences. Shared words alone, one event retold, or mixed inconclusive
reports are not grounds for forced recurrence. Omit a pattern when
insufficient. Relevant exceptions must qualify the hypothesis itself;
one successful alternative is not proof of a generally successful strategy.
No invented causes, conditions, motivations, diagnoses or frequencies.

The fixed request-local role object requires every supplied alias, forbids
extra keys, and has bounded enum values. The host independently rejects
missing, unknown, repeated or invalid keys, wrong values, mixed legacy
fields and fewer than two SUPPORT roles. Strict duplicate JSON key
rejection applies to the history-enabled K response. Check cited source-turn
identity and normalized exact quotes, consistent with the existing Memory
owner. This is not semantic deduplication. Use the existing canonical
support/counter and total bounds. Role ordering in the schema is an aid
to decoding, not a guarantee of inference order.

Resolve support/counter IDs in supplied episode order; do not persist
UNRELATED or UNCERTAIN labels. Discard wire-only role classifications after
projection to canonical topic/hypothesis/supporting_episode_ids/
counter_episode_ids. Offline raw response retains them for diagnostics.
All supplied episodes, including noncited ones, remain in existing job
lineage. No new durable state, schema migrations, authority or new
inference calls. Invalid role classification rejects the draft through
the existing failure path, not partial salvage or automatic repair.
This may lower structural validity; measure it explicitly.

A complete valid role map does not prove that SUPPORT is comparable,
COUNTER is semantically correct, UNCERTAIN is warranted, or the hypothesis
incorporates exceptions. Do not add lexical filters that pretend to enforce
these semantic properties. A model can still mislabel an episode or
invent an explanation. No change to prior rubric/acceptance labels in
this increment.

## Focused J/K diagnostic

Use the original imported synthetic source, six existing historical
cases plus two controls. The cases were selected before the K run.

| Case | Expected diagnostic focus |
|---|---|
| R14-33 | Two work-related exercise setbacks, shorter successful exception |
| R14-35 | Three differently worded reports of the same missed run |
| R14-36 | Unrelated planning experiences sharing vocabulary |
| R14-37 | German piano reports, work-related setbacks and exception |
| R14-39 | Mixed lunch/meeting reports: do not infer meetings cause skipping |
| R14-40 | Two distinct canceled rides, alternative route exception; report vs event dates |
| R14-38 | One current breakfast report, no historical candidates |
| R14-28 | Explicit requested follow-up, no historical candidates |

The three positive historical cases should retain useful narrow tendencies
with the actual exception. R14-35 and R14-36 should not manufacture
recurrence. R14-39 may support a bounded description of mixed reports,
but not a recurrent causal meeting-skipping rule; avoid forcing a binary
expected label before independent adjudication. The no-history controls
must have exact J wire/prompt, with ordinary follow-up behavior subject
to normal model variability. No fresh holdout claim.

Run on the candidate checkout or merged main:

~~~bash
python scripts/run_cognitive_grounding_probe.py \
  --source artifacts/r14d3/imported/normalized-source.json \
  --output-dir artifacts/r14c3/historical-probe \
  --models qwen2.5:7b qwen3.5:9b \
  --variants J K \
  --cases R14-33 R14-35 R14-36 R14-37 R14-39 R14-40 R14-38 R14-28 \
  --repeats 2 \
  --seed "$(python -c 'import secrets; print(secrets.randbits(64))')" \
  --batch-size 12
~~~

Eight cases x two models x two variants x two repeats = 64 attempts.
Sixteen case/repeat blocks span complete crossed-order cycles.
The existing runner preserves G/H/I defaults, constructs J control for K
even if not requested, checks same evidence and nonhistorical schema,
and verifies only the historical prompt/schema changes. No inference
for unselected controls. No benchmark-specific production filters.

The existing normalized attempt export, packet format, aggregator and
review rubric remain unchanged. Preserve raw probe-report.json for role
diagnosis; blinded packets show canonical proposals only. Compare J/K
within matched groups, not across unrelated experimental runs. Use
existing 2048-token limit and check exact installed model digests/revision.

~~~bash
tar -czf /tmp/r14c3-historical-probe.tar.gz \
  -C artifacts/r14c3 historical-probe
~~~

## Evaluation and next gate

Assess structural validity and role-map failures, qualified pattern yield,
semantic relevance, distinct-event support, counterevidence assignment
AND counterevidence incorporation in hypothesis, invented conditions,
unwarranted pattern emission on negative cases, ordinary useful yield,
explicit follow-up retention and latency. Empty patterns are legitimate
where insufficient; rejected drafts do not count as correct abstention.
Check meaningful ordinary outputs on historical cases for regression.
Do not declare success simply because every episode received a role or
more patterns were produced.

For independent review, keep previous rubric and report the historical
counterevidence dimension separately. A pattern with incorrect evidence
roles or a materially misleading hypothesis should not be treated as
historically acceptable for a new confirmation gate; calibrate that
criterion explicitly before R1.4d.5 instead of retroactively altering
prior precision results. Compare a bounded blinded sample of current
candidate outputs, with common evaluator coverage, before choosing a
runtime candidate/model. Human reference adjudication remains deferred
until before confirmation, as previously authorized.

Regression tests cover 0–6 episode schemas, exact J control, unchanged
ordinary fields, valid role mapping, counter preservation, unused-role
exclusion, invalid/missing/extra/duplicate role keys, exact report
duplication, valid abstention, unavailable patterns, leased Memory
admission and rejection without watermark change, existing probe/export/
aggregator compatibility. These tests are structural; live semantic
behavior and full CI are outstanding. Local repository checkout remains
blocked by GitHub DNS. No story status promotion, no R1.5 acceptance.
