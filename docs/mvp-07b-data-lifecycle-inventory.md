# MVP-07B1 — Initial data lifecycle and provenance inventory

Baseline PR #130 plus candidate 0056. Architecture v2.5.1 §§5, 12, 19.3 and US-117/118/085; DEC-03 remains open. This inventory groups the migration/owner surfaces of the current modular monolith and identifies copies requiring a policy. It is not a live production deployment audit, exhaustive column-level lineage graph, deletion implementation or compliance certification. No retention period, consent or jurisdiction is inferred.

## Current development boundary

Existing `compose.e2e.yaml` binds PostgreSQL to loopback; `compose.terminal-review.yaml` explicitly provisions isolated short-lived review DBs with loopback port and local password. Existing local acceptance host is operator-only; candidate 07A is a local credential-bound JSONL adapter. Ollama provider requests may include personal conversation/context; server configuration is trusted, but a production provider/retention policy has not been selected. Do not enable external or untrusted deployment on this evidence.

**Planned P2-F1.1 addition (27 November 2026):** the [learning-control contract](predictive-user-modeling-refinement.md#611-learning-control-ownership-and-lifecycle) adds an Authorization/Governance-owned, instance-scoped versioned control and reset boundary; Cognitive/Relationship learned records and response projections depend on it. Inventory its authenticated command/event receipts, retained generations, evidence dependencies and derived outputs before activation. Disable is logical suppression; reset permanently excludes older learned generations from personalization, not physical erasure. Applicable retention, consent, deletion, backup and external-copy policies remain DEC-03/07B3 work. No implementation or deployment approval claimed.

## Persisted owner groups and dependent copies

| Owner / migration range | Private records and dependent copies to inspect | Initial invalidation concern |
|---|---|---|
| Runtime, Event and Operation (0001–0004; 0021–0028; 0042; 0056) | user/instance/selection/presence, events/outbox/receipts, leases, checkpoints, result refs, dependencies, background epochs and authorizations; credential digest and offers | Revocation fences; receipts/event payloads can retain historical data; don't delete shared FK history blindly |
| Conversation and Dialogue (0005–0007; 0032–0036; 0043–0044; 0052–0053) | verbatim turns, generated/delivered responses, followups/tool results, dialogue threads, intents, historical search projections, temporal anchors, goal/guidance evidence | Generated or replayed output may contain superseded private text; delivery-time dependency fence still needed |
| Memory (0008–0011; 0037; 0044–0051) | facts, preferences, meanings, candidates/revisions, evidence/support, summary/episode text, entity links/relations, pattern hypotheses, semantic components, knowledge documents/versions/passages, retrieval feedback | Existing current-source eligibility and historical fence are useful but incomplete; trace every source revision and index/cache copy |
| Delivered-approach evidence (0073; Conversation) | nullable capture origin on responses; private delivered observation, final-text digest, source input and delivery event refs, control/reset generation, bounded request/format descriptors | Exclude undelivered, disabled-period, reset and invalidated sources; digest and descriptors are private derived metadata, not independent evidence; include in 07B3 retention/erasure, no raw text duplication or personalization yet |
| Approach feedback (0074; Relationship) | immutable attribution metadata, feedback input/event and delivered observation references, control/reset generation, method, owner event/outbox | Exact later feedback only; unknown/contradictory and non-approach reports are not suitability evidence; logical suppression on either source withdrawal or reset; include all retained metadata/events in 07B3; no duplicated feedback text |
| Approach suitability (0075–0077; Relationship) | immutable scoped revisions, exact request digest, feedback references, control/reset generation, expiry, explicit correction notices, response lineage revision/current-turn pins | No global traits or text duplication. Both feedback and delivered sources must remain current; latest-only, reset/expiry/correction suppress old revisions and adapted output; include digest, refs, owner events and derived output in 07B3; 0076–0077 change only query shape, no persistent copy or retention change |
| Cognition, Emotion, Relationship (0012–0013; 0023; 0071–0072; relevant later semantic migrations) | reflections/intentions, appraisals and mood-contribution flags, exact affect correction notices, contextual appraisal events and comparison dependencies, user preference and relationship observations, critical updates | Derived inference is not verification; invalidate source-linked projections rather than silently overwrite or retain disputed claims; correction notices mask matching earlier estimates without asserting a replacement; appraisal events are historical, not prompt inputs; include both in applicable 07B3 retention/erasure inventory |
| Goal/Task/Procedure (0014–0020; 0024–0028; 0038–0042; 0052–0055) | approved objectives, evidence quotes, strategy candidates, task reports/corrections, run step history, private variant revisions, evaluation/adaptation, recurring slots and research pins | Domain-owned immutable history may include personal evidence; invalidated source must stop eligibility without fabricating a new outcome or changing approved goal |
| Notifications, speech, multimodal (0029–0031; ingress and output adapters) | notification requests, delivery/speech state, audio provenance, local audio inputs/outputs and provider buffers | Prevent post-revocation dispatch; account for file/provider copies; no assumed erasure from external devices |
| Shared procedure/template definitions and platform configuration (0001, 0004, 0016 and relevant grants) | shared reviewed versions, resource pools and operator/publisher grants | Distinguish shared assets from private variants; never export private experience or remove other users' authorized state |

This grouping is a starting point for the per-table/per-field owner inventory, including FK/event lineage and retained payload classification. Do not infer that every migration or table is fully covered by a single owner or that append-only tables are exempt from approved privacy obligations.

### P3.5-F1/F1b diagnostic and consent metadata (9 December 2026)

[F1](p35-f1-inspection-observability.md) merged #250; [F1b](p35-f1b-consent-collection.md) candidate adds inspection_consents, extends inspection_sessions and inspection_audit, and introduces diagnostic_collection_scopes/collected_diagnostics. Inventory separate credential digest, recipient/scope/class, source application-session references, grant/withdrawal provenance, access-decision metadata, anonymous denial aggregate, and bounded typed diagnostic correlation refs. No raw private text or prompt capture in these stores. Recheck consent/source credential on sensitive access; revoked/expired consent cannot grant new access. Collected metadata expires from reads within 15 minutes; bounded physical cleanup and seven-day credential/consent/audit maintenance require explicit host invocation. Quiet-scope, local buffer, WAL/backup, derived-deletion and external-copy policies remain DEC-03/07B3; no production privacy/erasure claim.

## Non-database copies

| Surface | Evidence / risk | Required operator decision |
|---|---|---|
| Local model/provider | `model_gateway.py` nonstreaming request context; inference observations and possible provider logging | Approved local or external endpoint, allowed sensitive context, logging and provider retention/erasure capability |
| Evaluation bundles | `target_model_benchmark.py`, behavioral/natural dialogue tooling; ZIPs contain private transcript, requests, snapshots, reviews and diagnostics; `artifacts/` gitignored | Synthetic-only default; explicit consent and access scope for real data; inventory exports and delete/revoke derived reviewer copies |
| App/CLI/worker diagnostics | stdout/stderr, errors, traces, command history, temporary buffers | No secrets/raw private payload in routine logs; decide diagnostic access and retention, distinguish sanitized audit metadata |
| Audio/adapters | ASR/TTS input/output, local files or external device/provider copies | Explicit capture/use/retention permissions; deletion capability for actual storage path |
| PostgreSQL backups/WAL/replicas | deployment-dependent, not evidenced as configured here | Backup encryption/access, restore-time revocation replay, deletion schedule and operator ownership |
| Source control/CI/artifact storage | local .env and artifacts ignored by .gitignore; CI test and benchmark artifacts | Do not upload credentials or private real-user transcripts. Inspect actual artifact retention and operator access before deployment |

## Next: 07B2 and 07B3

1. Confirm actual deployment scope and data processors, user/operator responsibilities, consent, sensitive-data route policy, access and retention/erasure requirements. Do not invent durations or jurisdiction.
2. Establish owner-specific lineage with source ID/revision/trust/privacy/expiry, current eligibility and version fence. Reuse existing memory_read_policy and deferred historical recall revision triggers; start with generated response source dependencies and delivery-time revalidation, including cached/replayed output. Treat withdrawn document strategy evidence, derived episode/pattern and cognition links explicitly; no generic trust elevation.
3. Define authenticated scoped correction/revocation commands and durable invalidation/outbox behavior. Prove late worker/response results cannot reintroduce revoked evidence; rebuild or invalidate indexes/caches. Plan end-to-end erasure separately for append-only history, FK graph, receipts, backups and exports. Audit without retaining erased private content.
4. Test tenant isolation, correction/expiry, superseded responses, provider copies, restoration and replay. No destructive changes to authoritative records until policy and owner contracts are reviewed.

07B1 initial inventory merged with PR #131. [07B2 first response-lineage increment](mvp-07b2-response-lineage.md) now addresses tracked cached/generated response eligibility and new derived assistant copies. Other owner-specific source invalidation, raw-turn and existing derived copies, policy and 07B3 remain open. Remote/untrusted deployment blocked by applicable 07A/07B gates.

### F2b inspection continuation

Private inspection reads eligible authoritative owner rows in place; it does not create a second private content store. The existing access-decision audit retains scope/action/outcome, not returned content. Migration 0117 adds nullable typed reaction guidance to the committed conversation response; it is intended context guidance, not observed expressed affect. The private projection applies the response/turn owner lineage gates. Explicit private export can create operator-owned copies outside runtime retention, and terminal history/recording is also outside runtime control. Consent revocation prevents future guarded reads but cannot erase previously delivered copies. These deployment and erasure obligations remain 07B3 work. Raw model I/O capture is not enabled.

### F2c bounded processing observations

Migration 0118 extends existing scoped, expiring diagnostic records with typed context categories, processing decisions, measured character counts/budgets, preparation attempt, and bounded eligible retrieval source IDs, ranks and scores. No query text, rejected private values, model prompt or tool result bodies are copied. Source references and measurements are still sensitive scoped metadata, subject to the existing audited inspection and retention contracts (not an erasure certificate). Delivered-response evidence in the consent-gated affect view is an owner-current reference, not expression measurement. See [F2c](p35-f2c-processing-diagnostics.md).

### F3a model registry and credential reference inventory

Migration 0119 stores immutable-through-owner-API configuration revisions: provider and model identifiers, allowed workloads/data, limits, policy ordering, instance narrowing, and opaque credential UUIDs/revocation markers. No raw API key field exists. The key is provisioned in the trusted local process environment, scoped by user and credential UUID; actual provider-side revocation and host-secret deletion/rotation remain operator responsibilities. The fixed synthetic probe stores only revision/profile/workload/outcome/time and audit correlation; no prompt or response bodies. Model registry revisions and probe audit history are not an erasure certificate. Cloud private disclosure is denied. See [F3a](p35-f3a-model-registry.md).

### F3b runtime dispatch inventory

Migration 0120 persists scoped model-dispatch identifiers, registry revision/profile/provider references, workload/capability/data class, causal owner reference and claim generation, bounded selection decisions, request character/output limits, lifecycle outcome and optional committed owner-result reference. No message bodies, prompts, model output, key values or provider error bodies are copied. Source and result identifiers are still scoped sensitive metadata. Active admissions are not automatically expired or purged: a stopped request requires explicit verified operator release. Durable attribution retention/erasure and provider-side retention remain open lifecycle obligations, not an erasure certificate. See [F3b](p35-f3b-runtime-routing.md).


### F7c3a — retention review records

Migration 0138 adds exact scoped immutable request-review metadata, opaque operator policy/inventory references, event/outbox and approval digest. Neither the original pending request nor Memory/source/revision copies are erased. Review is not an executable policy, retention period, consent or certification. The operator must assess all primary/derived/backup/provider/export surfaces above and obtain deployment-specific approval; no references constitute proof of actual copy inventory. Future owner erasure contracts must include the review records themselves and retained event/outbox metadata. Do not copy private inventory contents into the review, logs, or repository.


### F7c3b — publishing authorization history

Migration 0139 adds opaque grant UUID and immutable scoped withdrawal receipt with operator principal, audit instance, exact digest and event/outbox. Existing grant provenance remains; no private template or evidence contents copied. Withdrawal prevents future publication, not access to historical shared methods or private pinned variants. These authorization and audit identifiers remain within future retention/erasure inventory; no new deletion policy.


### F7c3d — scoped collected diagnostic retention

Migration 0140 records explicit owner policy revision, shortened maximum age, monotonic timestamp erasure boundary and immutable exact operator receipts. Existing diagnostic collection scope serializes the live store cutoff and late insert fence; no rewrite of sequence watermark. Previously exported copies, producer process buffers, WAL/backups/replicas, event history and other owners remain outside this bounded sink contract. Retention and erasure receipts retain scope, opaque approval references, digest, counts and event linkage; include them in eventual audit-retention inventory. No default policy installation or Memory erasure status change.


### F7c3d2 — bounded Memory erasure planning

Read-only exact pending request inventory enumerates known Memory identity/revision/support, same-slot candidate/source anchors, related response/summary/episode/cognitive dependencies, selected workflow and journal links. It emits only scoped IDs/counts and fixed classification, not source text or values. Counts overlap, bounded expansion is not transitive closure, legacy and external copies unresolved. Planning creates no retained inventory artifact or new policy. Migration 0141 prevents new revision/reactivation of an already pending Memory identity; existing inconsistent targets require remediation. Source-level late processing, authoritative erasure and restoration remain future contracts.


### F7c3d3 — exact source withdrawal

Append-only `memory_source_withdrawals` stores a separately approved whole-turn eligibility withdrawal and exact pending Memory request/version, authorization/disposition references, operator receipt and revision/event lineage. The existing historical recall watermark and source predicates fence known derived reuse and late Memory owner commits. No stored source or owner content is erased. Known shared active Memory links block; untracked semantic sharing and span-level redaction require further review. Inventory v2 distinguishes direct source links and already withdrawn anchors. The withdrawal receipt itself belongs in the eventual audit/restore policy; no backup/provider propagation or compliance certification.


### F7c3d4 — Memory owner preparation

`memory_erasure_preparations` stores an immutable metadata-only exact pending request receipt and bounded manifest digest/counts. Direct linked owner row writes/relinks/deletes are fenced after explicit preparation; existing Memory ID/slot and all actual content remain. Future tombstone separates non-content identity lineage from content, requires schema and replay/restore changes, and is not activated here. Unlinked copies and other owners remain unresolved. Preparation receipts and source withdrawal records themselves require approved audit retention and restoration.


### F7c3d5 — reserved content-free identity shape

Migration 0144 separates the parent/revision content shape from opaque identity and retained source/event FK metadata. Named activation CHECKs prohibit actual tombstones until reviewed erasure migration; no data is removed. Future null slot keys need no permanent hash and do not occupy live semantic slots. Typed identity/historical receipt reads expose no value, quote, fingerprint or arbitrary payload. Existing copy/withdrawal/preparation fences remain. Child content, source disposition, journal and backup/provider replay contracts remain mandatory before activation.


### F7c3d6 — Direct owner removal contract

Read-only exact prepared-identity preflight checks the existing frozen owner manifest, current review/historical pins, direct source withdrawal, FK shape and inactive tombstone guards. The proposed leaf-first removal and parent/revision content-clearing sequence applies only to exact linked rows. Journal counts are scoped top-level metadata, not approved retention or complete dependency closure. No actual deletion, receipt emission, schema change, or slot release; future exact owner transaction and independently approved retention/restore contracts required.


### F7c3d7 — Audit/replay and pre-activation restoration checkpoint

Trusted scoped audit projection exposes only exact linked candidate decision and validated historical write metadata plus bounded journal counts. Original fingerprints, keys, payloads, candidate text and source text remain stored and subject to approved owner disposition. Already withdrawn source bodies are masked for deterministic/model extraction replay; no new execution authority. Portable checkpoint contains only scoped counts and hashes of fixed governance/identity metadata and a historical revision floor, not hashes of user content. Store latest checkpoint and digest independently of the restored database under approved private audit retention. Read-only verification compares exact surfaces and local invariants, not physical copy closure or permission to restart. Post-activation tombstones, restore interlock, candidate mappings, journal redaction and provider/backup policy remain unresolved.
