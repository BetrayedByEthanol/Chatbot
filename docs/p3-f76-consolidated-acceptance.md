# P3-F7.6 — Consolidated Phase 3 technical and behavioral acceptance

Date: 6 December 2026. **Acceptance candidate and evidence reconciliation, not formal Phase 3 exit.**

## 1. Baseline and evidence boundary

Authority: *Persistent Persona Agent Architecture v2.5.1*, §14, §§18.2–18.3, 21–23, PERS-ALIGN-01/ALIGN-01; *persona_v2_5_1_reconciled_master_backlog.md*, reconciled 22 November (124 canonical IDs). Read the confirmed Phase 3 criteria and architecture C07/C09/C10/C11, R09/R15/R16. Use F7's original G01–G08 worklist, not a new backlog or architecture. No DEC-05 adoption.

Pinned main [a18e27f](https://github.com/BetrayedByEthanol/Chatbot/commit/a18e27f6421f6bdd749d959ae07b07beaea099ee), merged [#217](https://github.com/BetrayedByEthanol/Chatbot/pull/217); exact tested head [4293a3d](https://github.com/BetrayedByEthanol/Chatbot/commit/4293a3dc351d7462307ba36176f65e22471547eb).

| Evidence | Observed result |
|---|---|
| [Phase 0, 47683338112](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/47683338112), job 146189203912 | SUCCESS; 3,649 passed, 12 skipped, 1 warning, 1,634.97 s. Isolated Phase 2 calibration/relevance/recovery/performance/predicate checks passed. No-driver contracts 5 passed; no-driver suite 1,491 passed, 575 skipped, 1 warning. |
| [Phase 1, 47683338190](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/47683338190), job 146189204030 | SUCCESS; real qwen2.5:0.5b four-turn transport, durable restart, tool/ACK; existing observational probes and Phase 4 drills. Four-turn output-ready p95 1,929.99 ms and delivery p95 2,013.47 ms are Phase 1 observations, not Phase 3 performance acceptance. |
| Live research | F7.5c opt-in Crossref and Ollama synthetic suitability probes NOT RUN (normal CI skips); Europe PMC NOT RUN. |
| F7.6 new integration | NOT RUN at authoring; candidate CI required. |
| Independent model/behavior/target-host evaluation | NOT RUN; no target-model or deployment PASS inferred. |

Workflow conclusions, job steps and log counts inspected. No per-case JUnit reconciliation, fresh checkout/local database execution or independent merge-SHA run. Baseline full-suite PASS is real reported CI evidence; individual pointers below identify inspected tests/contracts, not individually executed verdicts. Candidate adds tests/docs only, no migration, runtime change or new authority.

## 2. G01–G08 disposition

| Gap / merged increment | Bounded technical implementation and evidence | Remaining work |
|---|---|---|
| G01 F7.1 #208 | [Conflict resolution revalidation](p3-f71-conflict-resolution-revalidation.md), Goal arbitration and actual P0 contested claim tests; stale resolved source suppresses only affected ordering. | Natural conflict questions, broader resource paths. |
| G02 F7.2 #209 | [Scoped long-history review](p3-f72-learning-review-continuity.md), test_goal_learning.py: 13th window/run, exact CAS, coverage and adverse-history pointer. | No global aggregate/review checkpoint, huge-history benchmark, independent advice quality. |
| G03 F7.3a/b #210–211 | [Contribution and plan](p3-f73a-goal-contribution-planning.md), [reviewed gap](p3-f73b-reviewed-gap-recurring.md), test_goal_planning.py, test_mvp03a4_goal_autonomy.py: direct approved child, bounded plan, exact reviewed gap admission and evidence. | General multi-level material revision, arbitrary outcomes, semantic distinctness; already staged unreviewed leaf/new review race merits targeted review. |
| G04 F7.3b #211 | Explicit Europe/Berlin count windows, UTC/DST immutable bounds, separate reported/confirmed counts and correction; test_mvp06c_goal_cycles.py. | Verified recurring measures and other timezone/metric rules; no invented sensor. |
| G05 F7.5a/b/c #215–217 | [Task grant](p3-f75a-authorized-research-task.md), [completion](p3-f75b-research-task-completion.md), [proposal and suitability](p3-f75c-goal-research-suitability.md). Separate approvals, exact query/result, durable acceptance, expiry/reopen and suitability revocation. | Real providers, independent semantic relevance/safety, general query derivation, broader scheduling constraints; no autonomous disclosure. |
| G06 F7.4a/b/c #212–214 | [Outcome dialogue](p3-f74a-contextual-outcome-dialogue.md), [feedback/learning](p3-f74b-contextual-feedback-learning.md), [diagnostic repair](p3-f74c-diagnostic-continuity.md): current named/adjacent testimony, pending early feedback, scoped approval and current advice retrieval. | Full report retraction across historical Memory/Cognition, broader natural semantic interpretation. |
| G07 F7.4a/c #212/214 | Exact delivered short report, 50-turn interruption, observation with unknown cause, approved correction, pinned resume. Existing optional terminal branch and policy-aware diagnosis retained. | Nonterminal/multiple decision points if justified; independent behavioral review. |
| G08 F7.6 candidate | Extend original P3-06 with one integrated history, section 4. | NOT RUN on candidate; independent review and gate prerequisites outstanding. |

## 3. Confirmed story criterion ledger

B = bounded implementation matching the stated primary criterion with merged baseline regression coverage; P = material partial implementation. These are not formal PASS statuses, nor an adoption of proposed legacy verification details. All original criteria remain controlling.

| ID | Primary criterion assessment (numbered as backlog) | Status and residual evidence |
|---|---|---|
| 046 | 1 B approved objective/scope/evidence/window; 2 B parent linkage and unchanged objective. | I; goal_state, goal_lifecycle, goal_planning; broader parent lifecycle review. |
| 047 | 1 B bounded depth/breadth, Task/root dependency cycles; 2 P explicit plan stop/readiness and reviewed-gap extension. | P; arbitrary measurable planning, recursive sufficiency/cost and material revision not fully demonstrated. |
| 048 | 1 B prerequisite/executor/authority/success gate; 2 B USER report/confirmation distinct from registered AGENT completion. | I; task_state, task_completion, F7.5b; not arbitrary outcome verification. |
| 051 | 1 B persistent distinct priority/suspension; 2 B nonexclusive unrelated work and contested preference. | I; F7.1, R09, Goal/Task/P0 tests; broader conflict dialogue not independently accepted. |
| 100 | 1 B pinned awaiting-user state and interruption recovery; 2 P repeat/skip/back/cancel and correction, bounded optional branch; 3 B distinct report/verified states. | P; F7.4a/c and runtime branch tests; general branch navigation and pragmatic repair. |
| 049 | 1 B purpose/source/limitations/alternatives and contextual suitability; 2 B selection independent of goal/method/execution. | I; strategy_research, effectiveness, learning, F7.5c; no causal ranking or independent suitability proof. |
| 050 | 1 B Goal-derived authorized Task/Operation produces pinned candidate; 2 B unapproved/deferred/rejected candidate remains inert, separate selection and context review. | **P→I** for primary bounded core; live provider, target-model semantic relevance/safety and broader scheduling remain NOT RUN/open. |
| 052 | 1 B versioned template/parameters/preconditions/criteria; 2 B instance-scoped private variants and outcomes. | I; procedure_state, composition and learning tests; shared aggregate promotion remains separate. |
| 053 | 1 B STABLE diagnosis not rewrite; 2 B typed parameter validation and bounded ADAPTIVE revision/authority. | I; policy and adaptation tests; richer compatibility/rollback and independent C09/C10. |
| 054 | 1 B separate step states; 2 B persistent parameters and delivered short-response recovery after topic switch. | I; procedure runs, F7.4a/c; natural generalization remains open. |
| 055 | 1 B scoped delivered instruction/reply binding; 2 B independent run execution/evidence. | I; guidance and dependency gates; no inference from speech delivery. |
| 056 | 1 B attributed environment/input/incomplete/method cause and unknown; 2 B separately approved justified adjustment. | I; F7.2/F7.4, adaptive guidance and learning; independent semantic cause/benefit and future behavior NOT RUN. |
| 057 | 1 P explicit reported vs verified evidence and reviewed windows, bounded count calendars; 2 B supported recurring count cycles stay active past lifetime cap. | P; verified recurring metrics and broader completion semantics not implemented. |
| 058 | 1 P direct/delegated contribution review and material parent version/evidence revalidation; 2 B affected-only ALIGN/dispatch gate. | P; general material revision of child/procedure and semantic divergence remain. |
| 098 | 1 B natural/contextual approval-pending candidates; 2 B bounded persona/cognitive discovery; 3 B distinct independently approved related links. | I; prior F7 promotion retained; general natural quality remains unaccepted. |
| 099 | 1 B explicit executor/prerequisite/criterion; 2 B USER awaiting report versus registered AGENT authority; 3 B no inferred completion or model grant. | I; F7.5 Task path plus prior Procedure tests. |

Counts: confirmed Phase 3 **12 I / 4 P / 0 M** (was 11/5/0). Proposed-only Phase 3 **0 I / 1 P / 3 M** (059,060,061,109 unchanged, DEC-05). All Phase 3 **12 I / 5 P / 3 M**; entire 124 **50 I / 59 P / 15 M**; confirmed/mixed 92 **47 I / 39 P / 6 M**. US-050 promotion is a scoped implementation assessment: original primary authorization/candidate/nonactivation behaviors now have real owner-path regressions. It is not a claim that research advice is independently safe, correct, relevant or effective. No other story status, authority, phase or priority change. No acceptance checkbox promotion.

## 4. Original Phase 3 gate and executable integration

The four original [P3-06](phase3-06.md) scenarios are retained. The candidate [test_p3_f76_consolidated_acceptance.py](../tests/test_p3_f76_consolidated_acceptance.py) adds one actual PostgreSQL owner/worker history:

1. Conversational Goal capture and delivered approval; no work before separate Task authorization.
2. Goal-derived research proposal, user-supplied synthetic public query, exact Task and disclosure approvals, actual P0 Crossref worker with provider double, separately accepted retrieval; candidate remains inert.
3. Independent suitability review and strategy selection; dependent USER Task requires current verified retrieval; private PARAMETERIZED method linked to selected strategy and Task.
4. Delivered guidance, short attempted report, failure, topic switch, fresh-session resume with pinned instruction/check, no false completion.
5. User-attributed Procedure evaluation, Goal obstacle, exact Goal outcome and Strategy review, separately accepted learning, read-only retrieval in a third conversation.
6. Separately approved parameter adjustment, immutable old run/shared template, fresh run with new parameter, no automatic Task/Goal success.
7. Withdraw exact suitability approval, reject new guidance/reuse of affected strategy/variant, preserve research completion and original objective/history. Check exact event/outbox/receipt identities and replay.

No real certificate or Nginx action executed. Fresh DB connections and cross-conversation recovery are not an OS/service crash. Test uses actual domain APIs, provisioning fixtures and synthetic testimony/reference; no fabricated successful Operation or authoritative record edits. Candidate evidence **NOT RUN**; full Phase 0/1 regression and independent review required. New case joins previously isolated paths, not a replacement for them.

## 5. Named architecture behavior checks

| Scenario | Merged bounded technical evidence | Independent/full behavior |
|---|---|---|
| C07 — 50-turn interruption | test_p3_f74a_contextual_outcome_dialogue.py::test_short_procedure_obstacle_and_long_dialogue_resume; exact blocked state, 50 stub-model unrelated turns, repeat pinned step, report/confirm. | NOT RUN with target model/general natural conversation. |
| C09 — stable failure | test_adaptive_procedure_guidance.py policy-aware attributed diagnosis and test_phase3_learning.py stable rejection. | NOT RUN independent real interaction/compatibility. |
| C10 — repeated personal failure | test_goal_learning.py repeated distinct-source policy/revision evidence, explicit private adaptation and F7.2 history windows; no shared promotion. New integrated case adds one reported failure. | NOT RUN independent longitudinal benefit; no demonstrated real repeated improvement. |
| C11 — unapproved researched strategy | F7.5a/b/c Task/Operation, separate candidate/suitability/selection, withdrawal; actual licensed-source quote pins with doubles. | Live provider/model relevance and safety NOT RUN. |
| R09 — priority edited during tool | test_phase3_agent_operations.py::test_r09_priority_edit_during_actual_tool_changes_next_contested_admission, F7.1 conflict withdrawal. | Bounded technical PASS in suite; target-host contention NOT RUN. |
| R15 — real-world progress evidence | F7.4a/c user-reported vs confirmed, no inferred Goal achievement, correction/dependency pins. | Bounded technical PASS; independent interaction NOT RUN. |
| R16 — repeated failure | adaptive guidance, goal_learning and Procedure adaptation policy tests; read-only recommendation and separately authorized change. | Longitudinal outcome/behavior NOT RUN. |
| B15 — alignment divergence | F7.3a direct contribution withdrawal and test_phase4_autonomy.py::test_direct_reviewed_child_requires_separate_background_grant_and_live_proof; dependency and unrelated-work admission regressions. | General semantic drift and target-host scenario NOT RUN. |

Baseline CI success does not make these broad scenarios individually accepted. The architecture's independent review and Q gates still require actual outputs with source-grounded labels and measured target-host behavior.

## 6. Remaining acceptance work and disposition

| Work | Owner / reason | Status |
|---|---|---|
| F7.6 exact candidate workflow, integrated case and independent review | Runtime/Task/Goal/Procedure; review any failure and record exact head | NOT RUN |
| Run opt-in synthetic Crossref and Ollama probes; separately approved licensed Europe PMC case; independently judge source entailment, relevance, risk and abstention | Research/Goal and independent reviewer; no user data in probe | NOT RUN |
| Execute C07/C09/C10/C11/R15/R16 with target model; collect labeled interaction and evidence, no invented thresholds; target-host latency/DB/cardinality and contested R09/B15 | Conversation/Cognitive/Procedure/Goal and operator | NOT RUN |
| Four partial confirmed stories 047/057/058/100 and remaining G01–G07 gaps | Domain owners; prioritize actual required behavioral gaps; no automatic general graph/planner or invented capability | OPEN |
| R1.4d.5a explicit operator deferral, dependent 5b/R1.5, H default, K/qwen3.5:9b provisional, I challenger | Phase 2 and model/quality owner | BLOCKED / OPEN as existing |
| A/B, Q01–Q08, D/07B3/DEC-03 | Existing independent gates | OPEN / BLOCKED as applicable |

**Decision:** Phase 3's bounded implementation has substantially advanced. Formal Phase 2 exit remains BLOCKED; formal Phase 3 exit remains OPEN with unmet prerequisite and own remaining evidence. Candidate technical CI and review do not by themselves change this disposition. No Phase 4 formal acceptance, deployment, new permission or architecture amendment. After CI, record the exact new evidence; use remaining criterion gaps and operator authorization to select next focused work, not additional speculative infrastructure.

### Subsequent evidence (7 December 2026)

The F7.6 integrated scenario is included in the passing full-suite baseline as recorded by [F8.5](p3-f85-consolidated-goal-acceptance.md). [P3-F8.8 consolidated acceptance](p3-f88-consolidated-acceptance.md) now reconciles merged F8.6–7, latest Phase 0 3,734 passed / 12 skipped / 1 warning and Phase 1 success. The earlier NOT RUN technical candidate status above is historical; independent provider/model/adjudication/target-host evidence and formal Phase 2/3 exit remain unchanged. No new promotion.
