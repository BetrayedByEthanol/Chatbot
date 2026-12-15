# P3.5-ADM-1B — React foundation and authenticated live diagnostics

Baseline: `f73d3d6eb464d73e42691dc080f4be4d3af8fec3` (merged ADM-1A).
Scope: ADM-A2 and ADM-A4, plus the outstanding WebSocket portion of ADM-A3.
No new scheduler, domain owner, runtime launcher, credential issuer, collection
process, private projection or model behavior.

## Dashboard

`dashboard/` is a React/TypeScript source project. It exposes two actual pages:
Instance overview (the existing guarded metadata projection) and Live diagnostics.
The shell includes explicit loading, empty, unavailable, reconnect and authorization
ended states. There are no simulated live values or links to unimplemented pages.
Inspection credentials are submitted to the existing session endpoint, not stored
in local/session storage or URLs. A reload requires reauthentication; the visible
feed and its cursor exist only in the current dashboard session.

Build using Node 22.16+:

```sh
cd dashboard
npm install --no-audit --no-fund
npm test
npm run build
cd ..
```

The Python app factory accepts a trusted `dashboard_dir` pointing to the built
`dashboard/dist`. Without it, the root returns DASHBOARD_NOT_BUILT, while ADM-1A
API routes remain available. No development-server proxy or external CDN is
required. Assets are served from /assets; the root and assets share the existing
Host/Origin checks and no-store policy. CSP restricts scripts, styles, connections
and framing. No catch-all filesystem path or remote deployment is supported.

For a controlled local smoke test only (not the ADM-1C launcher), install
`pip install -e '.[test,admin-web]'` and instantiate the factory in trusted host
code, using the existing DSN, runtime directory and configured instance UUID.
Use a single Uvicorn process bound exclusively to `127.0.0.1`, the same configured
port, no proxy headers or access logging, and bounded WebSocket transport:

```python
import uvicorn
from pathlib import Path
from persona_agent.admin_http import create_admin_api

app = create_admin_api(dsn=dsn, directory=runtime_directory,
                       instance_id=instance_id, port=8765,
                       dashboard_dir=Path("dashboard/dist"))
uvicorn.run(app, host="127.0.0.1", port=8765, workers=1,
            proxy_headers=False, access_log=False,
            ws="websockets", ws_max_size=1024, ws_max_queue=1)
```

The variables in this example are trusted host inputs; do not put credentials in
source, shell arguments or logs. Navigate to http://127.0.0.1:8765 and enter a
previously issued inspection bearer. Runtime collection remains explicitly
opt-in using the existing PERSONA_DIAGNOSTIC_COLLECTION_USER_ID and
PERSONA_DIAGNOSTIC_COLLECTION_INSTANCE_ID settings. A quiet/empty stream does
not prove collection is enabled or no processing occurred. ADM-1C owns the
actual launcher and runtime controls.

## Read-only protocol

Path: `/api/v1/admin/diagnostics/live` (same origin, cookie only).
Exact Host and Origin are required; query strings, subprotocols, application
authority and anonymous access are rejected. No client-supplied scope or
credentials in frames. The scope is the server-configured instance and the
existing inspection owner rechecks its bearer. Ordinary inspection metadata
rights are unchanged. If a bearer is consent-bound, every stream page also
revalidates the original consent and issuing application session within the
existing owner transaction; expiry/withdrawal denies further delivery. This is
metadata-only, never private content access.

Client sends a bounded subscribe frame, e.g.
`{"type":"subscribe","after":"0"}`, then acknowledges each received page with
`{"type":"ack","after":"<next_after>"}`. The server sends a typed diagnostics
frame containing its instance, selected safe metadata fields, next cursor,
high watermark, backlog indicator and unavailable-collected count. Cursors
and gap counts are decimal strings, including values above JavaScript's safe
integer limit. Acknowledgment means the page was accepted into the browser's
bounded display state, not durable delivery or user perception. No command
messages are allowed.

One page of at most 64 rows outstanding per connection; at most eight streams
and one stream per browser handle. Polls are paced at two seconds, even during
backlog. Owner queries use independent short-lived connections with existing
timeouts and audited reads; no database lock or runtime buffer remains held
during network sends or acknowledgment waits. Send timeout is three seconds;
acknowledgment/subscribe timeout is ten seconds. Browser handles are checked
before and after each owner query. Logout, expiration or owner revocation
closes the stream before another page. An already authorized in-flight
metadata page cannot be recalled; a nonresponsive client closes on timeout.

Close behavior: 4400 protocol invalid; 4403 authorization ended; 4408 timeout;
4409 cursor beyond owner watermark (explicit reset required); 4429 capacity;
1013 unavailable. Before accepting a reconnect, the browser checks current
instance metadata; authorization denial clears the dashboard. Five bounded
reconnect attempts use 1/2/4/8/16-second backoff, then manual reconnect.
At most 256 records are displayed; UI eviction is counted separately from
owner collection gaps. Retention gaps do not imply producer-side loss counts.
There is no private content or private display cache to invalidate in ADM-1B.

## Acceptance

- ADM-A2: React shell, two navigable real pages, credential exchange, authorized
  owner view, explicit empty/loading/error states, same-origin production build.
- ADM-A4: scoped tail, resume, known retention gaps, bounded backlog, slow-client
  timeout, duplicate connection rejection, explicit cursor reset.
- ADM-A3 stream: anonymous/foreign/application authority denied; origin and
  host enforced; existing inspection bearer, browser session and consent
  revocation checked; metadata-only allowlist and no command channel.

Python tests: `pytest -q tests/test_admin_http.py tests/test_admin_http_integration.py tests/test_admin_stream.py`.
Set TEST_DATABASE_URL to a disposable migrated PostgreSQL instance; the test
fixture applies migrations. The stream tests include actual collector/owner
transactions, gap and reconnect, and consent/session withdrawal. Psycopg-free
collection retains the repository's existing dependency-skip convention.

Frontend CI runs Node cursor/display tests and the production TypeScript/Vite
build. Direct dependency versions are fixed; an npm lockfile is not yet
available from this offline editing environment, so transitive reproducibility
remains outstanding. Browser interaction and real TCP/Uvicorn smoke remain
manual acceptance observations, not claimed executed here.

Implementation status: proposed on isolated PR. Run CI and perform the local
browser smoke before declaring ADM-1B accepted. No runtime or database was
started by this change.
