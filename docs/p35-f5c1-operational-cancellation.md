# P3.5-F5c1 — Authenticated operational cancellation and scoped health

Base 6045c4b46c29f422123e4829bdd04527fac79ae5: PR #264 merged, Phase 0 (48621108654) and Phase 1 (48621109085) exact-head CI succeeded.

## Scope / authority

US-158/161 first operational slice. Existing confidential primary-user application session, selected Foreground instance and generation are required at preview, approval and readback. The server derives user/instance/principal; no inspection-bearer elevation, local platform-as-user substitution, presence update, generic command dispatcher or new execution grant. Existing primary-user local owner cancellation can still target inactive work; the application facade intentionally does not extend its selection scope. Task and Operation cancellation are separate exact approvals, not an implicit cascade.

Migration 0130 persists scoped pending request, action, target, expected version, session/generation, SHA-256, expiry and committed result/event. Preview is inert, 15-minute TTL; approval binds the exact digest and current owner version. No model/tool I/O or activation. Recheck session and live expiry after locks; owner mutation, owner event/outbox and receipt commit together. Replay returns historical outcome and current target state. Task administrative cancellation has its own authenticated event type; no fake conversation turn or legacy cancellation relabeling. Operation events use existing event types and explicitly authenticated source for this new path; old owner APIs retain historical event semantics. Denial audit is minimal scoped metadata after rollback, not raw request/token/error. Bounded explicit trusted cleanup of expired unapproved previews from irreversibly expired/revoked sessions; committed history is immutable.

## Owner semantics

- CANCEL_TASK: reuse Task graph lock, scope, version and terminal-state constraints; cancel task and clear exclusivity only. Linked operations are displayed separately. Not a claim that the running worker stopped, nor an automatic cancellation of external effects. Existing task/agent execution fences retain authority.
- CANCEL_OPERATION: existing P0 transition, scoped row lock and version CAS. QUEUED/etc. -> CANCELLED with resource release; RUNNING -> CANCEL_REQUESTED, worker acknowledgement or recovery is responsible for final stop; DISPATCHED -> OUTCOME_UNKNOWN, keep reservations until evidence-backed reconciliation through the existing trusted owner. Terminal work not resurrected. No new worker, claim, attempt or resource allocation. No forced READY.
- Existing direct cancel_operation API continues to reject application actors; the internal shared transition is callable only by the existing owner and explicit operational approval facade.

## Application actions

- operational_admin_preview: request_id, change {action: CANCEL_TASK|CANCEL_OPERATION, target_id, expected_version}.
- operational_admin_approve: same request_id and exact approval_sha256, only after explicit user confirmation.
- operational_admin_receipt: request_id, pending/expired or historical and current status/version.
- operational_admin_health: bounded recent operations (limit 1–100), status counts, scoped live/expired leases, scoped resource reservations, latest preparation/alignment metadata, registered conversation capabilities. These are stored metadata, not worker liveness probes, global pool usage or permission grants.
- operational_admin_read: TASK or OPERATION target and bounded linked operations/dependencies. No raw action text, result/checkpoint/error content, worker IDs or tokens. Existing F1 trace/background/doctor views remain authoritative for broader operator inspection.

Administration uses 2s lock and 5s per-statement bounds after authentication, not an end-to-end latency guarantee. Owner failures roll back; redacted conflict or authorization failure. Live worker stop and external provider reconciliation remain separately evidenced. Health and detail use one bounded REPEATABLE READ READ ONLY snapshot without selection/owner row locks during collection; a fresh short disclosure fence revalidates the live session/generation and discards results on switch or revocation. This is historical metadata, not a certificate of current claim eligibility. No global pool totals exposed to application user.

## F5c continuation and validation

F5c1 tests: cross-user/session/inspection denial, exact action, stale versions, queued/running cancellation, acknowledgement and resource preservation, external unknown quarantine/reconciliation, task-only state change, replay after state advancement, atomic receipt failure, concurrent confirmation, expiry/selection/revocation and inactive legacy cancellation, malformed authority fields. New CI required. Local GitHub DNS, Psycopg and PostgreSQL unavailable.

F5c2: safe re-admission/retry through actual owner-specific contracts (never reset attempts, retry unknown effects, bypass epoch or revive terminal work); capability enable/disable and explicit permission/revocation must distinguish existing registered tool inventory from owner-granted procedure/operation authority. Repository currently has registered conversation capabilities and scoped procedure/research grants, not a general mutable permission domain. Review exact dispatch and worker fences before introducing controls; do not pretend inventory is a permission registry. Add operator health/reconciliation readback and integrated acceptance where supported. F5d: private-state correction and closure. UI remains F6. Denial retention and unattended cleanup deployment policy remain open; existing F4/E5/E7/cloud-live residuals unchanged. No F5c/US-158/161 formal closure claimed.
