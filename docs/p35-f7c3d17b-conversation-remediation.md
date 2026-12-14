# F7c3d17b — Persisted Conversation evidence remediation

## Baseline and boundary

PR #296 merged at `ee01079a2c2f1391296b88cccaa342b01ccabcde`, exact reviewed head `d13081269be829cbb383ec1ff5710dc916272649`. Phase 0 49184602371 and Phase 1 49184602397 passed. Architecture v2.5.1 domain ownership and the F7c3d15–17 exact review and remediation contracts remain authoritative. This slice implements non-destructive persisted exclusion of known Conversation and derived Memory evidence; it does not authorize erasure or change approved workflows.

## Exact owner effect

| Owner | Surface | Outcome |
|---|---|---|
| Conversation | response | RESPONSE_EXCLUDED |
| Conversation | summary | SUMMARY_EXCLUDED |
| Memory | episode | EPISODE_EXCLUDED |

Use the unchanged OwnerRemediationRequest wire fields with owner CONVERSATION or MEMORY, exact object UUID, exact current review UUID, and expected_version=0. The review must contain exactly one permitted matching identity and EXCLUDE_FROM_RECALL_REQUIRED decision; ambiguous cross-surface IDs fail closed. Version 0 means no exclusion marker, 1 means excluded; this is not a response delivery version or a Memory record version. No arbitrary value, source field, target table or action is accepted.

The immutable owner-remediation receipt itself is the persisted exclusion marker. This avoids a redundant mutable status or second copy of owner evidence. Migration 0154 adds exact typed outcome shapes, a unique scoped partial index preventing duplicate exclusion of each surface/identity across requests and an exact append proof. Existing receipt schema version, event type and historical digest formats remain unchanged for previous owner outcomes.

Preview independently proves known source linkage to the exact prepared target's withdrawn evidence. It does not merely trust the review or assign all content in an affected conversation to one Memory. Apply retains the existing principal-bound confirmation, policy/hold/expiry, pending target, exact inventory, request and owner row locks; it takes the historical watermark exclusively before committing the new marker, audit event and outbox atomically. A deferred trigger increments the existing historical revision only for these new exclusion outcomes. A subsequent effect needs a fresh inventory and review. Idempotent replay is historical-only and cannot append another marker.

## Known lineage

- Responses: exact input turn, persisted flattened raw-context source array (including nested assistant history), exact predictive/subjective/approach turn pins or a recorded Memory recall reference. The latter requires an actual withdrawn source of the reviewed Memory, not a generic historical watermark. This identifies known evidence dependencies, not semantic equivalence or complete content attribution.
- Summaries: exact model-visible source arrays; legacy NULL arrays conservatively use the original range and followup origins delivered into that range by summary creation. Exact fresh source arrays are authoritative even if a range spans withdrawn roots.
- Episodes: direct source or parent summary dependency; Memory remains the episode owner. Exclusion of a summary makes its dependent episodes ineligible without directly changing their state. The Memory owner may separately record an exact episode exclusion.
- The fixed cross-owner inventory uses the same response and summary proof functions and includes the exclusion marker state in the metadata digest. Existing episode, Cognitive, procedure and runtime linkage projections remain; unknown/legacy/broad/semantic/unrepresented links are still explicitly unresolved.

## Read and late-write barriers

The scoped marker is checked at replay/delivery under the historical read lock, in SQL response raw-lineage/current and derived-text predicates, and in the foreground presentation-only restoration branch. The existing summary-range and episode eligibility helpers also check marker state, so summary/episode context, diagnostic content, search, patterns and Cognitive episode dependency reads inherit the exclusion. Source user text is never rewritten or excluded merely because an independently sourced response was excluded. Historical DELIVERED/GENERATED status and ACK/event history stay intact. Bytes delivered externally cannot be recalled.

New legacy summary and episode deferred constraints check withdrawn summary ancestry (including legacy followup origins) or a persisted summary exclusion under the same historical fence. Existing F7c3d16/17 source/ancestry commit fences remain active. New eligible summaries with exact source arrays do not inherit an omitted source merely because it lies in the sequence range. No automatic rewriting, summarization, physical deletion or resurrection of old summaries is introduced. Existing bounded read/statement/identity and receipt limits remain; performance of the additional marker and lineage queries has not been measured on the target host.

## Administrative and restoration contracts

Existing trusted-local commands remain unchanged:
```sh
persona-admin memory-owner-remediation-preview < remediation.json
persona-admin memory-owner-remediation-apply --confirm APPROVAL_DIGEST < remediation.json
persona-admin memory-owner-remediation-receipt --request REMEDIATION_UUID
persona-admin memory-governance-checkpoint-v5
persona-admin memory-governance-verify-v5 --expected-sha256 TRUSTED_GOVERNANCE_V5_DIGEST
```

Governance v5 includes new function and trigger definitions, owner/outcome shape checks and the unique exclusion index. Full startup checks expected enabled boundaries. The v5 wire format is unchanged but post-migration schema digest differs; verify against a matching-schema independent checkpoint and re-baseline only after authorized migration. No startup or execution permission follows from a checkpoint.

All ten previous destructive activation CHECKs and unconditional deferred bundle-consumption denial remain unchanged. Overall dependency_closure_complete, owner_effects_verified, external_copies_verified, activation_ready, execution_authorized, erasure_confirmed and propagation_complete remain false.

## Validation and residual work

Four isolated pure contract cases passed locally (new two owner variants and both earlier command tests; exact contract/test Git blob hashes checked, existing Contract base reproduced). Real PostgreSQL regression added for inherited raw dependencies outside the current window, scoped response/summary/episode exclusion, exact fresh review, principal isolation, failure after receipt insertion, historical revision, idempotency, duplicate exclusion denial, unchanged response/delivery/history and independent evidence, late episode denial, schema/checkpoint. Full PostgreSQL integration and live acceptance not run locally; exact-head CI required.

Remaining: direct persisted exclusion/reconstruction of dialogue threads/referents/pending acts, tool followups and result/audio lineage, independently scoped Cognitive expectation/prediction/intention remediation, Goal/Task/Procedure evidence revalidation without changing approved objectives, shared publisher/consumer authority, unrepresented and semantic copy lineage, Background recovery, external/deployment/restore acceptance and final production erasure authorization. No F7c4 or Phase 3.5 closure.
