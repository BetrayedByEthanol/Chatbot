# P3.5-ADM-2A — Protected model credentials and hot rotation

Baseline: `09e10833ce2c4f155ab162e365b5778ebfb69a55` (merged ADM-1D).
Scope: ADM-C1 and ADM-C2. ADM-DEC-05 approved: Secret Service for development
on KDE/X11 and COSMIC/Wayland, backend-independent interface for future
headless deployment. Production server backend selection/implementation is
deferred. No new cryptography, plaintext storage, remote hosting or provider
key-management API.

## Deployment

Install the optional desktop backend in the runtime and dashboard's shared
Python environment:

```sh
python -m pip install -e '.[test,admin-web,credentials]'
cd dashboard
npm install --no-audit --no-fund
npm run build
cd ..
```

The desktop must provide a working Secret Service implementation, an existing
unlocked default collection, and the same user-session D-Bus address for the
dashboard, supervisor, and workers. A KDE wallet exposing Secret Service or
an installed compatible keyring on COSMIC can meet this contract; actual
availability depends on the installed host/session. No assumption that
the desktop environment provides it by default. Unlock/configure using
the trusted OS facilities, not this application. The implementation uses
SecretStorage's existing D-Bus API and does not create collections or invoke
unlock. See https://secretstorage.readthedocs.io/en/latest/.

Set `PERSONA_CREDENTIAL_BACKEND=secret-service` in the trusted service and
launcher environments, including `DBUS_SESSION_BUS_ADDRESS`. For an already
running pre-ADM-2A supervisor, upgrading the code/configuration requires one
planned restart. Subsequent credential additions/rotations/revocations
do not require a supervisor restart. Do not retain legacy
`PERSONA_MODEL_KEY_*` environment secrets: ambient resolution is removed,
and the existing service environment excludes them from newly launched
supervisor/worker processes. Do not place credentials in shell arguments,
configuration JSON, environment files, repository, chat or logs.

For the dashboard explicitly configure the existing trusted
`PERSONA_ADMIN_DSN`, `PERSONA_ADMIN_USER_ID`,
`PERSONA_ADMIN_INSTANCE_ID`, and `PERSONA_ADMIN_PRINCIPAL_ID` for the
intended deployment database/user and audit instance. These are separate
from application/inspection credentials. Ensure this is the same intended
database and OS login session as the runtime.

```sh
persona-admin-web --enable-credentials --start-runtime
```

Omit --start-runtime to attach/manage without starting the supervisor.
The launcher prints a separate random configuration bootstrap credential
to the trusted interactive terminal only. Select Local configuration /
model credentials in the dashboard. Runtime operator, inspection and
application/lifecycle credentials cannot use the configuration endpoints.
Without explicit --enable-credentials, this authority is not exposed.
The bootstrap/session lifetime uses existing process-local opaque browser
handles; restarting the launcher invalidates them. No raw bearer or model
key is stored in browser persistence.

## Contracts and ownership

- `credential_backend.CredentialBackend` is the fixed protected secret
  interface (resolve/check/store/delete). SecretServiceBackend is the only
  selectable runtime implementation. It uses five-second bounded subprocess
  calls, anonymous stdin/stdout pipes, fixed helper module, no shell,
  restricted helper environment, and no secret-bearing arguments or logs.
  Each resolution opens a fresh OS connection; no process cache.
- Keyring item attributes contain only application namespace, user UUID and
  credential UUID. Global exact search detects duplicate references instead
  of selecting one; locked/missing/unavailable or malformed values fail
  closed. A new item uses an existing default collection and replace=false.
  No automatic unlock, fallback, overwrite, password file or key export.
- `registered_model_gateway.resolve_credential` selects the backend
  explicitly, validates the value and raises a sanitized ModelUnavailable.
  The registered gateway retains its exact origin, private-data restrictions,
  usage and budget checks. No change to cloud permissions. The existing
  separately authorized F7b synthetic verification explicitly injects a
  one-use scoped in-process resolver; it is not a selectable backend and
  no ambient credential is consulted. Existing tests use explicit synthetic
  fixtures, not a new production plaintext fallback.
- `CredentialAdmin` uses LocalConfigurationAuthority and the existing
  read_registry / preview_configuration / apply_configuration /
  configuration_receipt contracts. Registry owner revision, audit event,
  transactional outbox and durable receipt are authoritative. No DB secret
  column or migration. No keyring or network I/O inside a DB transaction.

## Workflow

Inventory displays current cloud credential references, all sharing providers,
enabled providers, retired IDs, user/audit scope and revision. Availability is
an explicit local check only, not a provider authentication/connection probe.
To add a key, first configure a provider with an opaque reference using the
existing trusted registry configuration path (the provider editor is ADM-2B).
Select Add / rotate for that reference. Even initial provisioning creates a
fresh UUID and retires the previous reference; no overwrite of a possibly
existing key. No unreferenced generic key manager is introduced.

Preview prepares a new request ID, replacement UUID (rotation only), exact
expected revision, all affected providers and existing owner approval digest.
The HTTP adapter signs the complete nonsecret plan with the existing
session-bound preview HMAC. Apply requires the exact preview and explicit
strict confirmation. Only rotation accepts a replacement SecretStr. The UI
uses an uncontrolled password input cleared on submission/discard/unmount,
no storage or echo; the raw key exists only transiently in browser/request,
helper and transport memory, not guaranteed erased from memory by clearing
references. Do not use a shared/untrusted browser or OS account.

