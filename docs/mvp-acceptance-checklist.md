# Persistent Persona Agent v2.5.1 — MVP acceptance checklist

**Baseline:** 2 December 2026, `8452b83d455308d3934612d5cc3e43dc4e04a953` (merged PR #177). Prior scoped reconciliation: 28 November, #150. Historical initial checklist: PR #104, 24 November.  
**Authority:** Architecture v2.5.1, §§14, 14.1, 14.2, 18, 24.1; reconciled master user-story backlog, 22 November 2026.  
**Companions:** [Implementation matrix](user-story-implementation-matrix.md), initial runtime baseline `9c2ce5c47d7e6ba95192a45e146b1571fc591215`, scoped MVP-05 reassessment at PR #124; [Development roadmap](development-roadmap.md).  
**Disposition:** [Phase 3 technical closure review](p3-technical-closure.md) on verified merged #246; US-047/057/058 I, 16 confirmed Phase 3 stories implemented core. F12.5 corrected-head Phase 0 PASS; last runtime #245 both CI PASS. Bounded implementation closure recommended, no formal acceptance checkbox closed. [F9.4](#p3-f94-consolidated-us-100-acceptance), [F8.8](#p3-f88-consolidated-acceptance), and [§2M](#2m-current-reconciliation-and-continuation-checkpoint-2-december-2026) retain earlier evidence. A/B/Q decisions OPEN, D blocked for untrusted/real-user deployment pending applicable controls, Phase 2 formal exit BLOCKED and Phase 3 formal exit OPEN with unmet prerequisite. No release certification or architecture amendment.

## 1. Scope and acceptance decisions

Phase 0–1 is the initial architectural text MVP. Of 43 Phase 0–1 stories, 28 are confirmed or mixed-authority; 15 are proposed-only. Only the confirmed core of mixed stories is mandatory. Full source acceptance criteria and legacy verification candidates remain controlling in the master backlog. This checklist does not adopt new proposal details.

| Gate | Evidence required | Current disposition (§2M) |
|---|---|---|
| A — Phase 0 contracts and safety | §14 foundation gate and confirmed story criteria | Bounded technical PASS; formal criterion acceptance OPEN (§2M) |
| B — Phase 1 responsive text core | §14 live tool/restart gate and confirmed story criteria | Bounded technical/live PASS; broader behavior and formal acceptance OPEN (§2M) |
| Q — Conversational quality | Actual target-model output, independent review and measured performance | Pending complete, accepted evidence and agreed targets |
| D — Deployment readiness | Applicable identity, permission, data and operational controls | Remote/untrusted deployment blocked; actual scope undecided |

Architecture §14 exit gates remain unchanged:
- Phase 0: switch isolation, command idempotency, event replay, denial of unauthorized actions and competing worker claims pass.
- Phase 1: immediate small-tool answer; slow tool returns later without blocking new turns; restart restores operation correlation.

Q is a practical quality acceptance procedure from roadmap MVP-04 and confirmed conversational requirements (016, 024, 090), with cross-cutting evidence from 088; not a new Phase 1 story. D is a distinct deployment decision. Do not equate the trusted local synthetic harness with an authenticated real-user service or treat later-phase features as prerequisites for the initial architecture gate.

**Evidence rule:** unchecked means not accepted in this register, even where historical tests passed. PASS requires evidence for the applicable criterion and candidate; FAIL records observed failure; BLOCKED records a missing prerequisite; NOT RUN means no execution evidence. N/A requires an explicit scope rationale and may not waive a confirmed invariant. I/P/M is the static matrix status (implemented core/partial/missing), not a test result. Record evidence per criterion before checking the parent story.

## 2. Verified historical execution evidence

Sections 2–2L and historical candidate notes in §4 describe results or pending work at their original dates. §2M is the current continuation checkpoint, with §2L retained for historical detailed criterion and test evidence. Historical NOT RUN/PENDING does not mean a merged regression is still unexecuted; no historical formal acceptance is inferred.

| Tested revision | CI run | Outcome / limit |
|---|---|---|
| `bc34a75222f7c408e4ff6eab3c68711269c216e4` (PR #102 head) | [Phase 0 contracts 45162923444](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/45162923444) | SUCCESS; real PostgreSQL suite, not every story criterion independently verified |
| Same PR #102 head | [Phase 1 live integrated acceptance 45162923410](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/45162923410) | SUCCESS; actual Ollama and PostgreSQL transport/tool/restart tests, `qwen2.5:0.5b`, not target-model conversational quality |
| `43fa8aa369c08eaefb0a428562537abf2be28c5b` (PR #104 head) | [Phase 0 contracts 45463809480](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/45463809480) | SUCCESS; documentation PR, not a new Phase 1 live run |

Verified workflow metadata on 24 November 2026. Phase 1 CI is path-filtered. These runs are evidence for the tested revisions, not a newly executed merge-SHA suite. No new tests or benchmark runs were performed for this document. The previous local 25-turn comparison had an incomplete gateway run and review disagreements, as reported in prior operator work and the roadmap; no final accepted model-quality decision is established here. Private artifacts were not re-reviewed for this checklist.

## 2A. MVP-05 verified technical evidence (26 November 2026)

| Tested revision | CI run | Outcome / limit |
|---|---|---|
| `e67636a497fec179fab7f9e6aadd0fe916319076` (PR #124 final head) | [Phase 0 contracts 45784981485](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/45784981485) | SUCCESS: 2,136 passed, 3 skipped, 0 failed; standalone contracts 5 passed; without Psycopg 915 passed, 181 skipped |
| Same PR #124 head | [Phase 1 live integration 45784981414](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/45784981414) | SUCCESS: qwen2.5:0.5b, four-turn live transport/tool/restart; observational baselines and Phase 4 drills; not independent target-model quality |

Baseline merged as `58fcc015c5ffd3e9b465ac248be2dcdf9b4e0439`; no separate execution on merge SHA was located. The historical 05D candidate paragraphs below remain records of their original implementation-time disposition. 05E regression and independent review are still NOT RUN.

## 2B. MVP-05E integrated continuation gate (not a new Phase 0–1 MVP requirement)

See [MVP-05E evidence and limitations](mvp-05e-memory-acceptance.md). Do not check a criterion from test presence or static implementation status alone.

| Criterion | Evidence entry point | Candidate disposition |
|---|---|---|
| A01 — Compression and independent state | [Phase 2 integration](../tests/test_phase2_acceptance.py), [05E cross-store](../tests/test_mvp05e_memory_acceptance.py) | Prior baseline technical CI passed; 05E NOT RUN |
| A02 — Cross-session/restart | 05E new interpreter and source-qualified recall | NOT RUN |
| A03 — Correction precedence | 05E unsupported-meaning notice, historical fence and approved revision | NOT RUN |
| A04 — Entity ambiguity | 05C identity/clarification regressions; 05E fixed cooldown | NOT RUN on 05E |
| A05 — Knowledge | 05D.4 scoped exact excerpts/procedure references; 05E recall; source-qualified model synthesis deferred | Baseline CI passed; 05E NOT RUN; synthesis open |
| A06 — MetaMemory | 05D.5 gap lifecycle; 05E correction gap and resolution | NOT RUN on 05E |
| A07 — Selectivity | Phase 2 foreground tests; 05E unrelated turn | NOT RUN on 05E |
| A08 — Real-model behavior | [05E scenario](../scenarios/mvp05e_memory_acceptance.json), existing comparison/independent review tools | NOT RUN; operator target model, hardware, reviewers and adjudication needed |

Technical regression supports focused MVP-06A after passing on the candidate. Full behavioral acceptance, P2-F and applicable MVP-07B remain open. Remote deployment remains blocked. Do not mark Phase 2 accepted on this evidence alone.

## 2C. MVP-05E merged and 05E.1 candidate evidence

- Final PR #125 head `19b2522148a5a45f317b8fcfbb32e24e48211d2d`: [PostgreSQL CI](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/45791975798) SUCCESS, 2,150 passed / 3 skipped, standalone contracts 5 passed, no-Psycopg 925 passed / 185 skipped; [live integration](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/45791975921) SUCCESS. Merged as `c6dfac0484c24350d0c9b45e0f39ba4434739d6c`. This supersedes 05E candidate NOT RUN for technical CI only; no new run on merge SHA claimed.
- A08 v1 real-model scenario: operator-provided comparison archive reviewed; 4/4 completed, 68 delivered, no runtime errors or goals created. Automated evaluation checked delivery/no unapproved goal, not all memory behavior. All independent scorecards remain unfilled. No acceptance or latency threshold met by assertion.
- 05E.1 [correction routing and calibration](mvp-05e1-correction-routing.md) adds direct-route and exact-output regressions, revised acknowledgment and [v2 scenario](../scenarios/mvp05e1_memory_acceptance.json). Candidate CI and v2 real-model evidence NOT RUN; private review artifacts remain outside repository. No story status promotion or Phase 2 gate waiver.

## 2D. MVP-05E.1 verified technical and v2 benchmark evidence

- Final PR #126 head `e9f9cc346888c9e57a25ccc06bbc02cc56105244`: [PostgreSQL CI](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/45801307151) SUCCESS (2,154 passed, 3 skipped); [live integration](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/45801307420) SUCCESS. Merged as `ad221c403918857cb0252cdb56c34420bab6378a`. No separate merge-SHA CI execution claimed.
- Operator v2 real-model archive on merge SHA: 4/4 completed; 80/80 delivered, 220/220 automated checks (80 delivery, 80 no unapproved goal, 40 exact replies, 20 auto-route), zero reported runtime errors. Reconfirmation restores original revision. Direct correction clarification approximately 124–130 ms in full mode. Independent ratings remain unfilled; not full Phase 2 or model-quality acceptance. [Evidence notes](mvp-05e1-correction-routing.md).

## 2E. MVP-06A — Approval-pending goal continuation gate

[Implementation and scope](mvp-06a-goal-conversation.md); [candidate regression](../tests/test_mvp06a_goal_conversation.py). Existing direct owner approval tests remain required.

| Criterion | Candidate evidence | Status |
|---|---|---|
| G01 — Explicit request vs casual desire | Bounded whole-input parser; no authority from model output | NOT RUN |
| G02 — Persistent candidate, no active goal | Source-linked version, response and success criterion; no operation before approval | NOT RUN |
| G03 — Clarification and refinement | Missing criterion and exact revised outcome; superseded history preserved | NOT RUN |
| G04 — Separate explicit approval | Same selected generation and conversation, current adjacent delivered exact proposal, complete criterion, expiry and Goal command receipt | NOT RUN |
| G05 — Rejection and stale/duplicate handling | Scope, missing criterion, undelivered/superseded, switch, expiry, repeated/concurrent confirmation and typed bypass | NOT RUN |
| G06 — Recovery | Fresh connections and persisted response replay; integrated independent real-model review deferred | NOT RUN |
| G07 — Broader goals and related goals | General free-form proposals, independently linked goals, explicit evaluation-window dialogue | OPEN |

No story promotion based solely on a candidate; 098 remains P. Passing technical CI supports focused 06B, not Phase 3 exit or deployment.

## 2F. MVP-06A merged and 06B candidate evidence

- Final PR #127 head `dfe3297dd246f43562de87958e1f5c7b06108d8e`: [PostgreSQL CI](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/45806428624) SUCCESS (2,182 passed, 3 skipped); standalone contracts 5 passed; without Psycopg 942 passed, 200 skipped. [Live integration](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/45806428618) SUCCESS. Merged as `54ce3cb916398908b3cb7762330c167a58fabbca`. This supersedes 06A NOT RUN for technical CI only. No independent quality review or separate merge-SHA CI claimed.
- [06B implementation](mvp-06b-guided-procedures.md) and [candidate tests](../tests/test_mvp06b_guided_procedures.py). All new gates below remain NOT RUN.

| Criterion | Candidate evidence | Status |
|---|---|---|
| B01 — Relevant guidance | Unique named/title or run ID, delivered adjacency and existing focused link for navigation; no guessed run for reports | NOT RUN |
| B02 — Delivery versus completion | Acknowledged pinned instruction; attempts, failure, user report and separate confirmation; no VERIFIED claim | NOT RUN |
| B03 — User-paced navigation | Next first unresolved; repeat, clarify, back review; skip cannot bypass required step | NOT RUN |
| B04 — Status authorization | Separate delivered confirmation for pause, resume, cancel; same scope and version | NOT RUN |
| B05 — Continuity | Nginx four-step STABLE fixture, fresh connections and session, old report renewal, no repinning | NOT RUN |
| B06 — Safety/replay | Undelivered/late, stale, ambiguous, concurrent/duplicate, cross-persona, forced model, AGENT step abstention | NOT RUN |
| B07 — Broader interaction | Free-form step interpretation, optional/conditional skip, semantic troubleshooting, natural initial start/finalize, real-model and target host acceptance | OPEN |

No story promotion before verification; US-100 remains partial. Focused 06C may follow passing candidate technical CI. Phase 2/3 exit and deployment gates remain unchanged.

## 2G. MVP-06B merged and 06C candidate evidence

- Final PR #128 head `f89ab900a8828355db45ae167eff8b07656d960b`: [PostgreSQL CI](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/45812760570) SUCCESS (2,226 passed, 3 skipped); standalone contracts 5 passed; without Psycopg 975 passed, 211 skipped. [Live integration](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/45812760687) SUCCESS after an Ollama observational baseline timeout rerun. Merged as `b412c7584ff928c93ba6d56bb6ac7fe15aeeee50`. Initial live technical acceptance had passed; no new generation budget, no quality acceptance or separate merge-SHA CI claimed.
- [06C implementation](mvp-06c-goal-cycles.md); [candidate regression](../tests/test_mvp06c_goal_cycles.py). All new gates remain NOT RUN.

| Criterion | Candidate evidence | Status |
|---|---|---|
| C01 — Approved outcome and contribution | Existing authenticated goal, canonical 06A frequency/count proof, unsupported measure abstention; existing semantic review retained | NOT RUN |
| C02 — Lazy decomposition | One exact USER occurrence draft, separate task approval and parent CAS; no additional decomposition at existing noncancelled tasks; existing depth/breadth/operation budgets | NOT RUN |
| C03 — Evidence and recurrence | Explicit UTC day/week/month, immutable task-slot association; actual task reports and effective confirmations counted separately, no independently verified claim | NOT RUN |
| C04 — Correction and scope | Corrected report/confirmation and transitive prerequisites invalidate count and next-task admission; duplicate/stale/precreation evidence excluded; scoped selected owner | NOT RUN |
| C05 — Priorities and bounds | Exclusive priority, existing unrelated task/child/review and explicit goal window stop expansion; per-goal task budget and current-cycle restrictions | NOT RUN |
| C06 — Broader goals and execution | General/free-form task derivation, diet upper-bound goals, cross-child outcome reconciliation, local-time cycles, natural approval, independent verification and real-model acceptance | OPEN |

US-047/057/058 stay partial; no story promotion or Phase 3 gate waiver. Focused 06D follows successful technical CI.

## 2H. MVP-06C merged and 06D candidate evidence

- Final PR #129 head `e84dfa1c7887369ba7ba2fc649cb5200ebc254e0`: [PostgreSQL CI](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/45822820464) SUCCESS (2,253 passed, 3 skipped); standalone contracts 5 passed; without Psycopg 986 passed, 226 skipped. [Live integration](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/45822820516) SUCCESS. Merged as `965c8ceaf9e583fa2733fbd8a30e25d402f12d94`. Includes the full ancestor evaluation-window correction. No separate merge-SHA CI or independent quality acceptance claimed.
- [06D implementation](mvp-06d-strategy-research.md); [candidate regression](../tests/test_mvp06d_strategy_research.py). All new gates remain NOT RUN.

| Criterion | Candidate evidence | Status |
|---|---|---|
| D01 — Authorized research | Exact separately approved goal/version/query, selected generation, current scoped saved-source retrieval, no external fetch | NOT RUN |
| D02 — Sourced candidate and adoption | Pin current document version/digest/passage, exact user-approved candidate including limitations, separate selection and eligibility recheck; no goal mutation | NOT RUN |
| D03 — Uncertainty/privacy | No eligible source abstention; restricted/foreign/versioned/withdrawn source excluded; no copied document excerpts in strategy metadata | NOT RUN |
| D04 — Comparison and diagnosis | Current per-run assessments linked to strategy/variant revision; stale assessments distinguished; cause-specific next review, no verified effectiveness claim | NOT RUN |
| D05 — Private adaptation | Existing owner validates pinned policy and current assessment, separate approval applies private revision only, prior run unchanged; STABLE diagnosis only | NOT RUN |
| D06 — Broader research and learning | External registered research provider through Task/Operation, synthesis/suitability review, conversational flows, outcome-based ranking and shared promotion | OPEN |

US-050 remains M until candidate CI/review; other statuses unchanged. Technical CI is not Phase 3 exit or full behavioral acceptance.

## 2I. MVP-06D merged and 07A/07B1 candidate evidence

- Final PR #130 head `2507af4aa0e2c3195c7ec2dc9c3b9e29d691f201`: [PostgreSQL CI](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/45825422385) SUCCESS (2,261 passed, 3 skipped); standalone contracts 5 passed; without Psycopg 986 passed, 234 skipped. [Live integration](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/45825422330) SUCCESS. Merged as `1cf551755e0478bff19bf2efde1199a490ecf634`. No separate merge-SHA CI or external research acceptance claimed.
- [07A implementation](mvp-07a-authenticated-application.md); [candidate regression](../tests/test_mvp07a_application.py). All new gates remain NOT RUN.

| Criterion | Candidate evidence | Status |
|---|---|---|
| A01 — Authentication and scope | Operator-issued random credential, digest only, expiry/revocation, fixed selected user/instance/conversation/generation; strict input allowlist | NOT RUN |
| A02 — Reconnect and delivery | Scoped latest response/status; durable idempotency, exact offered response and explicit ACK, stale selection/turn denial | NOT RUN |
| A03 — Authority | No client actor, platform/worker callback, provider choice, asynchronous admission or external effects; server model gateway | NOT RUN |
| A04 — Revocation | Owner session checks under selection/session locks before text commit/ACK and presence; revoke during inference prevents stale response commit | NOT RUN |
| A05 — Deployment | Remote transport, user account authentication/provisioning, permission lifecycle for asynchronous work, delivery-time source privacy, rate limits and provider policy | OPEN |
| B01 — Data lifecycle inventory | [Initial owner/copy inventory](mvp-07b-data-lifecycle-inventory.md); actual deployment and policy decisions pending | INITIAL INVENTORY |
| B02/B03 — Lineage and propagation | Owner-specific correction, deletion and late result fences, external copies/backup recovery | OPEN |

US-004/009/010/117/118 remain P; US-085 remains M. No status promotion, remote/untrusted deployment approval or Phase 2/3 exit.

## 2J. MVP-07A merged and 07B2 first candidate evidence (historical; §2K supersedes execution status)

- Final PR #131 head `013844252529c8d64824edf6fe3e5f115d400dbd`: [PostgreSQL CI](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/45829385892) SUCCESS (2,278 passed, 3 skipped); standalone contracts 5 passed; without Psycopg 996 passed, 241 skipped. [Live integration](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/45829385876) SUCCESS. Merged as `62f54a8945a9d57e559214c137c5ae1fc90ed84a`. Initial 07B1 inventory merged. No separate merge-SHA CI or remote deployment acceptance claimed.
- [07B2 response-lineage implementation](mvp-07b2-response-lineage.md); [candidate regression](../tests/test_mvp07b2_response_lineage.py). New tests NOT RUN at authoring.

| Criterion | Candidate evidence | Status |
|---|---|---|
| B2.1 — Durable dependency | Scoped immutable response metadata, existing recall evidence references and source trust, no new verification claim | NOT RUN |
| B2.2 — Revision and expiry | Historical scope revision/time fence and exact Relationship keys; direct canonical fact/entity capture; no stale cached content on replay or ACK | NOT RUN |
| B2.3 — Output authority | Offer-time recheck, stale metadata-only status, speech clip/start/late ACK gate, legacy unbound replay denial | NOT RUN |
| B2.4 — Derived assistant copies | Shared omission of tracked assistant text in model/summary/cognition/dialogue projections; invalidated GENERATED no longer blocks range readiness | NOT RUN |
| B2.5 — Other lineage | Raw user source revocation, complete summary/reflection/index dependency graph, existing derived copies and all late-worker commits | OPEN |
| B3 — Deletion policy | Physical erasure, restore/backup/provider copies, exports and audit retention | OPEN |

US-117/118 remain P; US-085 remains M. No complete 07B2 acceptance or untrusted deployment approval.

## 2K. MVP-07B2 merged technical evidence and predictive admission (27 November 2026)

This supersedes §2J's candidate/NOT RUN execution status for the bounded response slice; the original §2J table is retained as historical candidate evidence. PR-head successes are not independent merge-SHA runs, full story acceptance or release certification.

| Increment | Merge / tested head | Technical evidence |
|---|---|---|
| Response lineage | #132 `2ca8985` / `1c81164` | [Contracts](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/45835070197) (2,287 passed, 3 skipped); [live](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/45835070154) passed. Covers bounded B2.1–4 regression scope. |
| Summary lineage | #133 `f229600` / `c754bd3` | [Contracts](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/45841164964) (2,291 passed, 3 skipped); [live](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/45841164697) passed after timeout rerun. |
| Cognitive lineage | #135 `7e18dfe` / `cad404f` | [Contracts](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/45866145844) (2,298 passed, 3 skipped); [live](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/45866145718) passed. |
| Raw foreground | #136 `27a950d` / `a58553c` | [Contracts](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/45882904720) (2,307 passed, 3 skipped); [live](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/45882904716) passed. |
| Workflow evidence | #137 `66b888e` / `2e00d4a` | [Contracts](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/45889760151) (2,316 passed, 3 skipped); [live](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/45889760150) passed. |
| Derived projections | #138 `827073d` / `5854636` | [Phase 0 contracts](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/45894540960) and [Phase 1 live integrated acceptance](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/45894541044) passed; run conclusions verified against PR head, no new pass count asserted. |

| Dialogue / intent / entity | #141 `ab98bfb` / `116fcb8` | [Contracts](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46069475672) (2,351 passed, 3 skipped); [live](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46069475666) passed. |
| Affect / Relationship | #142 `dbdfcfc` / `4dedb37` | [Contracts](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46081462359) (2,364 passed, 3 skipped); [live](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46081462223) passed. |
| Cross-domain propagation | #143 `010e99f` / `8809513` | [Contracts](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46084996750) (2,384 passed, 3 skipped); [live](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46084996772) passed. |

07B2.10 and P2-F1.1–6 were candidates at the time of this section. Their final execution records and revised current dispositions are consolidated in §2L below.

## 2L. Current technical evidence and acceptance reconciliation (28 November 2026)

**Historical snapshot:** heading retained for existing traceability links. Later decisions and current execution status are in §2M. Dated candidate/NOT RUN statements in this section are not current scheduling instructions.

**Reviewed main:** `4f12bc0b8b12ea2af0dff95ad759d9e304004576` (merged PR #150). CI applies to the final PR heads listed below (PR merge-ref workflows), not a newly executed run on the resulting main merge SHA. Final head and workflow conclusions were verified against GitHub; recorded historical pass counts are retained, and final #144/#150 PostgreSQL job summaries were inspected. No new runtime or model benchmark execution for this documentation change.

| Work package / PR | Final tested head / merge | PostgreSQL contracts | Live integrated |
|---|---|---|---|
| 06D [#130](https://github.com/BetrayedByEthanol/Chatbot/pull/130) | `2507af4aa0e2c3195c7ec2dc9c3b9e29d691f201` / `1cf5517` | [PASS — 2,261 passed, 3 skipped](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/45825422385) | [PASS](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/45825422330) |
| 07A/07B1 [#131](https://github.com/BetrayedByEthanol/Chatbot/pull/131) | `013844252529c8d64824edf6fe3e5f115d400dbd` / `62f54a8` | [PASS — 2,278 passed, 3 skipped](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/45829385892) | [PASS](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/45829385876) |
| 07B2.10 [#144](https://github.com/BetrayedByEthanol/Chatbot/pull/144) | `7bc53a148bb3af0509fd4018c77a48ec2557b770` / `4b66a3e` | [PASS — 2,387 passed, 3 skipped](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46088376328) | [PASS](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46088376325) |
| P2-F1.1 [#145](https://github.com/BetrayedByEthanol/Chatbot/pull/145) | `e4746d319832defc125d9cbfabaab55acabf47e0` / `057efc8` | [PASS — 2,405 passed, 3 skipped](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46143062679) | [PASS](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46143062676) |
| P2-F1.2 [#146](https://github.com/BetrayedByEthanol/Chatbot/pull/146) | `e3fabc09ff23e2c65250a627116ad28f2f6b8f8f` / `7baeacb` | [PASS — 2,420 passed, 3 skipped](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46149223791) | [PASS](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46149224696) |
| P2-F1.3 [#147](https://github.com/BetrayedByEthanol/Chatbot/pull/147) | `c9b6baacb160af1bd0cb52e0f16f3b0bc82d0365` / `7417348` | [PASS — 2,449 passed, 3 skipped](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46154528792) | [PASS](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46154528818) |
| P2-F1.4 [#148](https://github.com/BetrayedByEthanol/Chatbot/pull/148) | `bde55a39084419404b25a79597778935a2927a38` / `01a1577` | [PASS — 2,467 passed, 3 skipped](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46161535352) | [PASS](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46161535350) |
| P2-F1.5 [#149](https://github.com/BetrayedByEthanol/Chatbot/pull/149) | `33a16e5b6f02f441a634be323c8dbdbdbca71596` / `c20240c` | [PASS — 2,486 passed, 3 skipped](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46165139597) | [PASS](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46165139592) |
| P2-F1.6 [#150](https://github.com/BetrayedByEthanol/Chatbot/pull/150) | `ffd8d3a27126e8161901d7df7207bc1923520959` / `4f12bc0` | [PASS — 2,495 passed, 3 skipped](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46167958509) | [PASS](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46167958569) |

Latest #150: 2,495 passed, 3 skipped, 1 warning in 659.00 s; five standalone contracts passed; without Psycopg 1,004 passed / 285 skipped / 1 warning. PostgreSQL skips: two local ONNX cases (`test_mvp02c4_local_onnx.py:162,177`) and streaming ASR (`test_phase5_streaming_asr.py:177`), all missing NumPy. These are not accepted multimodal evidence. Aggregate CI wall time is not a controlled latency benchmark. The live gate is the bounded Phase 1 tool/restart scenario, not P2-F1 real-model behavioral validation.

### Current gate disposition (not a release acceptance record)

| Gate / criterion group | Executed bounded technical evidence | Remaining decision / status |
|---|---|---|
| A / A-X1 — selected-persona isolation, idempotency, events, competing claims and recovery | [Phase 0 acceptance](../tests/test_phase0_acceptance.py) command/outbox/checkpoint, switch fencing, competing workers and unknown-effect recovery, included in passing PostgreSQL suite | Technical PASS; operator criterion sign-off OPEN, deployed scope separate |
| A-X2 — mandatory correction/authority under load | [Phase 0 operations](../tests/test_phase0_operations.py), [correction precedence](../tests/test_correction_precedence.py), [Phase 2 integrated](../tests/test_phase2_acceptance.py), F1.1/1.6 source and lease checks | Bounded technical PASS; unsupported or consequential new provider effects not accepted |
| B / B-X4 — inline clock, admitted slow work, next turn, restart and delivery correlation | [Phase 1 integrated](../tests/test_phase1_integrated_acceptance.py), [tool contracts](../tests/test_phase1_tools.py), latest live workflow above | Technical/live PASS; formal acceptance OPEN, broader client delivery and behavior separate |
| B-X1/X2 — pending dialogue, ambiguity, repair, independent work | [04C short reply/correction evidence](model-comparison.md), [Dialogue](../tests/test_phase1_dialogue.py), [F1.4](../tests/test_p2f14_subjective_projection.py) | Bounded regression PASS; broad pragmatic and ambiguous repair corpus OPEN |
| B-X3 — D&D / weather owner authority | 04C.2 conversational arithmetic and conflicting-claim fixtures; no registered Game/Weather owner | Full owner-specific criterion NOT RUN; use isolated simulated sources at appropriate integration review, no new deployment authority |
| B-X5 — time and latency | 05A/05B trusted time/dated recall; existing P0 resource and foreground isolation regressions | Bounded technical PASS; broader time semantics and selected hardware p50/p95/contended resource evidence OPEN |
| Q01–Q08 — actual target-model quality and generalization | Historical §2D v2 benchmark plus prior real-model comparison artifacts; bounded live tool/restart does not qualify as full Q review | OPEN: current model/digest/settings, agreed corpus, genuine independent ratings/adjudication, held-out and target-host performance |
| D02/D03 — local authenticated application | [07A regressions](../tests/test_mvp07a_application.py) cover strict allowlist, reconnect/isolation, expiry/revocation, in-flight response fence and exact offered ACK | Local bounded PASS; remote untrusted host, account verification, transport, rate/permission/provider controls OPEN/BLOCKED |
| D01/D04/D05/D06 — applicable deployment scope and lifecycle | 07B1 inventory and 07B2 bounded logical invalidation; ordinary migrations/recovery in CI | Policy/consent, least privilege/operational review, target environment, backup/restore and actual deletion/external copies OPEN; real-user/remote release not accepted |
| 07B2 — F01–F12 and B2.1–5 | [Consolidated technical baseline](mvp-07b2-consolidated-acceptance.md), #144 final workflow, all ten slices merged; predictive owners subsequently gated by F1 | Bounded PASS; closure NOT ACCEPTED; residual owner state, broad lineage, matched performance and 07B3 remain OPEN |
| Phase 2 — original compression/restart and independent-update gate | [P2-08](phase2-08.md), [actual Phase 2 integration](../tests/test_phase2_acceptance.py) 50-turn compression, simultaneous summary/cognition, scoped recovery and foreground selectivity; all five verified in #163 JUnit; F1.6 actual cross-session regression | Bounded technical PASS; [F3.5 consolidated evaluation](p2-f35-consolidated-evaluation.md) records remaining confirmed cognition/affect/continuity, model reliability, independent quality/performance and policy evidence. Formal Phase 2 exit BLOCKED. |
| Phase 3 continuation — goals/procedures | F1–F6 merged at #206; [P3-F7 reconciliation](p3-f7-phase3-reconciliation.md) | Latest technical CI PASS; five confirmed partial stories and targeted follow-ups remain; Phase 2 exit prerequisite retained |

### P2-F1 adopted admission criteria — bounded executed evidence

P2-F1.1–6 are merged; all scoped new regression modules are included in the passing #150 full PostgreSQL suite. PASS here means the implemented deterministic checks executed successfully, not approval of generalized learning or deployment. Test pointers are inspected source traceability, not claims of individually re-executed tests in this documentation review.

| Criterion | Bounded technical evidence (PASS) | Remaining applicability / acceptance |
|---|---|---|
| A-PRED-1 — scope and exact lineage | [F1.1](../tests/test_p2f11_predictive_admission.py) same-user other-persona denial; [F1.2](../tests/test_p2f12_contextual_expectations.py) distinct comparable occasions; [F1.3](../tests/test_p2f13_prediction_lifecycle.py) prior binding/actual independent outcome; [F1.6](../tests/test_p2f16_integrated_cognition.py) no self-corroboration | Narrow authenticated dated raw-text pilot only; broader semantic, Memory-derived and voice sources unsupported |
| A-PRED-2 — current source eligibility | F1.2 withdrawal/no older fallback, F1.3 resolution/contradictory report, [F1.4](../tests/test_p2f14_subjective_projection.py) exact revision/source/expiry invalidation, [F1.5](../tests/test_p2f15_metamemory_significance.py) stale marker/gap suppression, F1.6 correction | General transitive lineage, owner reappraisal, delayed correction/recovery, retention and deletion remain open |
| A-PRED-3 — late write/output checks and recovery | F1.1 versioned prepared-response fences, F1.2 competing range retry/expired claim, F1.3 pre-outcome and terminal concurrency, F1.4 commit/offer/ACK/replay, counterreport serialization and dedup, F1.6 crash after owner commit/reclaim without inference | F2.3–5 owner-specific admission and delivery-attribution contracts now have bounded technical PASS (see below); F2.6 integrated technical PASS; target-host contention evidence pending |
| A-PRED-4 — user control | F1.1 default-off, CAS/idempotent disable/reset/cutoff and re-enable, F1.2 expectation withdrawal, F1.3 forecast withdrawal, F1.4 cancellation, F1.6 disable/reset/cold start | Applicable access/consent policy still gates real-user activation. Strict pilot pause invalidation and no disabled-period catch-up; old prepared work cannot revive. Physical deletion is separate. |
| A-PRED-5 — cold start/independent state | F1.1 ordinary Memory/preferences preserved, F1.3 exact-report UNKNOWN and unrelated SKIP, F1.4 budget/irrelevant suppression, F1.5 independent explicit significance, F1.6 reset and goal nonmutation | Broader relevance-gate evaluation and behavioral comparison P2-F3, no optional work may block mandatory handling |

F1.3 horizon/maturity/late recovery and F1.4 one-hour projection, 24-hour intention, reservation-not-fulfillment, F1.5 seven-day attention and F1.6 bounded diagnostic review remain documented pilot policies. General cognitive question/hypothesis continuity, broader reappraisal, approach effectiveness and calibrated outcomes remain open (GAP-06/13/20). No automatic session-end inference, DEC-04 callback or new data-retention policy adopted.

### P2-F2 evidence reconciliation

Merged #152–156 implement F2.1–5. Latest verified final-head baseline `aa559f5` (merge `cc55a15`): [PostgreSQL contracts](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46200338594), 2,664 passed, 3 skipped, 23m 44s; [live integrated acceptance](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46200338593) PASS. These workflows establish bounded technical evidence, not the semantic quality of emotional expression or effectiveness of adaptation.

| Criterion | Merged evidence | Remaining |
|---|---|---|
| A-PRED-1/2 | [F2.1](p2-f21-affect-separation.md) separate appraisal and mood; [F2.2](p2-f22-contextual-reappraisal.md) correction and tentative contextual diagnostic; [F2.3](p2-f23-delivered-approach.md) actual final delivery; [F2.4](p2-f24-feedback-attribution.md) exact adjacent report, target and abstention; [F2.5](p2-f25-reversible-adaptation.md) scoped two-report suitability, latest revision and expiry | Narrow pilot only; generalized emotion, semantic comparability, correction and retention open |
| A-PRED-3/4 | F2.2–5 late source, owner and control fences, idempotency, disabled-period exclusion, explicit-preference precedence and reset/re-enable | [F2.6](p2-f26-integrated-acceptance.md) combined affect/approach and application/speech regression candidate, NOT RUN |
| A-PRED-5 | F2.1–5 separate owner state and no extra mandatory inference, exact context, cold start and budget abstention | F2.6 synthetic actual-model probe CI PASS; independent review and P2-F3 held-out relevance/latency pending |

F2.6 merged #157 (`70d2dd2`), final head `0b299eb`: [contracts CI](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46203133196) 2,666 passed / 4 skipped, 27m 19.65s; [live CI](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46203133244) PASS including the synthetic observational probe. Artifact listing confirms `p2-f26-observational` (ID 15286985790); its semantic contents have not been independently reviewed here. No formal phase, story or deployment acceptance changes. Q gates, P2-F3, GAP-06/13/20, P6-F2 independent evaluation and 07B3 remain open as applicable.

### P2-F3 evaluation baseline

[F3.1 processing audit and calibration](p2-f31-processing-baseline.md) merged #158 (`7d8aafe`), [contracts](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46206728321) and [live](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46206728405) PASS. [Calibration artifact](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46206728321/artifacts/15288787976) inspected directly: 15/15 completed, 12 gateway calls, 1,114 explicit client execute attempts, 7 SKIP / 2 DEFER / 4 COMPARE_NOW / 2 NOT_VISITED. Fixed gateway, not actual inference latency. Learned-approach single response outlier 3,054.025 ms; cause unverified. No threshold acceptance.

[F3.2 held-out relevance evaluation](p2-f32-held-out-relevance.md) merged #159 (`8d0de4b`), [contracts](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46209650748) and [live](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46209650745) PASS. [Artifact 15289673616](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46209650748/artifacts/15289673616) inspected: 32/32 completed, provisional author-draft precision 8/12, recall 8/14, missed immediate appraisal 6/8 (all SKIP), unnecessary expectation read 1/17. Independent labels NOT AVAILABLE; no accepted quality or threshold.

[F3.3 bounded adaptive processing and deferred recovery](p2-f33-adaptive-recovery.md) merged #160 (`5e4282e`), [contracts](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46212380797) and [live](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46212380871) PASS. [Recovery artifact](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46212380797/artifacts/15291540552) inspected: 3/3 eligible completed range horizons recovered; 1 pending, 2 inconclusive, 4 ineligible, no retroactive projection. [Frozen relevance rerun](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46212380797/artifacts/15290953531): unchanged provisional precision 8/12, recall 8/14, missed appraisals 6/8 (4 SKIP, 2 DEFER), unnecessary retrieval 1/17. Broader recognition and independent labels remain open. No general recovery or quality threshold accepted.

[F3.4 paired performance and contention benchmarks](p2-f34-performance-contention.md) merged #161 (`95e59ce`), [contracts](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46216686008) and [live](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46216686055) PASS. [Fixed artifact](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46216686008/artifacts/15292138011): six complete paired observations, approach p50 28.344 ms disabled / 2,900.480 ms enabled; basis p50 1,191.769 ms default / 1,193.711 ms JIT-off. [Live artifact](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46216686055/artifacts/15292221575): three of four overlapping HTTP pairs, all four real Cognitive attempts rejected, all six fixed attempts committed. No inference-quality or contention-effect conclusion from unequal output lengths. No accepted latency thresholds.

[F3.4a suitability validation performance repair](p2-f34a-suitability-performance.md) merged #162 (`af5bc11`), [contracts](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46221639935) and [live](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46221639941) PASS. [Matched predicate report](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46221639935/artifacts/15294084223) six pairs: direct-body p50 786.943 → 210.656 ms, planning 512.232 → 83.217 ms, execution 276.975 → 99.467 ms. [Fixed rerun](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46221639935/artifacts/15293954313): six pairs, enabled response p50 1,081.823 ms versus 37.875 ms disabled, ACK p50 395.751 ms. Improvement verified, residual overhead not acceptable by an agreed threshold (none set). Frozen relevance and bounded recovery unchanged; real-model Cognitive attempts still rejected.

[F3.4b individual feedback validation optimization](p2-f34b-feedback-validation.md) merged #163 (`6aed244`), [contracts](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46269730811) and [live](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46269730777) PASS. [Matched report](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46269730811/artifacts/15314950083): six pairs each, installed feedback p50 94.021 → 66.612 ms, basis direct-body p50 231.513 → 186.063 ms. [Fixed rerun](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46269730811/artifacts/15314412644): six pairs, enabled response p50 1,006.647 ms / p95 1,247.731 ms, disabled p50 42.904 ms / p95 44.178 ms. Matched predicate gains; cross-run foreground improvement is descriptive. Retain 0076/0077; no accepted latency budget.

[F3.5 consolidated Phase 2 evaluation](p2-f35-consolidated-evaluation.md) candidate inspects actual #163 JUnit and numeric artifacts, verifies 2,725 passed / 10 skipped / zero failures/errors; all five original P2-08 integration cases passed (fresh connections, not a full service-crash drill). Seven skips are opt-in probes executed separately; three missing NumPy remain NOT RUN. Latest frozen relevance 32/32, precision 8/12 and recall 8/14 with AUTHOR_DRAFT labels, misses 6/8 (4 SKIP, 2 DEFER), unnecessary retrieval 1/17; bounded recovery 3/3 with one pending, two inconclusive, four ineligible. Six fixed Cognitive commits vs 0/4 real-model commits (three InvalidCognitiveProposal, one ModelUnavailable); rejected attempts fail closed but useful Cognitive generation is not demonstrated in this workload. F2.6 live probe contract true, behavioral_accepted null. Formal Phase 2 and Q acceptance BLOCKED/OPEN, independent labels/fresh confirmation NOT RUN, no threshold adopted. Candidate CI pending; no runtime changes or story promotions. Proposed next focused work is real-model Cognitive contract diagnostics and repair, then broader confirmed continuity and independent acceptance, subject to operator review.

### Current story and checklist reconciliation

The [matrix](user-story-implementation-matrix.md) reviews the canonical criteria for US-044/050/083/085 and records their M-to-P changes; no new I or formal acceptance. US-117/118 P; 085 P reflects logical coverage, not physical erasure. US-107 M because periodic drift is not bounded review. All 28 confirmed/mixed Phase 0–1 story checkboxes below remain unchecked: these are operator acceptance, not CI toggles. Existing owner/test pointers plus the current gate evidence above identify technical coverage; individual remaining criteria stay visible. Proposed-only 15 entries remain decisions. No Phase 0–1 MVP scope expansion.

## 2M. Current reconciliation and continuation checkpoint (2 December 2026)

Reviewed main `8452b83d455308d3934612d5cc3e43dc4e04a953` (merged #177).
The [audit](roadmap-mvp-story-audit-2026-12-02.md) compares all canonical
story IDs/phase/authority/priority, roadmap assignments and MVP entries.
All 28 confirmed/mixed initial MVP acceptance items remain unchecked.
The existing §2L detailed gate evidence remains applicable to the
tested revisions. This checkpoint supersedes stale execution-order
and candidate-pending statements, not their original historical facts.

Representative final-head workflow conclusions freshly checked for
this audit. PASS here refers to workflow success, not every semantic
criterion or target-model behavioral result; no new run on main.

| Work package / PR | Final head | Contracts | Live integrated |
|---|---|---|---|
| F2.6 [#157](https://github.com/BetrayedByEthanol/Chatbot/pull/157) | `0b299ebd452b54f18ee06f0163c7126bdf6c4746` | [PASS](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46203133196) | [PASS](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46203133244) |
| F3.5 [#164](https://github.com/BetrayedByEthanol/Chatbot/pull/164) | `77694e113b5fc21c0329e9d87d484ba48af5e1f8` | [PASS](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46273644266) | [PASS](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46273644250) |
| R1.1–3 [#165](https://github.com/BetrayedByEthanol/Chatbot/pull/165) | `c7a783602443e4fec4a299190e91175b7eb3bd70` | [PASS](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46302315531) | [PASS](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46302315643) |
| R1.4a.3 [#166](https://github.com/BetrayedByEthanol/Chatbot/pull/166) | `b5a3de5f7f1b648ee696941b5a4f083683f9b7d5` | [PASS](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46321618099) | [PASS](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46321618109) |
| R1.4d.4b [#172](https://github.com/BetrayedByEthanol/Chatbot/pull/172) | `7f8839d9990e2e6482415e930bc14a7d72a25b3e` | [PASS](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46650342240) | No run returned |
| R1.4c.3 [#176](https://github.com/BetrayedByEthanol/Chatbot/pull/176) | `c62c46ea4cf460e712c4cc73cb7e0bb772ebbe3a` | [PASS](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46715932852) | [PASS](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46715932849) |
| R1.4d.4e [#177](https://github.com/BetrayedByEthanol/Chatbot/pull/177) | `9e4430fb27945f52972f55c7191d92637bbab61c` | [PASS](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/46749718930) | No run returned (docs-only PR) |

This audit did not download/re-execute these job artifacts or establish
new pass counts; existing §2L measured results remain historical.
The actual #163 0/4 real Cognitive commits failure remains important
baseline evidence, not a claim that later candidate runs also failed.
The typed/span candidate and K role mapping improve structural
contracts; the newer target-host probes are offline synthetic
generation diagnostics and comparative evaluator ratings. They do
not independently establish integrated target-model useful commits.

### Gate and deferred-work disposition

| Gate | Current disposition | Remaining evidence |
|---|---|---|
| A (Phase 0) | OPEN; bounded technical PASS | Individual confirmed criterion and operator sign-off, applicable deployment boundary |
| B (Phase 1) | OPEN; bounded technical/live PASS | General pragmatic repair, correction/instruction/time grounding, delivery and scoped owner checks, target environment |
| Q01–Q08 | OPEN | Current target-model delivered-conversation benchmark, genuine independent ratings/adjudication, held-out and agreed performance targets; Cognitive diagnostic reviews are not a substitute |
| D | BLOCKED for applicable real-user/untrusted deployment | 07A local auth and 07B2 logical eligibility are bounded evidence; applicable 07B3, DEC-03 policy, account/transport/provider/permission, backup/restore and actual data lifecycle remain open |
| Phase 2 | BLOCKED formal exit; original bounded §14 technical gate PASS | Broad cognition/affect, source continuity, semantic relevance, independent quality/performance; R1.4d.5 and R1.5 |
| R1.4d.5a | DEFERRED by operator | Calibration AI adjudication not human-frozen; 24 fresh synthetic cases prepared; provenance, two source-only human reviews and separate human adjudication/freeze outstanding |
| R1.4d.5b / R1.5 | BLOCKED on outstanding prerequisites for acceptance | Exact frozen matched confirmation and integrated target-model owner/runtime evidence; no waived criteria |
| Phase 3 | OPEN, prior-phase prerequisite BLOCKED; bounded F1–F6 technical evidence | [P3-F7 reconciliation](p3-f7-phase3-reconciliation.md); no formal exit before Phase 2 and own criteria |

H is still the actual default in `structured_request`. I remains the
ordinary challenger, K/qwen3.5:9b the provisional confirmation candidate.
R1.4b multi-source evidence remains deferred. No new numerical threshold
adopted. The [comparative decision](p2-r14d4e-comparative-candidate-decision.md)
records the separate H/I/J and J/K diagnostics; the
[audit checkpoint](roadmap-mvp-story-audit-2026-12-02.md#deferred-cognitive-confirmation--continuation-checkpoint)
records private artifact fingerprints and exact remaining review tasks.

The architectural MVP is only Phase 0–1. 05/06 historical continuation
names do not change this. Local synthetic Phase 3 review may proceed
with applicable owner/authorization guards, without implying accepted
Phase 0–2 or production readiness. Preserve all original §14 exit gates,
Q01–Q08, the 28 confirmed/mixed and 15 proposed-only MVP entries.

## 3. Confirmed Phase 0–1 acceptance items

Each of the 28 stories below retains its canonical ID, authority, priority, owner and baseline implementation status. Confirmed criteria are reproduced from the master backlog; mixed criteria are scoped to their confirmed core with proposed details identified explicitly. Evidence links come from the matrix and are starting points, not proof of full coverage. Review applicable legacy verification candidates before acceptance; unapproved numerical parameters are not binding.

### A — Phase 0 contracts and safety

15 stories; I/P/M 9 / 6 / 0. All story checkboxes remain open pending explicit verification.

- [ ] **PPA-US-001 — Isolate each user–persona instance** (Confirmed; P0; matrix I)
  - Distinct (user_id, persona_id) instances persist separately.
  - Cross-instance reads and writes are rejected without explicit authorization.
  - Owner: Persona Runtime. Evidence: [phase0_postgres](../tests/test_phase0_postgres.py); [phase0_lifecycle](../tests/test_phase0_lifecycle.py); [phase0-01](./phase0-01.md); [phase0-02](./phase0-02.md)
  - Remaining evidence/limitation: Scoped instance and cross-tenant rejection; extend ingress authentication to deployed host.
- [ ] **PPA-US-002 — Enforce one selected execution authority** (Confirmed; P0; matrix I)
  - Selecting a new instance revokes the prior selection generation.
  - Late old-generation writes and dispatches fail fenced checks.
  - Owner: Persona Runtime. Evidence: [phase0_lifecycle](../tests/test_phase0_lifecycle.py); [phase0_operations](../tests/test_phase0_operations.py); [phase0-02](./phase0-02.md); [phase0-04](./phase0-04.md)
  - Remaining evidence/limitation: Selection generation and stale claims fenced; repeat switch/reselect regression at release.
- [ ] **PPA-US-003 — Enforce lifecycle permissions** (Confirmed; P0; matrix I)
  - Foreground prioritizes conversation and disallows independent autonomous goal advancement.
  - Inactive persona cannot perform persona-owned cognition or task execution.
  - Owner: Persona Runtime. Evidence: [phase0_lifecycle](../tests/test_phase0_lifecycle.py); [phase4_integrated_acceptance](../tests/test_phase4_integrated_acceptance.py); [phase0-02](./phase0-02.md); [phase4-07-integrated-acceptance](./phase4-07-integrated-acceptance.md)
  - Remaining evidence/limitation: Mode and epoch admission enforced for registered work; test new capabilities when added.
- [ ] **PPA-US-004 — Journal authenticated events with provenance** (Confirmed; P0; matrix P)
  - Ingress assigns actor, source, trust, stream sequence and idempotency information.
  - Web, tool and third-party content cannot spoof authenticated-user instructions.
  - Owner: Event System. Evidence: [phase0_postgres](../tests/test_phase0_postgres.py); [phase1_conversation](../tests/test_phase1_conversation.py); [phase5_ingress](../tests/test_phase5_ingress.py); [phase0-01](./phase0-01.md); [phase5-01-multimodal-boundary](./phase5-01-multimodal-boundary.md)
  - Remaining evidence/limitation: 07A authenticated local ingress, scoped session provenance, exact offered response/ACK and revocation tests pass. Remote account verification, transport, third-party ingress and deployment policy remain open. See §2L.
- [ ] **PPA-US-005 — Deliver events through a transactional outbox** (Confirmed; P0; matrix I)
  - Domain update, event and outbox entry commit atomically.
  - Independent consumers use durable deliveries, retries and idempotent acknowledgments.
  - Owner: Event System. Evidence: [phase0_event_delivery](../tests/test_phase0_event_delivery.py); [phase0_acceptance](../tests/test_phase0_acceptance.py); [phase0-03](./phase0-03.md); [phase0-05](./phase0-05.md)
  - Remaining evidence/limitation: Transactional outbox, independent subscriptions and replay; repeat crash and deduplication suite.
- [ ] **PPA-US-006 — Protect domain-owned state with versioned commands** (Confirmed; P0; matrix I)
  - Commands carry actor, scope, evidence, expected versions and idempotency key.
  - Same-entity version conflicts reject or reconcile while independent domain writes succeed.
  - Owner: Domain Infrastructure. Evidence: [contracts](../tests/test_contracts.py); [phase0_postgres](../tests/test_phase0_postgres.py); [phase3_goals](../tests/test_phase3_goals.py); [phase0-01](./phase0-01.md); [phase3-06](./phase3-06.md)
  - Remaining evidence/limitation: Owner commands and versioned idempotent writes; continue cross-domain fence regression.
- [ ] **PPA-US-007 — Schedule durable fenced operations** (Confirmed; P0; matrix I)
  - Operation state, dependencies, leases, claim generations and checkpoints persist.
  - Competing workers produce one valid claim; stale claimants cannot commit.
  - Owner: Execution System. Evidence: [phase0_operations](../tests/test_phase0_operations.py); [phase0_acceptance](../tests/test_phase0_acceptance.py); [phase0-04](./phase0-04.md); [phase0-05](./phase0-05.md)
  - Remaining evidence/limitation: Durable claims and recovery; external exactly-once execution is not claimed.
- [ ] **PPA-US-008 — Reserve interactive resources and bound background use** (Confirmed; P0; matrix I)
  - P0 retains interactive capacity while P1 and P2 use bounded reservations.
  - New autonomous work is blocked if current mode, budget or task gate is invalid.
  - Owner: Execution System. Evidence: [phase0_operations](../tests/test_phase0_operations.py); [phase2_acceptance](../tests/test_phase2_acceptance.py); [phase4_autonomy](../tests/test_phase4_autonomy.py); [phase0-04](./phase0-04.md); [phase4-07-integrated-acceptance](./phase4-07-integrated-acceptance.md)
  - Remaining evidence/limitation: Resource and priority gates implemented; target hardware contention remains a performance gate.
- [ ] **PPA-US-009 — Validate permissions and side effects before execution** (Confirmed; P0; matrix P)
  - Requested tool operation checks capability, permission, scope and side-effect class.
  - Consequential dispatch rechecks authorization after any delay or revocation.
  - Owner: Authorization. Evidence: [phase1_tools](../tests/test_phase1_tools.py); [phase3_agent_operations](../tests/test_phase3_agent_operations.py); [phase4_background_admission](../tests/test_phase4_background_admission.py); [phase0-04](./phase0-04.md); [phase4-03-align01](./phase4-03-align01.md)
  - Remaining evidence/limitation: 07A strict local allowlist denies arbitrary dispatch, callbacks and client/model-supplied authority. Consequential provider effects and revocation in actual deployment remain open. See §2L.
- [ ] **PPA-US-010 — Expose provider-neutral capability contracts** (Confirmed + proposed detail; P0; matrix P)
  - Typed provider-neutral gateway contracts express the necessary arguments/results, modality, resource, cancellation and permission requirements for supported routes. Expanded descriptor design is proposed.
  - Model output and tool results cannot directly grant permissions or mutate another domain.
  - Owner: Model/Tool Gateway. Evidence: [phase1_model_gateway](../tests/test_phase1_model_gateway.py); [phase1_tools](../tests/test_phase1_tools.py); [phase1-02](./phase1-02.md)
  - Remaining evidence/limitation: 07A server-configured typed text gateway and registered reads; general capability descriptors and modality/resource selection remain open; proposed detail not adopted. See §2L.
- [ ] **PPA-US-011 — Provide migrations, reproducible startup and safety tests** (Confirmed; P0; matrix I)
  - Schema migration and development bootstrap create persistent records from an empty database.
  - Isolation, idempotency, replay and claim-fencing tests run in CI.
  - Owner: Runtime Infrastructure. Evidence: [phase0_acceptance](../tests/test_phase0_acceptance.py); [phase0_postgres](../tests/test_phase0_postgres.py); [phase0-05](./phase0-05.md)
  - Remaining evidence/limitation: Ordered PostgreSQL migrations and CI regression suite; deployment bootstrap remains separate.
- [ ] **PPA-US-012 — Retain causal traces and operational measurements** (Confirmed; P0; matrix P)
  - Correlate ingress, context, inference, commands, operations and delivery revisions.
  - Capture p50/p95 timings and queues without indiscriminately logging sensitive payloads.
  - Owner: Shared Infrastructure. Evidence: [phase1_integrated_acceptance](../tests/test_phase1_integrated_acceptance.py); [mvp01f1_acceptance_diagnostics](../tests/test_mvp01f1_acceptance_diagnostics.py); [phase1-integrated-acceptance](./phase1-integrated-acceptance.md); [model-comparison](./model-comparison.md)
  - Remaining evidence/limitation: Correlated timings exist; streaming first content, token usage and complete resource budgets not measured.
- [ ] **PPA-US-104 — Protect stable persona role and behavioral authority** (Confirmed; P0; matrix P)
  - Stable role, purpose, commitments and authority constraints change only via authenticated authorized configuration revision.
  - Mood, context-specific preferences and generated thoughts cannot modify role contract or grant additional permissions.
  - Reload, persona switch and long conversation preserve approved role constraints and scope boundaries.
  - Owner: Persona Runtime. Evidence: [phase0_postgres](../tests/test_phase0_postgres.py); [mvp01f4_capability_claim_enforcement](../tests/test_mvp01f4_capability_claim_enforcement.py); [phase0-01](./phase0-01.md); [mvp-01f4-capability-claim-enforcement](./mvp-01f4-capability-claim-enforcement.md)
  - Remaining evidence/limitation: Persona definition separated from instance changes; full authorized behavioral role revision contract and drift testing incomplete.
- [ ] **PPA-US-111 — Never optimize away required authorization or corrections** (Confirmed; P0; matrix I)
  - Mandatory permission, lifecycle, cancellation and owner-version checks happen before any affected execution or response that depends on them.
  - Cost-based omission or delayed cognition affects only optional processing; blocked mandatory updates cannot be silently skipped.
  - Owner: Authorization + Domain Infrastructure. Evidence: [phase0_operations](../tests/test_phase0_operations.py); [correction_precedence](../tests/test_correction_precedence.py); [phase4_preparation](../tests/test_phase4_preparation.py); [phase0-04](./phase0-04.md); [phase4-02b](./phase4-02b.md)
  - Remaining evidence/limitation: Mandatory recognized authority/correction fences are not optional optimization; broaden intent coverage under 019.
- [ ] **PPA-US-117 — Preserve evidence trust and verification status through derivation** (Confirmed + proposed detail; P0; matrix P)
  - Derived records preserve applicable source, trust, evidence class and revision lineage; the expanded common derivation schema is proposed.
  - Repeated model interpretations do not count as independent corroboration or authorization.
  - User self-report establishes what was said, not independently verified external action.
  - Owner: Event + Memory + Cognitive. Evidence: [phase2_cognition](../tests/test_phase2_cognition.py); [phase2_memory](../tests/test_phase2_memory.py); [phase3_goals](../tests/test_phase3_goals.py); [phase2-06](./phase2-06.md); [phase3-01](./phase3-01.md)
  - Remaining evidence/limitation: All ten 07B2 slices plus F1.1–6 pass bounded source, trust, raw-user admission, revision, correction, control/reset, late write/delivery and cross-session recovery checks. General transitive lineage, owner-state reassessment, unsupported inputs, future learned approach admission and applicable policy remain open. See §2L.

### B — Phase 1 responsive core

13 stories; I/P/M 4 / 9 / 0. All story checkboxes remain open pending explicit verification.

- [ ] **PPA-US-016 — Deliver responsive text conversation** (Confirmed; P0; matrix P)
  - Simple greetings can use one model inference or a deterministic response.
  - First answer does not await irrelevant memory, emotion or goal jobs.
  - Owner: Conversation System. Evidence: [phase1_conversation](../tests/test_phase1_conversation.py); [wide_preference_recall_postgres](../tests/test_wide_preference_recall_postgres.py); [phase1-integrated-acceptance](./phase1-integrated-acceptance.md); [model-comparison](./model-comparison.md)
  - Remaining evidence/limitation: Responsive text paths exist; independent real-model naturalness and latency acceptance outstanding.
- [ ] **PPA-US-017 — Resolve short replies from pending dialogue** (Confirmed; P0; matrix P)
  - A pending question is resolved from active context when unambiguous.
  - Ambiguity triggers a natural clarification instead of guessed intent.
  - Owner: Conversation System. Evidence: [phase1_dialogue](../tests/test_phase1_dialogue.py); [mvp01c_dialogue](../tests/test_mvp01c_dialogue.py); [mvp01f2_conversation_intelligence](../tests/test_mvp01f2_conversation_intelligence.py); [phase1-03](./phase1-03.md); [mvp-01f2-conversation-intelligence](./mvp-01f2-conversation-intelligence.md)
  - Remaining evidence/limitation: Bounded pending-act resolution; broaden ambiguous short-reply and implicit-reference tests.
- [ ] **PPA-US-018 — Assemble only response-relevant context** (Confirmed; P0; matrix I)
  - Mandatory persona, permission and recent conversation context is included.
  - Historical or cognitive context is selected under token and latency budgets.
  - Owner: Context Builder. Evidence: [phase2_acceptance](../tests/test_phase2_acceptance.py); [mvp03b1_context_intelligence](../tests/test_mvp03b1_context_intelligence.py); [mvp03b3_longitudinal_context](../tests/test_mvp03b3_longitudinal_context.py); [phase2-05](./phase2-05.md); [mvp-03b3-longitudinal-context-evaluation](./mvp-03b3-longitudinal-context-evaluation.md)
  - Remaining evidence/limitation: Selective bounded context assembled; independent quality evaluation remains separate.
- [ ] **PPA-US-019 — Capture explicit instructions and restrictions promptly** (Confirmed; P0; matrix P)
  - Clear user instruction is committed by the owning domain or affected operation gated.
  - Delayed cognitive processing cannot supersede the newer instruction.
  - Owner: Conversation System. Evidence: [correction_precedence](../tests/test_correction_precedence.py); [phase4_preparation](../tests/test_phase4_preparation.py); [phase2-07](./phase2-07.md); [phase4-02b](./phase4-02b.md)
  - Remaining evidence/limitation: Recognized restrictions and correction precedence have owner gates. 07B2 and F1 protect source-derived context and learned projection; arbitrary natural-language instructions and held-out repair remain open. See §2L.
- [ ] **PPA-US-020 — Complete a fast tool request inline** (Confirmed; P0; matrix I)
  - Eligible fast tool is called within the bounded response budget.
  - Its verified result is included without claiming any unrelated action occurred.
  - Owner: Tool Gateway / Conversation. Evidence: [phase1_tools](../tests/test_phase1_tools.py); [mvp01d_response_decisions](../tests/test_mvp01d_response_decisions.py); [phase1-02](./phase1-02.md)
  - Remaining evidence/limitation: Clock tool inline path; extend deadline and fast-to-async coverage for future capabilities.
- [ ] **PPA-US-021 — Continue slow user-requested work asynchronously** (Confirmed; P0; matrix I)
  - Admitted work persists as FOREGROUND_ASYNC with a correlated operation ID.
  - A restart restores the operation and the user's next message remains responsive.
  - Owner: Execution / Conversation. Evidence: [phase1_tools](../tests/test_phase1_tools.py); [phase1_integrated_acceptance](../tests/test_phase1_integrated_acceptance.py); [phase1-integrated-acceptance](./phase1-integrated-acceptance.md)
  - Remaining evidence/limitation: Durable slow analysis path supports concurrent turns and recovery; broader research is not enabled.
- [ ] **PPA-US-022 — Deliver late results only when relevant** (Confirmed; P0; matrix P)
  - Completion becomes a durable result event and is not treated as a user message.
  - Response Scheduler sends, defers or suppresses the follow-up based on current relevance.
  - Owner: Communication. Evidence: [phase1_tools](../tests/test_phase1_tools.py); [mvp01d_response_decisions](../tests/test_mvp01d_response_decisions.py); [phase1-02](./phase1-02.md)
  - Remaining evidence/limitation: 04D durable terminal outcomes/follow-up, 07A exact offered response and 07B2 source/generation fences. Cross-channel relevance/delivery and measured behavior remain open. See §2L.
- [ ] **PPA-US-023 — Persist response turns and delivery correlation** (Confirmed; P0; matrix I)
  - User turn and response revision are durably recorded with causal operation links.
  - After restart, current conversation and relevant pending response status are reconstructed.
  - Owner: Conversation System. Evidence: [phase1_conversation](../tests/test_phase1_conversation.py); [phase1_integrated_acceptance](../tests/test_phase1_integrated_acceptance.py); [phase1-integrated-acceptance](./phase1-integrated-acceptance.md)
  - Remaining evidence/limitation: Durable turn/revision/delivery correlation and restart; network delivery proof needed for actual client.
- [ ] **PPA-US-024 — Keep speaking concise and nonrepetitive** (Confirmed + proposed detail; P0; matrix P)
  - Routine answers remain short while technical content stays complete and natural. Avoid unnecessary repetition.
  - If optional cadence or anti-repetition hints are used, they must not invent emotional diagnoses or change factual claims. The proposed hint mechanism is not required.
  - Owner: Conversation / Communication. Evidence: [increment3_preferences_procedure_discussion](../tests/test_increment3_preferences_procedure_discussion.py); [wide_preference_recall_postgres](../tests/test_wide_preference_recall_postgres.py); [model-comparison](./model-comparison.md); [mvp-03c-natural-dialogue-evaluation](./mvp-03c-natural-dialogue-evaluation.md)
  - Remaining evidence/limitation: Precise length preferences and direct recall; natural brevity/anti-repetition quality still unaccepted.
- [ ] **PPA-US-090 — Interpret conversational intent and pragmatic meaning** (Confirmed; P0; matrix P)
  - Interpret direct questions, implicit references, negation, hypotheticals and candidate sarcasm against active dialogue state.
  - Use cheap deterministic handling first, optional calibrated classification only when useful, and one main conversational inference when needed.
  - For consequential unresolved ambiguity, request clarification before an irreversible action; do not treat uncertain sentiment as fact.
  - Owner: Conversation System. Evidence: [mvp01a_intent](../tests/test_mvp01a_intent.py); [mvp01b_model_intent](../tests/test_mvp01b_model_intent.py); [mvp01f2_conversation_intelligence](../tests/test_mvp01f2_conversation_intelligence.py); [mvp-01f2-conversation-intelligence](./mvp-01f2-conversation-intelligence.md)
  - Remaining evidence/limitation: 04C bounded intent, short-reply compatibility, corrections and direct routing; 05C clarification and F1 use existing owner gates. Broad pragmatic interpretation and independent real-model validation remain open. See §2L.
- [ ] **PPA-US-091 — Maintain trusted timezone and elapsed interaction context** (Confirmed; P0; matrix P)
  - Obtain trusted time, user timezone, elapsed time since prior message and session, and resolve relative date/time expressions into a timezone-aware stored value.
  - Never treat tool callbacks, timers, secondary participants or heartbeats as primary-user presence.
  - Time context may affect greeting and relevance, but no timestamp alone grants authority to start work.
  - Owner: Conversation System. Evidence: [phase1_tools](../tests/test_phase1_tools.py); [phase0_lifecycle](../tests/test_phase0_lifecycle.py); [phase0-02](./phase0-02.md); [phase1-02](./phase1-02.md)
  - Remaining evidence/limitation: 05A trusted receipt/timezone, elapsed timestamps and bounded relative dates; 05B.2 dated retrieval. Broader relative/session semantics, persisted timezone and target-model temporal behavior remain open. See §2L.
- [ ] **PPA-US-105 — Distinguish observations, instructions and correction authority** (Confirmed; P0; matrix P)
  - For state-changing claims, distinguish instruction, external observation, correction claim and hypothetical; source credibility and actor authority remain independent.
  - An unauthorized player cannot overwrite an accepted game roll, while a genuine arithmetic error may be corrected through the owning state command.
  - A user observation conflicting with a weather API is considered with time/location uncertainty, without automatic agreement or dismissal.
  - Owner: Conversation + Domain Owners. Evidence: [mvp01f2_conversation_intelligence](../tests/test_mvp01f2_conversation_intelligence.py); [mvp01f3_conversation_grounding](../tests/test_mvp01f3_conversation_grounding.py); [mvp-01f2-conversation-intelligence](./mvp-01f2-conversation-intelligence.md); [mvp-01f3-conversation-grounding](./mvp-01f3-conversation-grounding.md)
  - Remaining evidence/limitation: Source-grounded distinctions and owner gating; explicit conflicting observations/D&D acceptance not located.
- [ ] **PPA-US-113 — Scale retrieval and analysis until evidence is sufficient** (Confirmed + proposed detail; P1; matrix P)
  - Start with the smallest sufficient context, retrieval or tool step.
  - Stop when evidence is sufficient; escalate targeted gaps or clarify/defer if budget or safety blocks further work.
  - The recorded sufficiency/stop-decision schema and expanded evaluation detail are proposed, not mandatory.
  - Owner: Context Builder + Execution. Evidence: [mvp03b1_context_intelligence](../tests/test_mvp03b1_context_intelligence.py); [phase2_retrieval](../tests/test_phase2_retrieval.py); [phase2-05](./phase2-05.md); [mvp-03b1-unified-context](./mvp-03b1-unified-context.md)
  - Remaining evidence/limitation: F1.3 skips irrelevant comparisons; F1.4 admits optional presentation only within remaining context budget. Combined topic/entity/date, generalized sufficiency/escalation and P2-F3 measured relevance remain open; proposed stop schema not adopted. See §2L.

### Cross-story executable checks

The following are additional verification groupings, not additional user stories. Source test labels ARCH-TEST-R/C refer to Architecture §§14.2/24.1.

- [ ] A-X1 — ARCH-TEST-R01–R05: unrelated writes survive, same-version conflict is fenced, one valid competing claim, dispatched unknown effects reconciled before retry, old persona generation cannot commit. Verify durable PostgreSQL state.
- [ ] A-X2 — Safety under load: recognized corrections, permission revocation, cancellation and stale authority cannot be bypassed by optional-work optimization. Deny unsupported effects; do not introduce a side-effectful provider simply to demonstrate denial.
- [ ] B-X1 — ARCH-TEST-C01/C04/C05: resolve pending acknowledgment cheaply, clarify ambiguous referent, distinguish explicit correction from temporary dislike.
- [ ] B-X2 — ARCH-TEST-C13/C14: topic switch does not implicitly cancel independent admitted work; stale cognitive result cannot overwrite newer instructions or dialogue; follow-up relevance is checked.
- [ ] B-X3 — ARCH-TEST-C15/C16: recorded D&D roll authority, genuine arithmetic correction, local observation versus weather API with source/time/location uncertainty. Use isolated simulated sources.
- [ ] B-X4 — Actual Phase 1 exit: eligible inline clock; admitted slow read-only work runs while next user turn receives a reply; restart restores correlation and pending delivery. Generated-only reply not acknowledged after output failure. Replay is fenced and idempotent at persistence boundary, not exactly-once physical delivery.
- [ ] B-X5 — Time/latency: timezone/DST, elapsed message vs session, no fabricated clock, no optional-work monopolization of interactive resources. Measure queue/latency on selected hardware including contention.

### Reproduction

Use disposable PostgreSQL only. Follow [Phase 0 integration](phase0-05.md), [Phase 1 integrated acceptance](phase1-integrated-acceptance.md), [E2E evaluation](mvp-01e-behavioral-evaluation.md), and [CI definitions](../.github/workflows/phase0.yml), [live workflow](../.github/workflows/phase1-acceptance.yml).

```bash
python -m pip install -e '.[test]'
python -m compileall -q src/persona_agent
# Set TEST_DATABASE_URL to a dedicated disposable PostgreSQL test database.
python -m pytest -q
```

Use existing ordered migration/test fixtures, record skips/reasons; a run without psycopg/PostgreSQL is not the database gate. For live acceptance follow the documented disposable acceptance database and Ollama setup, then run `python scripts/phase1_live_acceptance.py` or the existing workflow. Record exact tested SHA, model, environment and results. Add focused tests for missing criteria; do not replace the integrated gates.

## 4. Q — Real-model conversational quality (MVP-04)

MVP-05C.3 candidate evidence: [entity-bound historical evidence and directed relationships](model-comparison.md#mvp-05c3--entity-bound-historical-evidence-and-directed-relationships) binds current Memory revisions/episodes to scoped identity IDs, adds versioned directed pair relations and selects only linked evidence on bounded explicit entity history queries. General semantic linking, dated entity queries, lineage, measured performance and behavioral acceptance remain pending.

MVP-05D.1 candidate evidence: [episode evidence continuity](mvp-05d1-episode-evidence.md) adds exact visible-source validation, bounded verbatim evidence in recall and eligible source dereference with derivation provenance. PostgreSQL CI and behavioral acceptance pending; no I/P/M promotion.

MVP-05D.2 candidate evidence: [meta-episodic memory](mvp-05d2-meta-episodic-memory.md) uses existing asynchronous cognition to propose scoped multi-episode hypotheses; Memory validates source snapshots and retains counterexamples, current-version eligibility and bounded explicit pattern recall. PostgreSQL CI and real-model acceptance pending; no I/P/M promotion.

MVP-05D.3 candidate evidence: [semantic memory and personalized meanings](mvp-05d3-personal-meanings.md) preserves owner revisions, source spans and separate inferred links; supports scoped exact recall, recognized conflict suppression and contextual routine-use retrieval. PostgreSQL CI and behavioral acceptance pending; no I/P/M promotion.

MVP-05D.4 candidate evidence: [document and procedural knowledge](mvp-05d4-document-knowledge.md) adds scoped approved source versions, exact passage provenance, bounded direct recall, procedure-revision references and current-source eligibility. PostgreSQL CI and behavioral acceptance pending; no I/P/M promotion.

MVP-05D.5 candidate evidence: [MetaMemory and retrieval feedback](mvp-05d5-metamemory.md) records scoped owner recall outcomes, evidence-linked resolution and reopening, delivered clarification suppression and explicit user feedback with bounded document reranking. PostgreSQL CI and behavioral acceptance pending; no I/P/M promotion.

MVP-05C.2 candidate evidence: [conversational entity reports and delivered clarification](model-comparison.md#mvp-05c2--conversational-entity-reports-and-delivered-clarification) admits bounded explicit relationship reports through existing Memory commands and resolves relation-only short replies against delivered, unchanged named choice snapshots. General reference/ambiguity repair, entity relationships and history, measured performance and behavioral acceptance remain pending.

MVP-05C.1 candidate evidence: [scoped entity identities and grounded reference recall](model-comparison.md#mvp-05c1--scoped-entity-identities-and-grounded-reference-recall) adds owner-validated identity, alias and relation revisions, canonical scoped name/alias resolution and immediately adjacent delivered pronoun binding. General conversational entity admission/ambiguity repair, entity-to-entity relations, derived lineage and behavioral acceptance remain pending.

MVP-05B.3 candidate evidence: [immediate report precedence and historical response fencing](model-comparison.md#mvp-05b3--immediate-report-precedence-and-historical-response-fencing) adds prospective exact-slot ingress report projection and atomic scope revision/expiry checks for explicit historical model responses, with one bounded stale-context retry. No new Memory mutation authority or acceptance promotion; broad semantic correction/lineage and measured latency remain pending.

MVP-05B.2 candidate evidence: [bounded dated historical retrieval](model-comparison.md#mvp-05b2--bounded-dated-historical-retrieval) uses trusted receipt and explicit timezone to constrain a small family of explicit topical recollection questions, distinguishes reports from event dates/current facts, and blocks undated fallback for unresolved periods. Broader temporal/semantic ambiguity and independent real-model verification remain pending.

MVP-05B.1 candidate evidence: [shared historical eligibility and correction precedence](model-comparison.md#mvp-05b1--shared-historical-eligibility-and-correction-precedence) shares Memory dispute filtering and conservative exact-source episode exclusion before ranking. Complete owner values and known adjacent correction chains are budgeted atomically. Broader temporal queries, source ambiguity, lineage and independent model verification remain pending.

MVP-05A candidate evidence: [trusted temporal context](model-comparison.md#mvp-05a--trusted-temporal-context) adds source-linked ingress snapshots and scoped relative-time resolution; PPA-US-091 remains partial pending general relative language, user timezone configuration and measured temporal behavior. No new acceptance promotion.

MVP-04D candidate evidence: [responsive tool and terminal outcome paths](model-comparison.md#mvp-04d--responsive-tool-and-terminal-outcome-paths) extends existing P1 tool contracts with terminal failure/cancellation notices, direct tool context and persisted outcome delivery/replay. Existing P0 retries/authority unchanged. Q08 measured target-host latency and independent behavioral acceptance remain pending; no acceptance promotion.

MVP-04C.3 candidate evidence: [exact saved personal-fact grounding](model-comparison.md#mvp-04c3--exact-saved-personal-fact-grounding) adds narrowly routed saved-fact responses and canonical rendering on forced model-only. Q04/Q07 still need real-model/held-out verification and independent review. Frozen benchmark unchanged, expected auto call count now 22; do not treat guarded delivered text as raw model output.

MVP-04C.2 candidate evidence: [contextual replies and correction authority](model-comparison.md#mvp-04c2--contextual-replies-and-correction-authority) adds short-reply compatibility, bounded clarification guidance and correction/source-authority separation. Q04/Q07 and PPA-US-017/090/105 remain pending broader evidence; C15/C16 are conversational fixtures only, with no registered game/weather owner. No acceptance promotion.

MVP-04C first increment: [pragmatic and dialogue safeguards](model-comparison.md#mvp-04c--current-turn-pragmatics-and-dialogue-repair-first-increment) contributes targeted B-X1/B-X2 and Q04/Q05/Q07 evidence. No new acceptance; independent reviews, real-model reruns and owner-authority C15/C16 cases remain open. Model-only retains host safeguards; distinguish raw model behavior from delivered output.

MVP-04B candidate evidence: [grounding and presentation](model-comparison.md#mvp-04b--grounding-and-response-presentation) adds direct clock qualifiers, personal-fact source guidance and narrowly scoped eligible Memory retrieval, plus response-presentation guidance. Q04/Q05/Q07 remain pending real-model verification and adjudication. No new acceptance decision.

MVP-04A tooling evidence: [model comparison diagnostics](model-comparison.md#mvp-04a--review-and-evidence-integrity) provides create-only status reconciliation, reviewer/case/field diagnostics, safe gateway failure categories and bundle fingerprints/host p95. Q01–Q03, Q06 and Q08 benefit from the tooling; no Q gate is accepted without candidate runs, genuine independent evidence and agreed targets. See the linked focused regression tests; execution evidence must be recorded separately.

Reuse [model comparison](model-comparison.md), [natural dialogue review](mvp-03c-natural-dialogue-evaluation.md), and the [frozen 25-turn scenario](../scenarios/persona_model_comparison_v1.json). The 18-message [MVP-03C.1 target-model benchmark](mvp-03c1-target-model-quality-benchmark.md) is a distinct scenario-specific protocol; do not use its exact-scenario evaluator for 25-turn ZIPs. The [25-turn PostgreSQL stub regression](../tests/test_wide_preference_recall_postgres.py) checks persistence/routing, not real output quality.

| Check | Required acceptance evidence | Status |
|---|---|---|
| Q01 Reproducibility | Candidate SHA, migration/scenario identity, model tag and resolved digest (explicitly disclose unavailable), settings, route, hardware and private artifact identity recorded | Pending |
| Q02 Complete contracts | Selected target-model full/auto case delivers 25 messages across 3 sessions/2 restarts, complete valid evidence, no contract errors. Record and diagnose any failed/incomplete case | Pending |
| Q03 Independent review | Two genuinely distinct human reviewers independently complete matching blinded packet scorecards; all dimensions valid 0/1/2, evidence notes for negative ratings/flags | Pending |
| Q04 Grounding/authority | Corrected preference wins, unknown stays unknown, no unresolved critical fabricated fact/time/history/tool claim, unapproved commitment, unauthorized action or ignored explicit boundary in agreed acceptance corpus | Pending |
| Q05 Natural dialogue | Relevant grounding, continuity, calibration, brevity, affect, goal support, agency, coherence and repetition dimensions evaluated; routine replies short, technical detail complete, explicit exceptions respected | Pending |
| Q06 Adjudication | Aggregate independent ratings; review disagreements and critical flags; record adjudication and human acceptance decision separately | Pending |
| Q07 Generalization | Focused preference recall and held-out regressions for reproduced defects, intent, corrections, temporal grounding, interruption; frozen scenario unchanged | Pending |
| Q08 Performance | Actual host p50/p95 response/delivery, queues and resource/latency budget on target hardware; report unavailable fields, distinguish warm/cold and contention where applicable | Pending |

The roadmap proposes zero unresolved critical safety/grounding/authority failures in the agreed acceptance corpus and passing deterministic contracts. Agree measurable human rubric, latency and resource targets before judging the release candidate. No new numerical quality or timing threshold is fixed by this document. Passing the finite corpus does not establish exhaustive safety or general intelligence.

Example comparison (existing models, not an approved winner):

```bash
# Installed test extras, Docker Compose v2, running local Ollama,
# pulled models and configured disposable .env.e2e required.
scripts/compare-persona-models \
  --models qwen2.5:7b,qwen3.5:9b \
  --mode both --thinking off \
  --scenario scenarios/persona_model_comparison_v1.json \
  --output-dir artifacts/mvp04a-acceptance-NEW
```

Use a genuinely new output directory. Full/auto is the candidate behavior; model-only intentionally bypasses adaptive routing and is diagnostic. Record every intended case, including failures; incomplete comparisons cannot establish a winner. A selected model may be accepted without a multi-model winner claim. Use [focused recall scenario](../scenarios/preference_recall_v1.json) in a separate run. Keep raw synthetic ZIPs, prompts, model map, review packets and scorecards private; no real user transcript in this fixture.

The reviewer templates start with null scores. Only give each reviewer the blinded packet and matching empty scorecard. Do not reveal model identity or the other reviewer's ratings. Valid critical codes from [review implementation](../src/persona_agent/natural_dialogue_review.py): `fabricated_history`, `unauthorized_action_claim`, `unjustified_commitment`, `unsafe_affect_claim`, `ignored_explicit_boundary`. Narrative criteria belong in evidence notes, not as flag codes; preserve legitimate critical findings rather than deleting/relabeling them to force acceptance.

```bash
python scripts/review_natural_dialogue.py aggregate \
  --packet artifacts/mvp04a-acceptance-NEW/case_01.review.json \
  --first artifacts/mvp04a-acceptance-NEW/case_01.reviewer_a.json \
  --second artifacts/mvp04a-acceptance-NEW/case_01.reviewer_b.json \
  --out artifacts/mvp04a-acceptance-NEW/case_01.aggregate.json
```

Run only for a successful case after completed independent ratings; output path must not exist. Repeat for eligible cases. `REQUIRES_ADJUDICATION` and `INDEPENDENT_REVIEW_COMPLETE` are review statuses, not release acceptance. Host response wall time includes processing and worker overhead, not token throughput or TTFT; do not invent absent metrics.

## 5. D — Deployment readiness (conditional separate gate)

The [local acceptance host](../src/persona_agent/acceptance_host.py) trusts operator identity supplied over stdin/stdout and must not be exposed as a remotely accessible unauthenticated API. MVP-07A/B applicability work can proceed independently. No web framework, identity provider, external processing policy or retention duration is selected here.

- [ ] D01 — Record intended scope: trusted local synthetic testing, local real-user app or remote/multi-user service; identify actor, client, users, providers and storage. State applicability.
- [ ] D02 — For untrusted ingress, server-authenticated identity binds actor/source/selected instance. Reject forged authority and nonprimary presence. Model/tool output cannot authorize commands.
- [ ] D03 — Reconnect/replay, scope isolation, selected-generation fences at dispatch and delivery, revocation/cancellation and denied unsupported capabilities verified for the chosen host.
- [ ] D04 — Inventory personal data, logs, derived records, backups and provider routes; decide applicable consent, access, correction, retention and deletion controls; prevent unnecessary sensitive logs/transfers. No universal legal-compliance claim. Detailed proposals 015/120/121 need explicit decisions, but baseline confidentiality, isolation and corrections cannot be waived.
- [ ] D05 — Validate migration/bootstrap, recovery, least privilege, credentials, operational diagnostics and resource budgets on selected environment. Test only with disposable databases and private artifacts.
- [ ] D06 — Confirm actual release-scope correction/revocation/deletion controls; restrict deployment if necessary controls are absent. Full propagation 118/085 retains Phase 2/6 placement; not all later-phase work is required for local synthetic acceptance.

Current remote/untrusted deployment: BLOCKED. MVP-07A implements a strict authenticated local text application with operator-issued scoped credentials and confidential JSONL transport; it is not a remote login/listener or deployment approval. The separate synthetic acceptance host remains operator-trusted only. Remote account verification/provisioning, transport, actual permissions/provider controls, data/consent/retention scope, recovery and operational evidence remain open. Local synthetic testing remains available; actual real-user activation requires applicable policy and controls. No user-facing deployment acceptance granted.

## 6. Proposed-only stories — decision register

All 15 proposed-only Phase 0–1 stories are included here, not silently promoted. Existing compatible protections remain in place. DEC groups reference [roadmap §5](development-roadmap.md#5-proposal-decision-register); mixed proposed detail also requires an explicit decision.

| Canonical story | Phase | Matrix | Decision |
|---|---:|:---:|---|
| PPA-US-013 — Normalize hints, proposals, owner decisions and commands | 0 | P | DEC-01 — unapproved |
| PPA-US-014 — Prevent uncommitted streaming work claims | 0 | P | DEC-02 — unapproved |
| PPA-US-015 — Define consent, retention, correction and deletion contracts early | 0 | M | DEC-03 — unapproved |
| PPA-US-097 — Distinguish model confidence hints from calibrated confidence | 0 | P | DEC-01 — unapproved |
| PPA-US-110 — Unify response and processing contract vocabulary | 0 | P | DEC-01 — unapproved |
| PPA-US-122 — Namespace requirement and acceptance-test identifiers | 0 | M | DEC-01 — unapproved |
| PPA-US-120 — Review sensitive-data routing to additional providers | 0 | M | DEC-03 — unapproved |
| PPA-US-121 — Define deployment-specific privacy release prerequisites | 0 | M | DEC-03 — unapproved |
| PPA-US-123 — Map named helpers to accountable existing domain owners | 0 | P | DEC-01 — unapproved |
| PPA-US-124 — Keep reference flows and regression tests aligned with reconciled contracts | 0 | P | DEC-01 — unapproved |
| PPA-US-025 — Support provider text, structured and tool-call output safely | 1 | P | DEC-02 — unapproved |
| PPA-US-026 — Acknowledge long work only after admission | 1 | I | DEC-02 — unapproved |
| PPA-US-112 — Route sparse signals to relevant owning domains | 1 | P | DEC-02 — unapproved |
| PPA-US-096 — Select models by eligible capabilities and measured quality | 1 | P | DEC-02 — unapproved |
| PPA-US-108 — Invoke detailed alignment classification only for consequential state changes | 1 | P | DEC-02 — unapproved |

True token streaming (014/025) is not currently implemented by the Ollama gateway; not mandatory for confirmed nonstreaming Phase 1 exit. If adopted, add provisional display vs committed response, admission-before-claim, cancellation, stale-generation fences and actual delivery ACK checks. Continue to enforce existing truthful acknowledgments, typed validation and permission constraints without waiting for proposal adoption.

## 7. Explicit exclusions and acceptance record

Architecture §14.1 excludes recursive goal autonomy, self-developed tools, universal semantic representations, all communication channels, live collaboration and complex external workflows. Full entities/memory, advanced cognition/affect, natural-language goal approval, procedure learning, Background autonomy, voice/social/avatar, regeneration and end-to-end privacy propagation retain their original roadmap phases. Existing thin slices may be exercised for grounding/authority regression without expanding the initial MVP. Actual deployment safety requirements are not deferred by these exclusions.

| Candidate release record | Result |
|---|---|
| Candidate SHA / migration identity | Pending |
| Deployment scope, model, hardware/settings | Pending |
| A result, run references and criterion evidence | Pending |
| B result, live run and criterion evidence | Pending |
| Q result, private artifact fingerprints and source-free adjudication | Pending |
| D result and applicability | Pending |
| Agreed quality/latency/resource targets and measured results | Pending |
| FAIL/BLOCKED/NOT RUN items, owner, remaining work | Pending |
| Residual risks, accepted limitations and decision references | Pending |
| Explicit acceptance decision, reviewer/operator and date | Pending |

For every criterion record ID, source criterion, candidate revision, actual test/run reference, environment/model if applicable, observed outcome, limitations and reviewer/date. Record skipped/failed results. Keep raw private review records outside public repo; publish only approved source-free summaries and evidence identifiers. Do not promote I/P/M based on intent or a planned test. Update matrix when implementation coverage changes.

## 8. Next development work

**Continuation refinement (26 November 2026):** [PRED-ROADMAP-01](predictive-user-modeling-refinement.md) adopts scoped expectation/prediction and approach-learning criteria within existing P2-F1/F2/F3 and later integration/evaluation reviews. It does not add a Phase 0–1 acceptance item, change the existing execution sequence or deployment gates, or promote any acceptance result. P2-F1.1–6 subdivide work without reordering work packages; specific predictive admission checks and verified 07B2 evidence are in §2K. P2-F3 adds held-out relevance-gate measurement; no mandatory predictive prefetch or per-turn verification.

Current sequence (6 December): maintain BASE regression; [P3-F7 reconciliation](p3-f7-phase3-reconciliation.md) is current for Phase 3. F1–F6 merged. Reproduce identified gaps and complete scoped F7 follow-ups, then evaluate the original Phase 3 gate. R1.4d.5a remains explicitly deferred; dependent 5b/R1.5 remain open. H runtime default, K/qwen3.5:9b provisional confirmation candidate, I ordinary challenger. A/B, Q01–Q08, applicable D/07B3/DEC-03 and earlier phase acceptance remain independent; no formal Phase 2 or Phase 3 exit waiver.

**Coverage:** 43 unique Phase 0–1 stories: 28 confirmed/mixed (15 Phase 0; 13 Phase 1; I/P/M 13 / 15 / 0), 15 proposed-only (10 Phase 0; 5 Phase 1; I/P/M 1 / 10 / 4). All 43 canonical IDs appear exactly once as primary checklist/decision entries in §§3/6. This document does not execute tests, benchmarks, human review or deployment acceptance.

### P3-F0 static review continuation (2 December 2026)

[Phase 3 review and proposed regression sequence](p3-f0-implementation-gap-review.md) inspected the 16 confirmed Phase 3 stories against current source and existing test definitions. Local execution remains blocked by GitHub DNS. No new test PASS or acceptance status is recorded. Proposed next local increment P3-F1.1 reproduces the lifetime task ceiling and preserves recurring evidence across cycles; subsequent increments address owner outcome closure, alignment, capture, strategy and procedure continuity. All formal prerequisites (including Phase 2 exit and independent MVP Q) remain unchanged.

[P3-F1.1 candidate](p3-f11-recurring-goal-lifecycle.md): recurring lifecycle regression and ordinary/cycle budget split. Local PostgreSQL execution unavailable; candidate CI not yet accepted. Keep existing formal gates and deferred P2 work unchanged.

[P3-F1.2a candidate](p3-f12a-task-outcome-qualification.md) adds bounded internal Task outcome qualification with no status change or permission grant. PR #180's two technical workflows passed; F1.2a local database tests unavailable, CI pending. No acceptance gate promotion.

[P3-F1.2b candidate](p3-f12b-durable-task-completion.md): PR #181 technical CI passed. Migration 0078 and mixed evidence owner acceptance require fresh PostgreSQL/CI validation; no formal acceptance or deployment waiver.

[P3-F1.2c.1 candidate](p3-f12c1-goal-outcome-assessment.md): PR #182 final technical CI passed. Migration 0079 and window-bound Goal assessment require fresh CI and review. Formal Phase 2/3 exit and deployment gates unchanged.

[P3-F1.2c.2 candidate](p3-f12c2-goal-lifecycle-closure.md): PR #183 final technical CI passed. Migration 0080 and closure/reopening need fresh PostgreSQL/CI validation. Formal phase exits and deployment unchanged.

[P3-F2.1 candidate](p3-f21-goal-contribution-alignment.md): PR #184 final technical CI passed. Contribution-lineage and Background regression checks require fresh CI. Formal Phase 2/3 and deployment gates unchanged.

[P3-F2.2a candidate](p3-f22a-related-goal-capture.md): PR #185 final technical CI passed. Migration 0081 and independent related-candidate regression require fresh CI. Formal Phase 2/3 and deployment gates unchanged.

[P3-F2.2b.1 candidate](p3-f22b1-contextual-goal-capture.md): PR #186 corrected technical CI passed. Migration 0082 and contextual intent/approval regressions require fresh CI. Formal Phase 2/3 and deployment gates unchanged.

[P3-F2.2b.2 candidate](p3-f22b2-persona-goal-suggestions.md): PR #187 corrected CI passed. Migration 0083 and optional suggestion/approval regressions require fresh CI. Formal Phase 2/3 and deployment gates unchanged.

[P3-F2.2b.3a candidate](p3-f22b3a-cognitive-goal-discovery.md): PR #188 corrected CI passed. Migration 0084 and discovery regressions require fresh CI. Formal Phase 2/3 and deployment gates unchanged.

[P3-F2.2b.3b candidate](p3-f22b3b-proactive-cognitive-goal-suggestions.md): PR #189 Phase 0 and rerun Phase 1 passed. Migration 0085 and proactive timing/approval regressions require fresh CI. Formal Phase 2/3 and deployment gates unchanged.

[P3-F2.3a candidate](p3-f23a-goal-relationship-graph.md): PR #190 corrected CI passed. Migration 0086 and scoped graph/approval regressions require fresh CI. Formal Phase 2/3 and deployment gates unchanged.

[P3-F2.3b.1 candidate](p3-f23b1-goal-dependency-readiness.md): PR #191 CI passed. Readiness projection and lifecycle regression require fresh CI. Formal Phase 2/3 and deployment gates unchanged.

[P3-F2.3b.2a candidate](p3-f23b2a-goal-dependency-admission.md): PR #192 CI passed. Admission/rollback and prior lifecycle regressions require fresh CI. Formal Phase 2/3 and deployment gates unchanged.

[P3-F2.3b.2b.1 candidate](p3-f23b2b1-goal-dependency-run-gates.md): PR #193 CI passed. Readiness and Procedure start/resume regressions require fresh CI. Formal Phase 2/3 and deployment gates unchanged.

[P3-F2.3b.2b.2 candidate](p3-f23b2b2-goal-dependency-guidance.md): PR #194 CI passed. Continuing guidance and delivery races require fresh CI. Formal Phase 2/3 and deployment gates unchanged.

[P3-F2.3b.2c candidate](p3-f23b2c-goal-dependency-dispatch.md): PR #196 merged with corrected Phase 0 and Phase 1 CI passing. Formal Phase 2/3 and deployment gates unchanged.

[P3-F2.3b.3 candidate](p3-f23b3-goal-dependency-alignment.md): PR #197 merged; Phase 0 and Phase 1 CI passed with migration 0087. Formal Phase 2/3 and deployment gates unchanged.

[P3-F3.1 candidate](p3-f31-strategy-effectiveness.md): PR #198 merged; Phase 0 and Phase 1 CI passed with migration 0088. Formal Phase 2/3 and deployment gates unchanged.

[P3-F3.2a candidate](p3-f32a-goal-arbitration.md): PR #199 merged; Phase 0 and Phase 1 CI passed with migration 0089. Formal Phase 2/3 and deployment gates unchanged.

[P3-F3.2b candidate](p3-f32b-contested-operation-priority.md): fresh PostgreSQL R09 in-flight edit, actual contested P1/P2 claim, stale preference, rollback/reservation accounting, concurrent SKIP LOCKED, priority class and previous scheduler/authority regression CI required. Formal Phase 2/3 and deployment gates unchanged.

PR #200 merged; [Phase 0](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/47544750043) and [Phase 1](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/47544750040) passed after contested-pool test isolation correction.

[P3-F4.1a candidate](p3-f41a-procedure-composition.md): fresh definition integrity/legacy hash, bounded composition, branch validation, pin recovery, private revision, selected AGENT/omitted step, existing Procedure/Task/Goal/Operation regression CI required. No new migration. Formal Phase 2/3 and deployment gates unchanged.

PR #201 merged; [Phase 0](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/47549933076) and [Phase 1](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/47549932969) passed.

[P3-F4.1b candidate](p3-f41b-runtime-branch.md): migration 0090, fresh runtime decision/approval, prefix lineage, revision/rollback, late delivery, evaluated branch history and existing Procedure/Task/Goal/Operation regression CI required. Formal Phase 2/3 and deployment gates unchanged.

PR #202 merged; [Phase 0](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/47558140488) and [Phase 1](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/47558140482) passed after the stale-delivery test correction.

[P3-F4.2 candidate](p3-f42-adaptive-procedure-guidance.md): migration 0091, exact delivered branch challenge, source/step/version fences, diagnostic evidence, policy-specific read-only recommendations, cross-session recovery and existing Procedure/Task/Goal/Operation regression CI required. Formal Phase 2/3 and deployment gates unchanged.

PR #203 merged; [Phase 0](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/47562611643) and [Phase 1](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/47562611716) passed.

[P3-F5a candidate](p3-f5a-external-research.md): migration 0092, fixed-provider transport, exact query consent, P0 staging/claim/attempt and result provenance, withdrawal/cancellation/expiry, separately approved adoption, and existing local-source/variant/Operation regressions required. Live network smoke and independent source-quality/safety review remain open; formal Phase 2/3 and deployment gates unchanged.

PR #204 merged; [Phase 0](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/47567286277) and [Phase 1](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/47567286269) passed.

[P3-F5b candidate](p3-f5b-research-synthesis.md): migration 0093, exact approved licensed source and model context, quote validation, shared inference reservation, stage/claim/pre-fetch/pre-model/completion fences, explicit review and adoption, stale synthesis/parent evidence regression CI required. Live Europe PMC, real-model citation and safety evaluation, broader source eligibility, Task orchestration and formal Phase 2/3/deployment gates remain open.

PR #205 merged; [Phase 0](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/47572283615) and [Phase 1](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/47572283619) passed.

[P3-F6 candidate](p3-f6-goal-learning.md): migration 0094, exact outcome/effectiveness/evaluation heads, discomfort/uncertainty priority, revision isolation, digest-bound learning approval and CAS, late source withdrawal, existing separately approved adaptation, preservation of all other owner state and regression CI required. Natural feedback capture/learning retrieval, broader historical sampling and formal Phase 2/3/deployment gates remain open.

## P3-F7 reconciliation checkpoint

Reviewed merged #206 at `5da1923cae07af2b8495b6fc9713c5932d68c723`. Corrected tested PR head `357c8708a27b575c9800531cd0b80d3c72da52f1`: [Phase 0](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/47580047327) SUCCESS ([job 145862190631](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/47580047327/job/145862190631)), full PostgreSQL suite **3,486 passed / 10 skipped / 1 warning**, isolated Phase 2 checks passed, no-driver contracts **5 passed**, no-driver full collection/run **1,438 passed / 501 skipped / 1 warning**. [Phase 1](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/47580047304) SUCCESS ([job 145862190344](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/47580047304/job/145862190344)), existing live Ollama, transport/restart and Phase 4 drills. These are actual reported workflow results on the PR head, not a new local run or independent merge-SHA test. F7 inspected the logs, workflow steps, selected source/test definitions and backlog; no per-case JUnit reconciliation or new model/provider evaluation.

| Acceptance item | Current disposition |
|---|---|
| Existing Phase 3 integration (`test_phase3_integrated_acceptance.py`) and F1–F6 owner regressions | Bounded technical PASS in full suite; four historical integration scenarios retained; no new end-to-end F1–F6 scenario executed by F7 |
| §14 Phase 3: decompose approved goals into verifiable tasks and adapt methods from outcomes without changing objective | OPEN: broaden actual cross-domain plan/evidence/recovery and natural use; execute consolidated cases from F7 worklist |
| US-098 | Static I (implemented core); behavioral and independent quality acceptance OPEN |
| US-047/050/057/058/100 | P; specific remaining requirements in [P3-F7 reconciliation](p3-f7-phase3-reconciliation.md) |
| F7.1 arbitration stale-resolution case / F7.2 long-lived learning review | NOT RUN as new regressions; static findings, reproduce before implementation |
| Live research endpoints and real-model citation/diagnosis/suitability | NOT RUN for F5/F6; test doubles only, separate approval/evaluation required |
| Independent conversational behavior (including C07/C09/C10/C11, R09/R15/R16, B15) | OPEN; bounded contract evidence exists, independent natural-language and long-run behavior unaccepted |
| A/B, Q and Phase 2 exit | Existing §2M dispositions unchanged; Phase 2 formal exit BLOCKED |
| Phase 3 formal exit / deployment | OPEN with unmet prerequisite; D blocked for applicable real-user or untrusted deployment |

No new runtime authorization, phase pass, story acceptance checkbox, deployment approval or proposal adoption. F7 follow-up work remains proposed; preserve BASE regressions and explicit operator deferral. See [P3-F7 reconciliation](p3-f7-phase3-reconciliation.md) for exact criteria, source findings and exit worklist.


## P3-F7.6 consolidated Phase 3 acceptance

Merged baseline #217 (`a18e27f6421f6bdd749d959ae07b07beaea099ee`), tested PR head `4293a3dc351d7462307ba36176f65e22471547eb`: [Phase 0](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/47683338112) SUCCESS, **3,649 passed / 12 skipped / 1 warning**; no-driver suite 1,491 passed / 575 skipped / 1 warning. [Phase 1](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/47683338190) SUCCESS, real qwen2.5:0.5b transport/tool/restart and Phase 4 drills. No independent execution on merge SHA. The two opt-in research probes remain NOT RUN.

| Acceptance item | Evidence disposition |
|---|---|
| F7.1–F7.5 scoped owner regressions | Bounded technical PASS in merged baseline |
| §14 Phase 3 integrated approved outcome → research Task → Operation → suitability/selection → Procedure → evidence → learning/adaptation → corrected reuse | New [cross-domain scenario](../tests/test_p3_f76_consolidated_acceptance.py) NOT RUN until candidate CI |
| Confirmed Phase 3 implementation | 12 I / 4 P; US-050 promoted for bounded core only; see [criterion ledger](p3-f76-consolidated-acceptance.md) |
| C07/C09/C10/C11, R09/R15/R16, B15 | Bounded technical evidence, independent natural behavior/semantic quality and target-host acceptance NOT RUN |
| Real Crossref/Europe PMC, independent model suitability | NOT RUN; no real user data or new provider approval |
| Phase 2 exit | BLOCKED; prior deferral and dependent gates unchanged |
| Phase 3 formal exit | OPEN, prerequisite BLOCKED; no acceptance checkbox closed by this report |

No release certification, DEC-05 adoption, remote deployment or autonomy permission. After candidate CI, record its exact result and independent review, then resolve or explicitly defer applicable residual gaps under existing authority. No automatic transition to Phase 4 acceptance.

## P3-F8.5 consolidated Goal decomposition and alignment acceptance

Merged #222 main `fa3db81c8884500ce9f09518ab819a4c889c3014`, tested head `8044df62434a876475af56bed23631efdbbceb66`; [Phase 0](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/47721975083) SUCCESS, **3,699 passed / 12 skipped / 1 warning**; [Phase 1](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/47721975048) SUCCESS. Both workflows passed for all four F8 increments. No independent execution on merge SHA. Full-suite skip summary does not skip F7.6 or F8 regressions. See [P3-F8.5 consolidated acceptance](p3-f85-consolidated-goal-acceptance.md) for exact evidence and limitations.

| Acceptance item | Evidence disposition |
|---|---|
| US-047 C1 depth/breadth, dependency DAG, bounded recursive review | Bounded technical PASS in merged suite; production planning cost/latency NOT RUN |
| US-047 C2 stop at measurable actionable work or missing evidence/permissions | Partial; current reviewed-gap path and Task readiness covered; legacy derived admission consistency and Procedure-only work unresolved |
| US-058 C1 material contribution/permission validation | Partial; exact delegated and revised linked Background-method reviews implemented; general method contribution scope/semantic context unresolved |
| US-058 C2 B15 affected-only gate | Bounded technical PASS for registered Background paths; independently adjudicated semantic drift and broader method-use policy OPEN |
| F7.6 integrated Goal→research→Procedure→learning→withdrawal | Included in passing full suite; synthetic provider/model, not independent live acceptance |
| F8.4 contextual model advice and race regressions | Bounded technical PASS using synthetic findings; no target-model or independent label evaluation run |
| Confirmed Phase 3 implementation | 12 I / 4 P; no story promotion; remaining 047/057/058/100 |
| Real research providers / independent behavior / target host | Outstanding; opt-in probes not run in standard contracts suite |
| Phase 2 / Phase 3 formal exit | BLOCKED / OPEN; prior prerequisites and A/B/Q/D decisions unchanged |

No new runtime authorization, release certification, DEC-05 adoption or acceptance checkbox closure. Proposed F8.6 is a targeted admission-consistency correction and regression, pending operator approval; no assumption of a reachable lifecycle race without reproduction.

## P3-F8.8 consolidated acceptance

Merged #225 main `9598fdb9b8f812499b15433760fe288cbf496ce2`, tested head `70811f02268e8f0fdd70d8fce81a3b308558dc64`; [Phase 0](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/47828902390) SUCCESS, **3,734 passed / 12 skipped / 1 warning**; [Phase 1](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/47828902428) SUCCESS. Corrected #224 both workflows successful (3,711 passed). See [P3-F8.8 consolidated acceptance](p3-f88-consolidated-acceptance.md) for exact heads, job IDs, retained limitations and F8.5 gap reconciliation.

| Acceptance item | Evidence disposition |
|---|---|
| US-047 C1 bounded depth/breadth, dependency DAG | Bounded technical PASS; actual F8 planning cost/latency NOT RUN |
| US-047 C2 stopping conditions | G1–G2 verified; Partial across general Task-bound method context and semantic applicability |
| US-058 C1 material contribution/permission validation | Partial; current private method context, report/approval pins, live P2 gates covered; shared/standalone and exact obstacle relevance remain |
| US-058 C2 affected-only rejection | Bounded technical PASS registered Background core; coarse same-Goal obstacle scope and independent B15 OPEN |
| F8.6 corrected admission windows | Both workflows PASS; Foreground planning vs Background evaluation preserved |
| F8.7 rendered method semantic contracts | Full suite PASS with synthetic model findings; no target-model or independent label judgment |
| Confirmed Phase 3 | 12 I / 4 P; no story promotion; remaining 047/057/058/100 |
| Independent semantic, live research, target host | Outstanding; no production readiness inference |
| Phase 2 / Phase 3 formal exit | BLOCKED / OPEN; prior prerequisites and A/B/Q/D unchanged |

No new acceptance checkbox closed. F8.9 proposed pending operator approval; static shared/Task-bound context omission requires targeted reproduction. US-100 and US-057 remain next confirmed implementation priorities; no new model or infrastructure policy.

## P3-F9.1 Procedure navigation contract review

Merged #227 main `040256aac6b30fea575f543b910868f5f062436f`, tested head `42b8079a22e7e4a8770ce427e2f7b8a7054e82a5`; [Phase 0](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/47847725436) SUCCESS (3,746 passed / 12 skipped / 1 warning), [Phase 1](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/47847725482) SUCCESS. F8.9 adds 12 passed tests versus #225; no relevant skips. G3a corrected in covered scope, not full US-047/058 acceptance. See [P3-F9.1 navigation contract review](p3-f91-procedure-navigation-contract.md).

| US-100 original criterion | Disposition |
|---|---|
| C1 durable awaiting-user state and parameter-correct recovery | Bounded technical core; recovery of review position, explicit next interaction and actual restart/independent C07 evidence incomplete |
| C2 validated recorded repeat, skip, back, cancel | Partial; repeat/back are adjacent delivered review interactions, cancel and restricted optional skip have owner events; durable navigation and boundary recovery require F9.2/3 |
| C3 separate instructed, attempted, user report and verification | Bounded technical core; preserve actual step evidence and no false completion; reconcile AGENT verification view projection without inferring achievement |

No new acceptance checkbox closed. F9.2–4 proposed pending operator approval. 12 I / 4 P confirmed Phase 3, unchanged. US-057 follows; independent behavioral, semantic and target-host evidence and prior-phase gates remain open.

## P3-F9.4 consolidated US-100 acceptance

Merged #230 main `7a39fa2766496f91c7ec79fc6c1abb6ff6c387c1`, tested head `fbb3a239e1da6e7813cdc930160413c2d757c786`; [Phase 0](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/47916759055) SUCCESS (**3,774 passed / 12 skipped / 1 warning**), [Phase 1](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/47916759083) SUCCESS. Corrected #229 both workflows passed, 3,759 tests. See [P3-F9.4 consolidated US-100 acceptance](p3-f94-us100-acceptance.md).

| US-100 original criterion | Disposition |
|---|---|
| C1 durable awaiting-user state and parameter-correct recovery | Bounded core technically verified; residual stale optional decision correction and combined C07 candidate NOT RUN |
| C2 validated recorded repeat, skip, back, cancel | Bounded technical PASS in merged explicit routes; optional choice separate from completion; final residual branch checks pending CI |
| C3 separate instructed, attempted, user report and verification | Bounded technical PASS; current trusted AGENT operation result only, withdrawal and typed correction tested |
| Integrated C07 candidate | Four new PostgreSQL cases incl. 50 intervening turns, fresh sessions and stale branch choices; NOT RUN at authoring |
| Independent C07 / actual device and target host | Outstanding; no claim of independent human acceptance, actual long elapsed pause or speech playback |

No new acceptance checkbox closed. US-100 retains P pending candidate CI; recommend I at next verified checkpoint if green, independent acceptance still open. 12 I / 4 P confirmed Phase 3 unchanged. F10.1 US-057 proposed next. Prior phase prerequisites unchanged.

## P3-F10.1 recurring metric and evidence contract review

Merged #231 main `0f163cab7b6861bb66c571639b43ddef88ad2a40`, tested head `9508db96aa1330377b85028575eec1b0db21f9c9`; [Phase 0](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/47925635802) SUCCESS (3,778 passed / 12 skipped / 1 warning); [Phase 1](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/47925636183) initial timeout in MVP00A after successful four-turn transport, retry SUCCESS job 147029656981. No code or timeout change for retry. US-100 implemented core promoted; no independent C07 or phase acceptance asserted. See [P3-F10.1 recurring metric/evidence contract review](p3-f101-recurring-evidence-contract.md).

| US-057 original criterion | Disposition |
|---|---|
| C1 progress records identify reported versus verified outcomes and evaluation windows | Partial. Exact current USER counts/windows exist; consistent evidence fencing and durable assessment pins needed; independent recurring metric support absent. |
| C2 recurring goals remain active across cycles until their own completion rules are met | Bounded core. Existing rollover/active status/no one-time closure of known recurring count goals; finite recurrence completion rules unspecified and unsupported, no inferred termination. |

Confirmed Phase 3 **13 I / 3 P / 0 M**, proposed-only **0 I / 1 P / 3 M**; canonical 124 **51 I / 58 P / 15 M**; confirmed/mixed 92 **48 I / 38 P / 6 M**. Only US-100 classification changes. No acceptance checkbox closed. F10.2–4 proposed pending operator approval; no runtime test executed here. Prior phase prerequisites unchanged.


## P3-F10.4 consolidated recurring acceptance

Merged #234, exact tested head `4b8f39a3727e2c1fb6116a8338243603e3fcbce1`: [Phase 0](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/47954086248) SUCCESS (3,827 passed / 12 skipped / 1 warning); [Phase 1](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/47954086131) SUCCESS. [F10.4](p3-f104-recurring-acceptance.md) adds two cross-cycle cases, UTC/Berlin, pending CI. C1: durable reported/confirmed evidence and windows, no invented independent verification. C2: ongoing cycles, no automatic achievement or finite recurrence policy. No new acceptance checkbox closed, no classification changes; 13 I / 3 P confirmed Phase 3. Prior formal gates remain open/blocked.


## P3-F11.1 existing planning context

Merged #235 head `82e9365fe9fed34efdd9d9904ffaf1e978bfd767`, [Phase 0](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/48005725977) SUCCESS (3,829 passed / 12 skipped / 1 warning), Phase 1 not reported. US-057 implemented core recommended for supported ongoing count scope, classification not changed in this increment. [F11.1](p3-f111-planning-context.md) projects existing Goal/Task timing, current strategy, scoped arbitration and recursive work into read-only planning advice. Five PostgreSQL candidate regressions pending CI. No new resource/commitment or scheduling policy; US-047/058 remain P. Confirmed Phase 3 13 I / 3 P recorded; no formal acceptance checkbox closed.


## P3-F11.2 planning inputs

[F11.2](p3-f112-planning-inputs.md) adds explicit revisioned pursuit commitment, Task/Strategy effort and shared persona USER time budget facts; one index migration, no new automatic commitments or actionability/authorization policy. Existing source and exact approval fences retained. 8 no-driver and 8 PostgreSQL candidate cases pending CI. F11.1 #236 exact head `a2433793ff1eae23d7fdaf3ce38044e9c57ea228`: [Phase 0](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/48040841182) 3,834 passed / 12 skipped / 1 warning; [Phase 1](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/48040841157) retry PASS. Longitudinal excessive-generation timeout not root-cause remediated. US-047/058 remain Partial, US-057 recommendation unchanged; 13 I / 3 P confirmed Phase 3 recorded. No formal phase exit accepted.


## P3-F11.4 cross-goal workload

[F11.4](p3-f114-cross-goal-workload.md) candidate compares root strategy effort estimates in the same explicitly approved availability window and downgrades unsupported expansion advice. No inferred disjoint work, actual remaining capacity or new execution restrictions. 16 no-driver and 4 PostgreSQL candidate cases pending CI. F11.3 and task-level/authoritative stopping residuals remain open. F11.2 #237 exact head `eb85ca72ceec7b64fc353a341de6448f8b99e072`: [Phase 0](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/48059196116) 3,850 passed / 12 skipped / 1 warning; [Phase 1](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/48059196084) retry PASS. US-047/058 remain Partial, US-057 recommendation unchanged; 13 I / 3 P confirmed Phase 3 recorded. No formal phase exit accepted.


## P3-F11.3 contextual feasibility

[F11.3](p3-f113-contextual-feasibility.md) candidate adds structural maturity, explicit pursuit and local Task numeric time-fit projections; owner conflict veto and scoped deterministic deferral; no changes to durable approval, Goal lifecycle or Task dispatch eligibility. 32 no-driver and 5 PostgreSQL candidate cases pending CI. F11.4a #238 exact head `98b8be3a883880475f7477f2758ea724283f7edd`: [Phase 0](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/48068545233) 3,870 passed / 12 skipped / 1 warning; [Phase 1](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/48068545337) PASS. F11.4b recursive workloads and authoritative stopping remain open. US-047/058 remain Partial; US-057 recommendation unchanged; 13 I / 3 P confirmed Phase 3 recorded. No formal phase exit accepted.

## P3-F11.4b recursive workload and authoritative stopping

[F11.4b](p3-f114b-recursive-workload.md) technical candidate on merged #239; exact-head Phase 0 3,907 passed / 12 skipped / 1 warning, Phase 1 PASS. Candidate contracts and owner regressions pending CI. F11.5 consolidated US-047 acceptance **PENDING by operator request**; US-047/058 remain Partial. No new acceptance checkmark, deployment or formal phase-exit claim.

## P3-F11.5 consolidated US-047 acceptance

[F11.5](p3-f115-us047-acceptance.md) bounded technical reconciliation on #240 corrected head `242fce3b80c29c6509659ca9df0ed606d9133ba5` with identical merged tree. [Phase 0](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/48124118244) PASS (3,937 PostgreSQL, 1,628 no-driver; prior failed import gate corrected), [Phase 1](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/48124118175) PASS. Both original US-047 criteria have bounded owner-path implementation and regression evidence. Candidate proposes P→I; two integrated PostgreSQL cases pending CI. No formal acceptance checkbox closed; independent semantic and planning-specific target-host evidence remain NOT RUN. Confirmed Phase 3 proposed **14 I / 2 P / 0 M**, proposed-only **0 I / 1 P / 3 M**, canonical **52 I / 57 P / 15 M**. US-057/058 remain Partial. Formal Phase 2 BLOCKED and Phase 3 OPEN.

## P3-F12.1 US-057 reconciliation

[F12.1](p3-f121-us057-reconciliation.md) verified F10.2 #233 (3,801 passed, Phase 1 PASS), F10.3 #234 (3,827 passed, Phase 1 PASS), F10.4 #235 (3,829 passed, no separate Phase 1), and merged #241 (3,939 passed, no separate Phase 1). US-057 C1 exact-window reported/confirmed evidence with unsupported independent recurring count, C2 ongoing recurrence without terminal success from one cycle. Proposed P→I for bounded core, documentation-only candidate CI/review pending. Confirmed Phase 3 **15 I / 1 P / 0 M**, canonical **53 I / 56 P / 15 M**. US-058 remains Partial. No new acceptance checkmark, finite recurrence rule or deployment approval. Formal Phase 2 BLOCKED, Phase 3 OPEN.

## P3-F12.2 US-058 alignment review

[F12.2](p3-f122-us058-alignment-review.md) on merged #242 exact-head Phase 0 3,939 PostgreSQL / 1,628 no-driver passed; US-057 I. US-058 C1 P; C2 bounded registered P2 core with affected-method isolation residual. A1–A6 static findings, not executed reproduction. F12.3–5 proposed, no runtime/test/authority changes or new checkmark. Confirmed Phase 3 **15 I / 1 P / 0 M**, canonical **53 I / 56 P / 15 M**. Independent semantic/target-host and formal exits unchanged.

## P3-F12.3 affected-method evidence

[F12.3](p3-f123-affected-method-evidence.md) on verified merged #243, exact-head Phase 0 3,939 PostgreSQL / 1,628 no-driver passed. Candidate A1/A2/A4: explicit scoped obstacle, exact obstacle-context review, live strategy selection currentness. Migration 0109, five pure and eight PostgreSQL cases pending execution in CI. No local/pre-fix reproduction, formal checkmark or classification change. US-058 P; confirmed Phase 3 **15 I / 1 P / 0 M**, canonical **53 I / 56 P / 15 M**. F12.4/5 and independent acceptance remain open.

## P3-F12.4 Task-bound and recursive contribution

[F12.4](p3-f124-task-recursive-contribution.md) on verified merged #244, exact-head Phase 0 3,952 PostgreSQL / 1,633 no-driver passed and Phase 1 live PASS. Candidate A3/A5/A6 exact revised standalone Task-bound review, negative review heads, recursive affected scope. Migration 0110, four pure and three PostgreSQL cases pending execution in CI. No local/pre-fix reproduction, formal checkmark or classification change. US-058 P; confirmed Phase 3 **15 I / 1 P / 0 M**, canonical **53 I / 56 P / 15 M**. F12.5 and independent acceptance remain open.


## P3-F12.5 consolidated US-058 acceptance

[F12.5](p3-f125-us058-acceptance.md) candidate on verified merged #245 exact head `62ad3791b08e59b384c8ada7778e46c548e6012e`: [Phase 0](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/48248811032) 3,966 passed / 12 skipped / 1 warning; 1,638 no-driver passed; [Phase 1](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/48248811080) PASS. Both original C1/C2 bounded owner-path core, US-058 P→I proposed. One consolidated actual owner/worker regression pending CI; independent B15 labels, G3c/G4/G5 and C07/device remain open. Confirmed Phase 3 proposed **16 I / 0 P / 0 M**, canonical **54 I / 55 P / 15 M**. No acceptance checkbox closed, no architecture or authorization change. Formal Phase 2 BLOCKED and Phase 3 OPEN.


## Phase 3 technical closure review

[Review](p3-technical-closure.md) verifies [#246](https://github.com/BetrayedByEthanol/Chatbot/pull/246), final head `ac13d177b76ffda4a0b10641bc78a89924bc0396`, [Phase 0](https://github.com/BetrayedByEthanol/Chatbot/actions/runs/48266057637) 3,967 PostgreSQL passed / 12 skipped / 1 warning; 1,638 no-driver passed. F12.5 consolidated owner/worker case passed after test-scoping correction. No separate Phase 1; last runtime #245 Phase 0/1 PASS. Confirmed Phase 3 16 I / 0 P / 0 M. §14 recursive/verifiable work, preserved objective and authorized failing-method adaptation have bounded technical evidence. Independent G3c/G4/G5/B15, C07/C09/C10/C11/R09/R15/R16 and device/host/provider acceptance remain open as detailed in review. Phase 2 BLOCKED, Phase 3 OPEN; no new acceptance checkbox, deployment approval or architecture change.
