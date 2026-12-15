# P3.5-ADM-5A — Persona state and observed history

Baseline: `60669946d7337dd43292e1f384ffb047b77952d2` (merged #315).
Scope: DBG-E1–E4 and E10 in P35_ADM_Development_Plan_v1. The existing
F2b private projections, owner evidence policies and ADM-3A/4A audited
read boundary remain authoritative.

| Requirement | Implemented evidence | Regression evidence |
|---|---|---|
| DBG-E1 | Chart exact retained eligible mood head and current owner-decayed projection, with versions and times; categorical retained intended reaction hints and explicit gaps, acknowledged delivery distinct from expression. | Actual owner state and actual committed reaction, source withdrawal, missing-sample frontend contracts. |
| DBG-E2 | Current eligible tentative user-affect estimate, stored uncalibrated confidence, appraisal/source/event provenance, expiry and review version; historical appraisal application/contribution and source eligibility. | Actual self-report appraisal and withdrawal; exact private consent. |
| DBG-E3 | Current recorded interaction count, familiarity, effective rapport, active explicit preferences, actual interaction events and qualified preference predecessor/revision history. | Actual adjacent interaction counts, preference update and prior-source withdrawal. |
| DBG-E4 | Bounded stored reflection metadata and consent-gated eligible persisted content, kind, review, confidence, source turn, producer and processed-through sequence. | Actual Cognitive worker hypotheses/intentions, rejection, evidence invalidation and no extra inference. |
| DBG-E10 | Owner event history, exact retained predecessor/next versions and status, adjacent count and fixed-enum preference value pairs with provenance; no reconstructed old value. | Actual preference revision and administrative reflection rejection, keyset and unknown-value checks. |

## Ownership and UI

Connect an existing scoped inspection session and open Persona state:
Emotion & affect, Relationship or Cognitive reflections. Metadata reads
show the stored owner heads and recorded event history independently of
private permission. Reflection metadata includes exact evidence turn,
producer operation and related reflection IDs. Use the existing
`inspection_views._page`, `private_inspection._emotion`,
`_relationship`, `_fixed_page` and their domain-owned currentness
rules. No new model execution, replay of inference, state write,
scheduler change, mutation, dependency, migration or history store.

The mood chart uses at most the eligible numeric head actually retained
in persona_emotion_state and the owner-projected mood at read time.
The stored head is returned only if its revision is still evidence
qualified; a changed version during projection is rejected. The stored
sample has actual recorded update time and source time; the projected
point is distinct and not a historic persisted value. No interpolation,
extrapolated timeline or invented baseline sample. On an empty scope,
the owner baseline is a current projection, not evidence that prior mood
was observed. Historical appraisal records expose their recorded
application and mood-contribution flags, and exact prior appraisal
revision only if retained. Older numeric mood samples are NOT_RECORDED.

Response reaction history is a categorical time plot and fixed table
of recent committed response rows; an absent or source-ineligible
hint is a gap. Apply the same raw-source/response-lineage eligibility
predicates as F2b; do not make an older hint the current reaction.
AFFECT-only access does not release response text, user quote or
subjective reasoning. Recorded intended reaction guidance is not
measured expression; delivery acknowledgement is not proof of expressed
emotion. Expression remains NOT_RECORDED. The current user estimate
comes from the existing candidate-first owner suppression/expiry rules;
only the current eligible label and confidence are displayed, never a
verified user emotion. Historical appraisal signal labels are withheld
for ineligible sources; old estimates are not revived after expiry,
correction, dismissal or withdrawal.

Relationship values reuse current owner-qualified rapport, interaction
count and familiarity. A historical interaction-count transition needs
two adjacent retained count values from the actual relationship event
stream, each source-eligible, with consecutive count values; no
subtraction from current aggregate to invent a predecessor. The oldest
or missing/withdrawn predecessor remains unknown. Preference history
metadata exposes exact prior revision, status and event ID for the same
slot. The private active preference page may show a retained previous
value only for the fixed RESPONSE_LENGTH, EMOJI_USE or PROACTIVE_MESSAGES
enum, with an active current slot, both exact adjacent revisions active
and both sources eligible by the owner's dialogue-source policy. Old
value is historical, not fallback current guidance. Removed slots,
historical free-text topic scopes and withdrawn predecessor values are
not exposed as private values. Numeric historical rapport/familiarity
values are NOT_RECORDED.

Cognition uses actual persisted MODEL_INTERPRETED proposals; a
hypothesis, conclusion or intention is not a verified fact or execution
grant. Rejected, superseded or evidence-ineligible content is withheld
by the existing F2b lineage predicate. No raw hidden model reasoning,
generated explanation or historical private fallback. Evidence quote,
content fingerprint, arbitrary payload and raw model output remain
excluded. Remediation and authenticated rejection/dismissal events use
actual retained owner receipt versions; missing predecessor values
remain unknown. Event history is limited to fixed owner event types,
scoped to the instance, ordered by recorded time and ID; stream
sequence is local to the event's stream, not global execution ordering.
A retained historical observation is not current source eligibility.

## API and private display

- POST /api/v1/admin/persona-state/history: fixed AFFECT, RELATIONSHIP,
  COGNITION domain; 32-record timestamp/UUID keyset and nullable head.
- POST /api/v1/admin/persona-state/reflections: 32 stored metadata rows,
  timestamp/UUID keyset.
- GET /api/v1/admin/persona-state/affect: exact READ_PRIVATE/AFFECT,
  at most 32 appraisals and 32 response samples; current qualified
  owner mood and estimate, not private conversation content.
- GET /api/v1/admin/persona-state/relationship: exact
  READ_PRIVATE/RELATIONSHIP, at most 16 active preferences and
  32 interactions (one predecessor sentinel).
- POST /api/v1/admin/persona-state/reflections/private: exact
  READ_PRIVATE/COGNITION, 16-row keyset of F2b qualified projections.
- POST /api/v1/admin/persona-state/access: exact content-class
  reauthorization and current evidence revision/deadline check, no
  content or extended display authority.

Use the existing same-origin/Host/CSRF/no-store browser boundary,
four concurrent inspection reads, audited exact-session and scope
checks, late historical read fence and post-read browser-handle check.
Private query timeouts are five-second statements and two-second locks.
Recheck actual consent and session expiry after the query. Current
cue, qualified stored sample and retained response lineage expiry
tighten the shared historical expiry fence where represented.
No owner locks during network I/O; no private export or browser
persistence. Extra fields and unknown domains are rejected.
Metadata uses live-bound consent when the session has private consent.

Metadata refresh is explicit, with five-second lightweight access checks.
A user explicitly opens one private projection; no automatic private
content refetch. Maximum 30-second display, shortened by the returned
evidence expiry deadline and conservatively reduced by elapsed request
time. Every five seconds, reauthorize exact content class and observed
evidence revision/deadline without rebuilding private content. Clear on
failure, expired display, hidden tab, navigation, page change, refresh,
logout or scope change. This limits stale browser presentation; it is
not a guarantee that a recipient cannot copy already disclosed data.
Owner values are snapshots as of the observed time; concurrent reads
can see different owner versions. No reconstruction of old values.

## Validation / rollback

```sh
pytest -q tests/test_admin_persona_state.py \
  tests/test_p35_f2b_private_diagnostics.py tests/test_p35_f5d_private_admin.py \
  tests/test_phase2_affect.py tests/test_phase2_cognition.py \
  tests/test_admin_turns.py
cd dashboard
npm test
npm run build
```

Local Node v22.16.0: all three new frontend helper tests passed.
Targeted strict TypeScript 5.8.3 check passed (NodeNext,
ES2022, allowImportingTsExtensions, local Node types). Verified exact
Git blobs `6ac826473dcbddc64af1734f5443198802e34bf3` (persona_state.ts)
and `89af42477a95b2b4011abdcd7e787f249db50a8e` (persona_state.test.ts)
at `af7831ec3312385a6ca0a262a9995488d1649432`; unchanged by later
backend/test/docs commits. Full checkout failed GitHub DNS and local
Psycopg/React build dependencies are unavailable. New PostgreSQL/HTTP
tests, full dashboard build and manual browser/host checks pending.
No production DB or actual provider calls.

Rollback: no migration. Revert additive read adapters, dashboard and
tests, restart launcher deliberately. No retained owner history modified.
Disposition: implementation candidate, acceptance BLOCKED pending
exact-head CI and browser/host evidence. No full numeric time-series
history or measured expression is available; these gaps are explicit
rather than a new retention obligation. No independent gate closure.
Next ADM-5B (DBG-E5–E9).
