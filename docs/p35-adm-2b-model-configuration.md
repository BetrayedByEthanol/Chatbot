# ADM-2B — Provider, model profile and routing configuration

Baseline: `4044d7250e2e4ec8a1ae268243f18b5297d3839b` (merged ADM-2A).
Scope: ADM-C3–C7 from P35_ADM_Development_Plan_v1. No migration, new owner,
provider adapter, credential backend, model optimizer or new execution authority.

## Requirement mapping

| ID | Implementation | Evidence added |
|---|---|---|
| ADM-C3 | Supported Ollama/OpenAI provider creation, edits, disabling and dependency-safe removal; exact owner preview/revision/receipt; allowlisted endpoints | Pure edit and HTTP owner tests; protected credential provisioning then enable |
| ADM-C4 | Profile creation, editing and removal from active registry; configured capabilities, data classes, workloads and limits | Pure graph tests, actual owner receipts and dependency rejection; unchanged immutable revision/dispatch history |
| ADM-C5 | Existing workload enum and persona narrowing; route eligibility viewer | Existing owner plan tests; distinct local workload selections and synthetic dispatch observations; private cloud denial |
| ADM-C6 | Fixed, fallback, adaptive declared order, disabled; no new optimizer | Ordered profile editor, pure eligibility tests, actual workload probe selection and no-candidate denial |
| ADM-C7 | Explicit revision-pinned profile or workload synthetic text/structured probe | One-use session approval, capacity/budget checks, capability denial, timeout, stale and replay tests |

## Dashboard

Use the existing ADM-2A trusted configuration authority:

```sh
persona-admin-web --enable-credentials
```

Select Local configuration / models and credentials and use the separately
issued terminal credential. The configuration navigation includes Model
registry and Model credentials. Runtime operator, inspection and application
credentials do not acquire this authority. The model editor is available only
when the existing protected credential configuration facade is explicitly
enabled. No new launcher flags or environment settings.

The model registry displays the user-wide scope, audit instance and exact
decimal-string registry revision. One entity is edited at a time; refresh or
changing editor tabs discards unsaved draft fields. Provider/profile editors
offer add, edit, enabled flags and removal; policies use explicit ordered
profile selection; persona restrictions use same-user instances and the
existing policy subset. The scope list is bounded to 128 and retains the
configured audit instance even if the list is truncated. Existing trusted
CLI configuration remains available for administrative recovery. No database
changes occur from viewing, drafting, route planning or probe preview.

### Providers and credentials

Only the existing numeric Ollama loopback endpoints and official OpenAI
endpoint are supported. No arbitrary URL, authentication header, plaintext
key or credential-reference selection is accepted by the registry editor.
An existing provider's kind and credential reference are immutable through
this editor; credential rotation belongs to ADM-2A. A new OpenAI provider is
disabled and receives a fresh opaque credential reference during preview,
without storing a secret. Commit creation, add/rotate its key on Model
credentials, then enable it using a fresh registry preview. Enabling a
previously disabled cloud provider checks its current protected item outside
the owner transaction; this does not authenticate with the provider. A key
that disappears afterward fails closed at actual resolution. No private
cloud permission is introduced.

Removing the last provider using a nonretired credential is rejected; revoke
through Model credentials first. Removing one of several sharing providers
does not silently revoke the others. Profile/policy/restriction dependency
conflicts are rejected by the existing complete registry graph validation.
No implicit cascades or physical deletion of historical registry revisions.

### Profiles and routing

All existing ModelProfile limits are editable. Embedding capability/workload
can be represented by the existing contract but execution remains unsupported.
Structured output requires text capability. OpenAI profiles remain
SYNTHETIC-only. Profile limits are configured bounds, not measured throughput,
budgets or reservations. ADM-2C covers the latter.

Fixed requires one profile; fallback/adaptive use declared order; disabled
requires no candidates. Persona restrictions can only narrow an existing
policy and cannot change its order. Empty restriction disables the workload
for that persona; removal inherits the user-wide policy. Update dependent
restrictions explicitly before changing a policy that would invalidate them.
The route viewer calls the existing pure planner for exact scope, workload,
capability, data class and context/output bounds. It shows candidate reasons
and order, not actual inference, resource admission or execution permission.

## Owner and HTTP boundaries

All routes use the existing configuration session, fixed host scope and
sanitized HTTP failure handling.

- GET /api/v1/admin/models and /models/scopes: scoped inventory and instances.
- POST /models/preview: bounded discriminated entity edit + decimal-string
  expected revision. Server creates the request ID and any new credential ID,
  constructs the complete candidate spec, validates the graph and calls
  existing preview_configuration.
- POST /models/apply: exact plan, existing owner digest, session HMAC and
  strict confirmation. Reconstruct the same change from the pinned revision;
  apply_configuration commits owner revision, audit event/outbox and durable
  configuration receipt. Existing receipt replay performs no new write.
- POST /models/receipt: read the exact receipt using its original bound plan.
  After session expiry, existing trusted configuration receipt recovery is
  available with request ID and the same configured authority.
