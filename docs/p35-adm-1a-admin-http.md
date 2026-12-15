# P3.5-ADM-1A — Authenticated typed administrative API

Scope: ADM-A1 and the HTTP portion of ADM-A3. Baseline:
`921aede91721f27366ce9b0813eeb6dac9a093ff`. No new domain behavior,
schema, worker, issuer, configuration authority, frontend or stream.

## Contract

`persona_agent.admin_http.create_admin_api(dsn=..., directory=...,
instance_id=..., port=8765)` is a trusted host-configured FastAPI factory.
The deployment must bind exclusively to numeric IPv4 loopback, the configured
port, one process, no proxy headers, no access logging of request targets or
bodies, no debug exception pages. There is deliberately no new launcher in
this slice (ADM-1C). Serve the future frontend from the same origin. A remote
listener, multiple server workers or reverse proxy requires separate review.

All paths are under `/api/v1/admin`. JSON only, POST requires the exact configured
Origin and Host. GET also checks Host and rejects a conflicting Origin.
No CORS, URL query arguments, raw command dispatch, SQL, issuer routes,
configuration authority or private projections.

| HTTP | Input / result |
|---|---|
| POST /session | Existing inspection or application bearer, selected by kind; returns fixed scope and opaque HttpOnly SameSite=Strict session cookie |
| POST /logout | Empty JSON object; drops browser handle, does not revoke owner credential |
| GET /instances/{target_id} | Existing guarded instance metadata, inspection session only |
| POST /rename/preview | Exact typed RENAME_PERSONA change and request UUID; existing preview or replayed receipt |
| POST /rename/approve | Request UUID, owner digest, preview binding, explicit boolean confirmation; existing owner receipt |
| POST /rename/receipt | Request UUID, owner digest, preview binding; pending/expired or committed receipt |

The browser handle is nonpersistent (no Expires/Max-Age), expires server-side
after 900 seconds, and is not the owner bearer. At most 32 live handles per
process, in RAM only; no new DB session authority. One browser handle represents
one authority at a time; logging in again replaces it. Login accepts only
already-issued credentials; no credential can manufacture a trusted actor,
operator authority or new grants. The inspection owner validates scope and
audits each read; the application owner reauthenticates and fences each
command after the adapter's configured-scope check. Credentials, preview
bindings and inputs must not be logged or persisted in browser storage.
A Secure cookie is not used on this strictly HTTP loopback origin; any later
HTTPS deployment must revisit that boundary. The local OS/operator remains
trusted; this is not a multi-user network login service.

The first workflow is persona label renaming, using existing
`RenamePersonaChange`, `operational_admin` and application socket contracts.
No new execution grant or lifecycle transition results. The short-lived
preview binding only prevents the narrow HTTP route from approving or reading
unrelated application actions; it is bound to the browser session, exact
request UUID and owner digest. It does not replace the owner's approval,
version fence, idempotency or durable receipt. A stale preview reports
`expected_version_matches=false`; stale approval fails with 409. If browser
state is lost, reauthenticate with the same still-valid application credential
and re-preview the same request ID and exact change; an already committed
request returns its receipt. No automatic retry of an ambiguous write.

Errors are bounded and sanitized. HTTP 401: missing/expired browser session;
403: wrong authority, wrong scope, invalid owner credential or origin/confirmation
denial; 409: owner conflict; 422: invalid typed request; 503: unavailable or
invalid owner response. All successful responses and application errors use
no-store; no raw owner errors or bearer material are returned.

## Acceptance evidence

Run `pytest -q tests/test_admin_http.py tests/test_admin_http_integration.py`
with dependencies installed via `pip install -e '.[test]'`. Set
`TEST_DATABASE_URL` to a disposable PostgreSQL test DB for the second file;
the existing test fixture applies migrations. The integration test exercises
real inspection and application owner transactions through the application
host transport seam; it does not launch a supervisor or real Unix socket.

- ADM-A1: typed scoped metadata, fixed typed preview/approval/receipt, replay,
  stale versions, and no generic command endpoints.
- ADM-A3 HTTP: anonymous, wrong credential type, foreign scope, owner revocation,
  browser expiry, explicit confirmation, invalid Host/Origin, malformed or
  oversized request, tampered binding and sanitized errors. Stream security
  is acceptance work for ADM-1B, not claimed here.
- Existing CLI/Tkinter, application auth, database migrations, runtime ownership
  and model gateway are unchanged.

Status: implementation proposed in an isolated PR; test execution and CI
review required before acceptance. No runtime was started by this change.
