# F7c3d11 — Post-activation restoration contracts and startup interlock

## Baseline and authority

PR #289 merged at `d22498e2e89e122b9cc4600021a032a890ca1e90`; corrected head `7d880a989ff35a62e1e206cdac691370e75cc8f4` passed Phase 0 49057494711 and Phase 1 49057494470; Codex reported no findings. Architecture v2.5.1 and the CRA-13 privacy/retention proposals remain the boundaries. No new migration, activation, schema mutation, owner removal or startup release authority.

## V2 offline checkpoint

V1 remains a six-surface pre-activation checkpoint with the same digest domain, shape and historical revision floor. V2 uses a distinct digest domain and exactly 13 ordered surfaces, the six existing projections plus:

| Surface | Metadata pinned |
|---|---|
| Candidate identity reservations | All scoped opaque reservations, current live/archive presence and exact live decision/source identity/status |
| Candidate decision archives | Exact archive origin, identity, source/target revision, decision and recorded time |
| Prepared Memory receipts | Prepared-target live/retired and any other retired receipt, typed historical result, fingerprint/key presence (not their values) |
| Prepared journal events | Exact prepared revision and withdrawn-input events plus any retired/cleared event; scoped stream/sequence/type/schema/trust, causal identity, replay/payload state, disposition references and presence booleans |
| Prepared event outbox | Existing exact event/outbox identity, dispatch and retirement timestamps/references |
| Prepared event deliveries | Exact event/delivery/consumer binding, status, previous state, generation, attempts, timing and disposition metadata; worker/error presence only |
| Retention schema | Named activation/shape constraints, selected safety triggers and functions, definitions hashed without OIDs, enabled/validated status; compare exact metadata against trusted baseline |

The checkpoint exports only per-surface row count and SHA-256, scope and historical revision, not rows. No payload, source text/labels, semantic slot, raw key, request fingerprint or error text is hashed. Registered consumer identifiers are included inside the bounded metadata digest to detect binding changes; such digests and opaque identifiers are private, not anonymous. Existing prepared manifest and approval digests are retained as metadata. V2 requires exact historical revision equality as well as exact surface equality; this intentionally rejects additional legitimate changes until a newly authorized baseline is captured. Each surface is capped at 256 rows with lookahead; overflow or five-second overall budget exhaustion fails closed. Large scopes require a future bounded multi-page manifest contract, not truncation. No automatic repair or reconstructed live replay.

V2 local consistency checks: prepared retracted parent and contiguous revision chain may be all PRESENT or all TOMBSTONE only for a reserved prepared identity. Unprepared tombstones, mismatched revision states, residual direct linked content or missing archive counts for tombstones are rejected; tombstoned targets must not retain executable direct receipts/events. Candidate live rows require the exact reservation; archived decisions require correct target/revision/withdrawn-source lineage and matching live metadata where a live row remains. Prepared receipt results use the existing typed historical reader. Event retirement and cleared payload shapes, exact event lineage, terminal outbox and delivery states and absence of outstanding claimed deliveries on retired events are checked. Known direct FK contract is rechecked. Named schema guard evidence is bounded, not an exhaustive catalog or tamper-proof database integrity proof. A missing activation CHECK is recordable in v2 (and blocks runtime startup); a modified or unvalidated existing activation CHECK, missing/unvalidated required shape constraint, disabled/missing selected trigger or missing helper function blocks capture/verification. Exact schema definitions are compared via external pin, not assumed approved merely from presence.

## Offline operational workflow

1. Stop all application and worker processes and prevent old binaries, direct SQL jobs, scripts and external schedulers from attaching. Preserve the latest independent checkpoint and its digest in trusted storage outside the database/backup being restored. Quarantine configuration must also be managed outside the restored database and passed to every supported executable. Set `PERSONA_RESTORE_QUARANTINE=1` before connecting a restored database to a runtime. Do not copy deployment configuration back from the backup.
2. Use existing trusted local admin scope and separately retained checkpoint JSON/digest. Capture on the source before restore, not on the restored database to certify itself.

```sh
persona-admin memory-post-restore-checkpoint
persona-admin memory-post-restore-verify --expected-sha256 TRUSTED_DIGEST < checkpoint-v2.json
```

The verify input is the inner checkpoint object, not the capture response wrapper. Mismatch exit 3 with structured differing surfaces/blockers; match exit 0 denotes scoped comparison only. All execution, startup, erasure, propagation and completion flags remain false. Offline historical identity/receipt/candidate/journal inspection remains available under existing trusted local authority. No command clears the quarantine or authorizes startup.

3. Reconcile independently verified latest checkpoint provenance, every applicable scope, deployment policy/holds, external/provider/backup copies and outstanding owner work. Post-activation runtime release remains deliberately unsupported in this increment even on a matching v2 comparison.

## Runtime interlock

The existing local supervisor dependency doctor now reports `restore_startup` and sanitized blocker codes, checks before provider probing, creating listeners/diagnostic maintenance or spawning workers. Authenticated application standalone main checks before gateway setup; request handling also checks external quarantine and database activation guards before authentication, owner action, replay or content access. Local worker process and standalone worker executable entrypoints (including one-shot ticks) check before registration/reaper/claim/provider work. The acceptance executable is also gated. Ordinary developer/model/admin CLIs are denied during quarantine; specifically allowlisted offline restoration/opaque historical metadata commands remain available.

Normal existing deployment compatibility: absence of the environment variable means ordinary pre-activation mode (equivalent to 0); 1 blocks and any other value fails closed. A startup check requires the two tombstone and six audit activation CHECKs unchanged and validated, candidate registry present and normal PostgreSQL replication role. Full service startup additionally checks named shape/trigger/function presence/validity. Any error blocks startup with sanitized reason. Neither an exact v2 digest nor an environment value of 0 can override missing activation CHECKs. Scope-specific restoration verification does not serve as global startup authority.

**Important boundary:** an old backup with all original guards and no later records is indistinguishable from an ordinary old database using only internal state. The independently maintained external quarantine is therefore mandatory for restore operations. Its absence is not evidence that no restore occurred. Current implementation assumes restore occurs offline; it is a startup/request gate, not a distributed hot-restore protocol, continuous worker revocation or database privilege boundary. Direct Python owner APIs, trusted database operators, historical binaries and out-of-band scripts can bypass host entrypoints; deployment must isolate them. Existing startup checks do not prove all schema definitions against a trusted expected digest; v2 offline comparison provides that bounded evidence. Additional request-time catalog reads and startup overhead require target latency measurement.

## Validation and residual work

Two isolated pure contract tests passed locally (copied v1/v2 contracts, startup module and tests verified against Git blob hashes; existing Contract base reproduced). Added real PostgreSQL regressions for exact v2 capture/verify and CLI, cross-scope/wrong digest, rollback-only archive/receipt/cleared event/terminal delivery/outbox drift and schema-trigger drift, unprepared tombstone rejection, normal startup and external quarantine before application/worker work. PostgreSQL/Psycopg unavailable locally; exact-head CI required. No test applies destructive activation in production. No F7c4 or Phase 3.5 closure.

Remaining: effective retention/holds and sensitive-key/source-label/error policy; exact owner/consumer disposition authorization and independently verified external checkpoint freshness; cross-owner/non-delivery and external copies; bounded authorized owner removal and post-activation startup release design. This is a safe offline restoration increment, not a complete restore orchestrator or physical-erasure assurance.