Rotation stages and verifies the new protected value before owner apply.
A single existing configuration transaction switches all providers sharing
the old UUID, preserving their enabled flags, profiles, policies, restrictions
and budgets, and irreversibly retires the old UUID. Revocation instead
disables all sharing providers and retires the reference, without requiring
a working keyring. After confirmed commit, try deleting the old item. Only
irrevocably retired IDs can be removed by the cleanup action.

Existing model-probe admission rechecks the registry revision under its
owner lock. An old prebuilt gateway cannot obtain a new admission after
rotation. Subsequent admissions see the new reference; already admitted
dispatches retain their original revision and actual outcome, and are not
retroactively canceled or reported as revoked. Local retirement does not
revoke a provider-side API key, guarantee cessation of in-flight effects,
or prove provider authentication. Revoke a compromised key separately
through the provider.

## Failure/recovery

| Failure | Result |
|---|---|
| Stale preview before store | STALE; no secret written |
| Locked/unavailable store | Fail closed; current registry unchanged |
| Store response lost | UNKNOWN; staged item may remain, no automatic retry |
| Explicit repeat of same staging ID | Existing item may be reused only after constant-time comparison with re-entered exact value; never overwrite |
| Registry changed after staging | STALE; keep staged reference evidence, never delete a possibly activated item |
| Commit response lost | UNKNOWN; inspect exact configuration receipt before new action |
| Committed exact repeat | Historical receipt replay only; no new storage/commit/cleanup |
| Old item deletion fails | COMMITTED + PENDING cleanup; registry revocation remains irreversible |

Retired-item cleanup can be explicitly repeated. An abandoned staged UUID
that never became a registry reference is deliberately not automatically
deleted or accepted by retired-item cleanup: use the trusted OS keyring
and existing registry/receipt inspection to establish that it was not
activated before manually removing it. Keep the opaque staging/request IDs
for recovery. Receipt inspection after browser handle expiry/relogin uses
the existing trusted configuration receipt interface with the same authority.
This is not a distributed transaction with Secret Service. No broadening
to a generic credential lifecycle service, persistent pending-secret store
or automatic orphan sweeper.

## Validation

| Requirement | Evidence added |
|---|---|
| ADM-C1 | Backend contract, no ambient fallback, scope/locked/duplicate/timeout tests, sanitized HTTP inventory/check/validation and no secret response |
| ADM-C2 | Real PostgreSQL registry/receipt tests for add/rotate/shared reference/revoke/cleanup, stale before/after staging, lost store response and exact replay; synthetic probes verify new auth header and truthful prior dispatch outcomes |
| Cross-process | Opt-in actual Secret Service smoke with two persistent independent runtime-environment resolver processes (no DB/provider traffic); service environment contract |
| Authority | Separate explicitly enabled launcher configuration login; real HTTP tests for wrong authority, wrong origin, strict confirmation, modified preview and stale session binding |
| Existing safety | Updated explicit F7b injection and previous scoped synthetic tests; private cloud denial, budget and admission checks unchanged |

Run the deterministic tests and existing regressions:

```sh
pytest -q tests/test_credential_backend.py tests/test_admin_credentials.py \
  tests/test_p35_f3a_registered_gateway.py tests/test_p35_f3a_model_registry.py \
  tests/test_p35_f3c_integration.py tests/test_p35_f4a_usage_accounting.py \
  tests/test_p35_f7b_provider_integration.py
cd dashboard
npm test
npm run build
```

Use the existing disposable test database configuration for the integration
tests. No real provider requests or ambient credentials are used by CI.
On **each** development desktop, after explicit backend selection and
keyring setup, run the opt-in actual keyring smoke with generated synthetic
values:

```sh
PERSONA_CREDENTIAL_BACKEND=secret-service P35_ADM2A_KEYRING_TEST=1 \
  pytest -q tests/test_adm2a_desktop_keyring.py
```

The smoke creates fresh unique synthetic entries, resolves from two persistent
processes using the same environment filtering as real app/worker launch,
then deletes the test entries. It does not claim that actual deployed
app/worker processes or a real cloud call have been tested. Verify the
actual deployment's app/worker inherited session configuration and manual
dashboard workflow before ADM acceptance. Locked keyring and missing bus
must fail closed; do not unlock automatically. The headless production
backend remains unimplemented; no production credential acceptance implied.

Local checkout DNS, Psycopg and SecretStorage availability blocked exact-head
Python execution; frontend dependency installation/build also unverified
locally. Candidate CI, actual KDE and COSMIC host checks and manual browser
acceptance remain required. No migration. Rollback by reverting code and
deliberate supervisor/launcher restart; do not re-enable retired references
or reintroduce plaintext fallback. Existing irreversible registry revisions
and protected items remain; a rollback needs a reviewed credential deployment
plan, not automatic old-key reactivation.

Disposition: ADM-C1/C2 implemented, BLOCKED on exact-head CI and actual
development host acceptance. No independent gate closure.
