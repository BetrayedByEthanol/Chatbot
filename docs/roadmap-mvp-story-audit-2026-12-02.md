# Development roadmap, MVP and canonical story reconciliation

Review date: 2 December 2026. Reviewed main
`8452b83d455308d3934612d5cc3e43dc4e04a953` (merged #177).
This is a documentation and scoped implementation-evidence audit, not a
new architecture version, comprehensive code re-audit, release
certification or acceptance decision.

## Authority and audit method

- Primary: Persistent Persona Agent Architecture v2.5.1, 12 November
  2026 (SHA-256 `2a60948978f55ff655bdc7bec9006092723c3eb532ef6b36db9afee35d7718ca`),
  including confirmed PERS-ALIGN-01 and ALIGN-01, §§14–14.2 and MVP scope.
- Canonical requirements: reconciled master user-story backlog,
  22 November 2026 (SHA-256
  `cb2ed46b37f84673c9787146fb717ed9488bf77399155baa57d14be6eff78819`).
  Its 124 stories are the requirement inventory, not implementation status.
  Companion proposals and legacy verification candidates retain original
  authority; no implicit approval.
- Read the current roadmap, checklist, matrix and documentation consistency
  tests from the pinned main. Parsed the project master backlog and compared
  all 124 canonical IDs, phase, authority and phase-local priority with
  the matrix. Recomputed primary crosswalk counts and checked MVP primary
  entries against matrix classifications. Inspected selected current Cognitive,
  Goal, Procedure and session-review code and the corresponding milestone
  evidence. Verified representative merged PRs and their final-head workflow
  conclusions (#157, #164–166, #172, #176–177).
- Scope: complete inventory/traceability reconciliation, selected implementation
  reassessment and evidence/gate audit; not fresh criterion-by-criterion
  inspection of every owner, migration, test or requirement. Unreviewed
  classifications remain provisional. Fresh git ls-remote failed DNS;
  connector inspection and static cross-document checks are not execution
  of the repository tests. No new runtime or inference benchmark.

## Findings and reconciliations

| Finding | Disposition |
|---|---|
| All 124 canonical IDs, phase assignments, priority and authority match the master; all 124 primary work-package assignments and 43 initial MVP entries covered once | Preserve IDs, primary assignments, counts and seven phases |
| Main advanced from #150 to #177, but several status summaries describe earlier work as current | Refresh current baselines and add current evidence/decision section while preserving historical snapshots |
| 06D roadmap paragraph says US-050 M although current matrix records P | Correct to P; authorized local source search is implemented, external Task/Operation provider remains open |
| Current execution order still begins at F3 after F2.6 although F3, R1.1–3, candidate development and comparative review are merged | Record actual progress, operator's explicit deferral of R1.4d.5a and resulting dependent blockers; recommend next Phase 3 gap review |
| Historical candidate paragraphs say NOT RUN or CI pending despite later merged technical evidence | Keep dated historical records, label current superseding evidence clearly; do not rewrite historical result |
| H/I/J/K comparison is provisional and offline, not target-model runtime acceptance; #177 docs-only CI is not a new live run | Separate structural, semantic, integrated and deployment evidence; retain H default |
| US-043's statement that an expiring subjective view is not demonstrated predates F1.4 bounded projection | Correct evidence description, retain P and DEC-04 decision boundary |
| Matrix rows lack references to R1 typed/span candidate, historical-role work and later independent review/performance diagnostics | Add focused evidence references for affected rows, without promoting implementation or acceptance classifications |
| Phase 3 has substantial existing code and passing historical slice tests | Review six confirmed partial stories and applicable gap checkpoints before proposing new code; do not restart 06A–D |
| 20 GAP checkpoints and seven DEC groups are review/decision registers, not 20 + 32 additional mandatory stories | Preserve distinct authority, dispositions and primary mapping; record proposed review order only |

## Story coverage: recomputed current inventory

| Phase | Total | I / P / M | Confirmed or mixed | Confirmed or mixed I / P / M |
|---|---:|---|---:|---|
| 0 | 25 | 9 / 12 / 4 | 15 | 9 / 6 / 0 |
| 1 | 18 | 5 / 13 / 0 | 13 | 4 / 9 / 0 |
| 2 | 25 | 12 / 13 / 0 | 20 | 11 / 9 / 0 |
| 3 | 20 | 10 / 7 / 3 | 16 | 10 / 6 / 0 |
| 4 | 15 | 9 / 5 / 1 | 12 | 9 / 2 / 1 |
| 5 | 11 | 2 / 5 / 4 | 7 | 1 / 3 / 3 |
| 6 | 10 | 1 / 6 / 3 | 9 | 1 / 6 / 2 |
| Total | 124 | 48 / 61 / 15 | 92 | 45 / 41 / 6 |

| Authority | Stories | I / P / M |
|---|---:|---|
| Confirmed | 82 | 44 / 34 / 4 |
| Confirmed + proposed detail | 10 | 1 / 7 / 2 |
| Proposed | 31 | 3 / 19 / 9 |
| Proposed / deferred detail | 1 | 0 / 1 / 0 |

I is implemented core, P is partial, M is missing/not located in
the evidence inspected. These are not accepted-story percentages.
No classification changes in this audit: the #150-era counts remain
valid as the recorded classifications, and recent bounded work supports
existing categories rather than closing broader criteria. The initial
MVP has 28 confirmed/mixed stories (13 I, 15 P, 0 M), and 15 proposed-only
stories (1 I, 10 P, 4 M). All 28 acceptance checkboxes remain unchecked.

The six confirmed/mixed M rows are distinct from nine proposed-only M
rows. Their existing primary work packages and dependencies remain:

| Story | Missing confirmed core / remaining work |
|---|---|
| 068 (Phase 4) | Bounded authorized capability development; sandbox, registration, artifact review, reconciliation and least privilege before activation |
| 076 (Phase 5) | Authenticated Discord/Twitch participant and channel ingress without persona takeover |
| 119 (Phase 5, mixed) | Third-party participant isolation from private primary-user profile; additional retention details require decision |
| 116 (Phase 5) | Coordinated emotional voice/avatar expression using existing persona and response lifecycle |
| 081 (Phase 6) | Causally fenced regeneration; no implicit external-effect replay or undo |
| 107 (Phase 6) | Bounded periodic independent-evidence drift review; existing closed-range session review is not this capability |

Proposed-only M: 015/120/121 (DEC-03); 122 (DEC-01); 059/060/109/089
(DEC-05); 078 (DEC-07). Do not implement as mandatory just to reduce
M count. Necessary deployment privacy/safety protections still apply
independently of optional mechanism adoption.

## MVP versus later phases

Initial text MVP = Phase 0 + Phase 1. The historical MVP-05/06 labels
are continuation slices, not scope expansions. Later-phase technical
work can proceed on local synthetic cases with existing mandatory
owner/authorization checks; phase-exit dependencies and real-user
deployment controls cannot be bypassed.

| Gate | Bounded evidence | Current acceptance disposition |
|---|---|---|
| A (Phase 0) | Selected instance, transaction/outbox, permissions, idempotency, claims, recovery regressions | OPEN — criterion sign-off and applicability remain |
| B (Phase 1) | Real PostgreSQL/Ollama bounded clock/tool/restart and continuation path | OPEN — broader intent, repair, time, instruction, delivery and behavior |
| Q (initial conversational quality) | Historical target-model benchmark and review tooling; newer Cognitive diagnostic reviews address a different output | OPEN — Q01–Q08 agreed current corpus, model, independent review and target-host budget |
| D (deployment) | 07A local scoped authenticated text boundary, 07B1 inventory and 07B2 logical eligibility | BLOCKED for untrusted/real-user deployment pending applicable account/transport/provider/rate/permission/policy/lifecycle and operational checks |
| Phase 2 | Original five bounded compression/restart/concurrent-owner tests passed in #163 evidence; later Cognitive contract and selection improvements | Formal exit BLOCKED — broader cognition, affect, relevance, independent quality, target host and integrated acceptance |
| Phase 3 | Existing owner APIs, 06A–D bounded slices | OPEN, exit blocked by Phase 2 and remaining own criteria |
| Phases 4–6 | Existing bounded slices and regression/evaluation tools | OPEN, original dependencies preserved |

Do not treat unresolved R1.4d.5a as evidence that Q is complete or as
the only remaining MVP blocker. Q concerns delivered conversation, not
just Cognitive proposals. D is separate from the local synthetic
architecture gate. See the [current checklist](mvp-acceptance-checklist.md)
for individual confirmed criteria and applicable decisions.

## Deferred Cognitive confirmation — continuation checkpoint

The operator explicitly deferred P2-R1.4d.5a after source-only packet
preparation. Record the state rather than re-opening candidate tuning:

- R1.1–3 structured reliability, R1.4a.3 typed/span representation,
  R1.4c.1–3 H/I/J/K candidate development, and R1.4d.1–4e offline
  review preparation, aggregation and comparative diagnostic decision
  have merged implementation/record evidence. H remains runtime default;
  K/qwen3.5:9b is provisional confirmation candidate; I challenger.
- Calibration: original 12-case source packet and three human reviews
  reconciled; completed AI adjudication has human_adjudication=false.
  It is useful provisional input, not a frozen human reference.
  Independent human adjudicator approval remains outstanding.
- Fresh confirmation: 24 unlabeled synthetic cases received (12 ordinary,
  12 historical), source-only reviewer packet prepared. Authorship
  provenance/independence still unverified. Two independent human
  source reviews, separate adjudication and reference freeze outstanding.
- Private continuation artifacts (do not publish contents):
  calibration adjudication ZIP SHA-256
  `c9a71b8ca6db945c7fee65505d2e8b4b7c768088674fac6dfe5614139a07eca5`;
  confirmation source-review ZIP SHA-256
  `074228d7a3b5c064ea3eaf6efc6075e4b3b4cd47288e6755203c456c5d0e467a`;
  confirmation private-coordinator ZIP SHA-256
  `5b2d0e673da399a79bb839c1539a94e4f01b5437663123da4881245d5cf15bc2`.
- R1.4d.5b frozen matched H/I/K confirmation depends on 5a, agreement
  on exact model/settings, reviewers, corpus and thresholds before
  generation/unblinding. R1.5 integrated target-model acceptance still
  needs its owner and runtime evidence. Neither is accepted or waived.
- R1.4b multi-source ordinary grounding stays deferred pending residual
  evidence; do not reintroduce a new schema, retrieval route or extra
  inference solely to improve diagnostic counts. F3 held-out relevance,
  cross-range continuity, affect/expression, suitability overhead and
  wider lineage are separate residuals, not solved by H/I/J/K.

See [comparative candidate decision](p2-r14d4e-comparative-candidate-decision.md).

## Proposed next local development review: P3-F0

The existing Phase 3 primary work package is MVP-06 (16 confirmed stories).
P3-F0 is a proposed review increment within it, not a new architecture
phase or authorization to implement all subsequent features. The three
proposed-only M stories and one proposed-only P story remain DEC-05.

Current code anchors inspected:
[goal_conversation](../src/persona_agent/goal_conversation.py)
uses separate approval-pending candidates, exact delivered approval and
existing Goal commands; [goal_cycle](../src/persona_agent/goal_cycle.py)
uses read-only recurring progress over Task evidence and separately
approved task creation; [strategy_research](../src/persona_agent/strategy_research.py)
is local Knowledge-owner search and bounded comparison, explicitly no
external provider/admission; [procedure_guidance](../src/persona_agent/procedure_guidance.py)
uses pinned run/step evidence and delivered guidance, not automatic success.
Existing milestone docs and matrix pointers define the retained baseline.

| Review workstream | Primary confirmed residuals | What to establish before implementation |
|---|---|---|
| Goal capture, hierarchy, progress | 098, 047, 057 | Broader natural-language candidate scope and explicit approval; recursive bounded decomposition, dependency safety, actual evidence, unknown outcomes and correction-safe progress |
| Goal/strategy alignment and arbitration | 058; review I cores 046/048/049/051 | Approved objective preservation; distinguish competing outcomes from resource conflicts; valid strategy choice and evidence; no task authority from proposals |
| Procedure dialogue and composition | 100; review I cores 052–056/099 | Pinned steps, optional/conditional branches, interruption/resume, reusable composition, failure diagnosis and appropriate stable/parameterized/adaptive behavior |
| Research and adaptation | 050; review 049/056 and later 084 | Reuse existing saved-source route; define registered Task/Operation external-provider boundary and evidence/suitability, separate candidate selection, private method revisions and outcome evaluation |

Review all 16 confirmed Phase 3 stories against actual code/tests,
requirements and original §14 gate. The six P rows are 047, 050, 057,
058, 098, 100. Ten I rows are not accepted; review the criteria before
promoting them. GAP-01/03/10/11/16 checkpoints stay visible, especially
outcome-conflict arbitration and procedure composition/rollback.
DEC-05 remains an explicit decision, not a mandatory Phase 3 package.

Recommended ordering after the review: prioritize reproduced natural
goal and progress gaps, then alignment/strategy choice and procedural
continuity, then authorized research/adaptation. Derive the smallest
vertical increments from P3-F0 rather than prescribing new schemas or
rebuilding passed slices. External execution and general capability
development remain gated by their own authorization/provider/sandbox
contracts. Proposed implementation ordering can change based on code
evidence and operator review.

## Maintenance and verification

Current records: [roadmap](development-roadmap.md),
[MVP checklist](mvp-acceptance-checklist.md), [implementation matrix](user-story-implementation-matrix.md).
Preserve historical evidence sections and distinguish a current reviewed
main SHA from tested PR heads. Update affected story rows with actual
code/test/evidence and residual criterion at every merge, even if I/P/M
does not change. Maintain BASE regression. Run
`python -m pytest -q tests/test_documentation_consistency.py` and applicable
owner regressions. Add static checks for proposal decision membership,
all 20 gap definitions and phase-exit/acceptance ledger pointers;
these do not certify behavioral quality.

No runtime changes, new model runs, new story IDs, authority shifts,
phase reordering, accepted thresholds, or gate promotions. Local
checkout/tests blocked by GitHub DNS. Current scope is documentation
reconciliation; CI must verify repository-level consistency.