- POST /models/route: exact revision, same-user scope, pure plan only.
- POST /models/probes/preview and /models/probes/run: exact synthetic target
  and revision, reviewed candidate IDs, possible cloud invocation, separate
  confirmation and one-use session permit. No arbitrary prompt, credentials,
  URL, model identifier, transport override or automatic retry.

The compact single-entity command fits the existing bounded HTTP request
body. Server HMAC binds every nonsecret plan field. The existing owner
validates cross-scope restrictions and revision at commit; no new storage
owner or duplicate configuration schema. Credential rotation and registry
edits contend through the existing owner revision checks. No external I/O
inside DB transactions. On stale revision or an uncertain result, inspect
the receipt or refresh rather than silently updating the preview.

## Synthetic probes

Use the existing model_probe owner and its constant synthetic messages,
configured profile eligibility, current registry fence, capacity/budget
admission, fixed supported gateway and normalized usage records. The
additional expected_revision is checked before constructing a gateway and
again under the existing admission lock. A direct profile test is separate
from workload authorization. Workload probes use the existing eligible
candidate order. Fallback only before any provider invocation; at most one
provider attempt per confirmation. The existing probe transport limits
provider timeout to 15 seconds and output to at most 128 tokens. Keyring
resolution and DB operations have their own bounds; 15 seconds is not a
guaranteed total wall time. No provider discovery or actual throughput
measurement is claimed.

The browser receives an explicit probe preview identifying the reviewed
targets, scope and revision, with a warning if an OpenAI candidate is
possible. Confirmation consumes its session-bound request ID once (maximum
32 consumed IDs per browser session, no eviction/replay). The facade permits
one concurrent probe per launcher; owner resource and budget limits remain
authoritative across processes. Session loss/relogin invalidates the old
preview. A consumed permit is not reusable even if admission is denied.
An unexpected transport or HTTP result may be uncertain; retain probe ID
and inspect dispatch/owner diagnostics before another explicit probe.
No automatic provider call on navigation or page load.

ProbeResult retains SUCCESS/FAILED/UNAVAILABLE/STALE and now supplies an
allowlisted diagnostic reason: eligibility denial, capability missing,
capacity/budget denial, stale registry, timeout, invalid structured response,
generation limit or unknown invocation failure as supported by observed
evidence. No provider reply/body or raw exception returned. Timeout does
not prove remote execution stopped or billing did not occur. Existing
dispatch history and owner accounting semantics remain controlling.

## Verification

New automated tests:

```sh
pytest -q tests/test_admin_model_contracts.py tests/test_admin_models.py \
  tests/test_admin_credentials.py tests/test_p35_f3a_model_contracts.py \
  tests/test_p35_f3a_model_registry.py tests/test_p35_f3c_integration.py
cd dashboard
npm test
npm run build
```

The Python integration tests use a disposable PostgreSQL database and fake
provider transport; they require no actual API key. The frontend test
covers order/cardinality and cloud profile constraints. Existing Phase 0
and Phase 1 workflows and safety tests remain enabled. The actual desktop
keyring acceptance from ADM-2A and browser/target-host acceptance remain
separate. No actual provider call was made for development. Exact-head
CI is required before merge. Local repository checkout was blocked by DNS,
and the container lacks Psycopg and frontend packages; no full local
integration or production dashboard build is claimed.

Rollback: no migration. Revert the additive adapter and UI changes and
restart the launcher. Already committed owner revisions are historical;
restore configuration only through a new reviewed owner change, never
delete history or un-revoke credentials. Existing CLI and Tkinter remain.

Disposition: ADM-C3–C7 implementation candidate, pending exact-head CI and
manual browser/host acceptance. ADM-2C remains next; no independent gates
are closed by this change.


## Development model administration refinement

The same configuration authority now exposes the overview and installed
model selection without adding an owner. Two read-only configuration
routes are available:

- POST /api/v1/admin/models/installed: validated JSON body with one
  fixed numeric loopback Ollama endpoint, read-only GET /api/tags
  upstream, no proxies/redirects, bounded response (512 KiB),
  timeout (3 seconds), validated tag list (128) and optional file sizes.
  No credential, inference, pull or arbitrary provider URL.
- GET /api/v1/admin/models/runtime: reads a bounded report over the owning
  supervisor's same-UID model-settings control action. This describes
  actual supervisor startup bindings and process liveness, not live model
  health or dispatch selection. Unavailable/older supervisors are reported
  without substituting the dashboard's environment.

Both require the separate configuration session and configured registry
scope. Overview shows configured workload candidates and supports
previewing fixed local assignments through the existing UPSERT_POLICY
edit. Profile edits can set optional timeout_seconds (1–300, overriding
the provider timeout) and thinking (on/off; Ollama only). Missing/null
overrides retain previous behavior and are omitted from serialization to
preserve existing immutable revision fingerprints and approval receipts.
No SQL migration, new registry owner, automatic activation, cloud
permission or fallback is introduced. Model support is operator-reviewed;
the catalog does not certify capabilities. Probe timeout remains capped
at 15 seconds. The application preserves MODEL_UNAVAILABLE while adding
a finite source-free detail for recognized failures; raw provider errors
and stored diagnostic reason schema are unchanged. See
[development quickstart](development-quickstart.md) for the workflow.
