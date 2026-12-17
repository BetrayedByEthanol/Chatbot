# Persistent Persona Agent (Chatbot)

A persistent, adaptive AI persona system built on the v2.5.1 architecture.
The goal is a responsive conversational partner with durable memory,
emotional and relationship state, cognitive reflection, goal tracking,
and learned procedures — not a generic autonomous task runner.

**Start here: [Development quickstart](docs/development-quickstart.md).**
It covers first-time setup, local database provisioning, runtime and dashboard
startup, credentials, debugging, monitoring, model comparisons and troubleshooting.

## Current development status

The Python/PostgreSQL runtime and the local React administration dashboard
are implemented incrementally. Phase 3.5 F7 and ADM-7 have merged, with
automated integrated acceptance covering real local inference, persistence,
runtime restart/recovery, browser administration, model comparison and
cooperative cancellation. See the [F7 evidence](docs/p35-f7-consolidated-acceptance.md)
and [ADM-7 ledger](docs/p35-adm-7-integrated-acceptance.md).

**Development software, not production-ready.** Formal Phase 3.5 and
independent earlier-phase exit gates remain open. Final deployment
hardware, performance targets and workload-model selection are deferred.
Development uses local Ollama; cloud providers remain optional future
configuration/verification, not an enabled fallback. Automated behavioral
checks are not independent human quality acceptance.

## What is implemented

- Authenticated text conversation, context assembly, response delivery,
  adaptive processing and durable state scoped to user and persona.
- Memory, summaries, source-linked cognitive reflection, affect and relationship
  state, goals, strategies, tasks and procedures.
- Foreground/Background/Inactive lifecycle, durable operations, worker
  supervision, cancellation, recovery and resource admission.
- Versioned model registry, workload routing, usage accounting and budgets.
- Local web administration, terminal conversation, scoped diagnostic CLI,
  protected optional credential configuration and a separate native admin client.
- Isolated behavioral review, model comparisons and automated regression tests.

These are implemented areas, not a claim that every architecture requirement
or modality is complete. Refer to the implementation matrix and evidence
ledgers for exact coverage and remaining limitations.

## Quick launch

With [just](https://just.systems/) installed, Python 3.11+, Node.js 22.16+
and a local PostgreSQL/Ollama setup, use the development shortcuts:

~~~sh
just install
just setup-db
just migrate-db
just create-persona
just doctor
just run-all
~~~

The database commands are for a **new dedicated synthetic development
deployment**, using local Docker Compose v2 and PostgreSQL 16 on port
55432. They do not adopt an existing database or issue application
credentials. The first persona command creates the local profile.
`just chat` and `just logs` automatically obtain their own scoped
credentials for that managed synthetic persona; no manual token entry
is required. For an existing externally managed database, skip the
three database commands and use
`just guided-env-file-configure` instead.

Use `just chat` and `just logs` in separate terminals, `just status` for
runtime status and `just stop-app` for graceful shutdown. Text chat automatically
acknowledges displayed replies. For managed development, `just run-all`
opens a unified dashboard with one local administrator credential for
runtime, model settings, metadata inspection, scoped persona controls
and evaluation. Model registry Overview supports direct workload assignments,
saved routing mode and deliberate runtime restart. No separate provider
or profile setup is required for a new local assignment. Protected API
credential changes still require `just start-admin-ui-config` and an
unlocked Secret Service backend. Development legacy chat uses
a 90-second timeout and disables thinking by default for qwen3.5 tags; see
the quickstart for overrides and restart requirements. `just run-app`
starts the detached runtime only; `just start-admin-ui` opens the dashboard
without starting it. `just start-native-admin` opens trusted credential
issuance for manual clients and browser inspection. Managed client
sessions renew at launch after expiry; revoked or lost sessions require
explicit `just recover-local-session`. `just db-status` reports managed
database/migration state; `just stop-db`
stops the database only after the runtime and DB clients are stopped.
The persistent volume is retained. To permanently reset only the managed
synthetic database, close its dashboard and clients, run `just stop-app`,
then `just reset-db` and type the requested confirmation. This recreates
the schema and initial persona with fresh IDs, preserving the database
password, volume, persona label and selected legacy model tag. All
database state is lost; external credentials and backups are not erased.
`just --list` lists all shortcuts.
The wizard stores only local
non-secret configuration in a private ignored file; database and client
credentials use existing confidential mechanisms. See the
[quickstart command guide](docs/development-quickstart.md#everyday-commands-with-just)
for prerequisites and optional protected model configuration.

### Manual launch (without just)

For an **already provisioned, migrated development database** and a running
local Ollama server, use Python 3.11+ and Node.js 22.16+ on Linux:

~~~sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[test,admin-web]'
(cd dashboard && npm install --no-audit --no-fund && npm run build)
~~~

Set the application, model, inspection and diagnostic-scope environment
described in the [quickstart](docs/development-quickstart.md).
Then start the browser dashboard and persistent runtime:

~~~sh
persona-local doctor
persona-admin-web --start-runtime --enable-evaluation
~~~

Open [http://127.0.0.1:8765/](http://127.0.0.1:8765/).
Choose **Local operator · runtime controls** and enter the credential printed
in the trusted launcher terminal. Inspection and configuration require
separate authorities. Closing the browser or dashboard process does not stop
the detached runtime.

In a separate terminal with the same virtual environment and appropriate
scoped settings:

~~~sh
persona-local open chat
persona debug --follow --level debug
~~~

Run these as separate commands/terminals as each is interactive. For
diagnostics, enable collection before starting the runtime and provision an
inspection credential. Stop the runtime explicitly with `persona-local stop`.

### Command reference

| Command | Purpose |
|---|---|
| `persona-admin-web` | Browser administration; add `--start-runtime` to start/attach |
| `persona-local doctor/status/start/stop/restart` | Runtime and dependency management (one subcommand per invocation) |
| `persona-local open chat` | Authenticated terminal conversation |
| `persona debug --follow` | Scoped live diagnostics |
| `persona trace --turn TURN_UUID` | Persisted turn trace |
| `persona inspect memory` | Scoped state inspection |
| `persona-local open admin` / `persona-admin-ui` | Native administration and trusted credential issuance |
| `persona-admin` / `persona-model-admin` | Trusted owner-specific configuration commands; see `--help` |
| `persona-global-health` | Separately authorized aggregate operational health |

### Try an isolated conversation without provisioning a persistent deployment

With Docker Compose v2, the installed Python package and Ollama running
locally, use an installed model tag (example only):

~~~sh
scripts/start-terminal-review-human --model qwen2.5:0.5b
~~~

The terminal review wrapper provisions its own disposable PostgreSQL
container and publishes private evidence. It does not start the persistent
dashboard deployment. See [terminal review](docs/terminal-review-harnesses.md)
and [model comparison](docs/model-comparison.md).

## Documentation

| Guide | Purpose |
|---|---|
| [Development quickstart](docs/development-quickstart.md) | Everyday setup and usage |
| [Development roadmap](docs/development-roadmap.md) | Architecture phases and implementation sequence |
| [User-story implementation matrix](docs/user-story-implementation-matrix.md) | Requirement traceability and coverage |
| [MVP acceptance checklist](docs/mvp-acceptance-checklist.md) | Acceptance evidence and residual gates |
| [Phase 3.5 plan](docs/phase3-5-plan.md) | Diagnostics, administration and launcher scope |
| [Dashboard launcher](docs/p35-adm-1c-launcher.md) | Browser and supervisor boundaries |
| [Developer CLI](docs/p35-f2a-developer-cli.md) | Trace, logs and read-only state |
| [Protected credentials](docs/p35-adm-2a-protected-credentials.md) | Optional Secret Service backend |
| [Behavioral testing](docs/p35-adm-6b-behavioral-testing.md) | Dashboard evaluation and terminal integration |
| [Target-host validation](docs/p35-f7a-target-host-validation.md) | Future hardware acceptance, not required for initial local use |

## Repository layout

| Path | Responsibility |
|---|---|
| [src/persona_agent/](src/persona_agent/) | Current Python runtime, domain owners, local transport, HTTP adapter and CLI |
| [migrations/](migrations/) | Ordered PostgreSQL schema changes |
| [dashboard/](dashboard/) | React/TypeScript browser administration |
| [scripts/](scripts/) | Isolated evaluation, review and benchmark entry points |
| [scenarios/](scenarios/) | Repeatable behavioral scenarios |
| [tests/](tests/) | Contract, integration and acceptance tests |
| [docs/](docs/) | Architecture traceability, implementation contracts and operational guides |

The original README was a historical processing outline, not the current
runtime architecture. Its contents remain available in Git history.

## Contributing and safety

Use typed domain-owner contracts, small reviewable changes and automated
tests. PostgreSQL is authoritative; do not introduce a competing scheduler
or mutate persistent state through arbitrary UI/SQL commands. Run external
inference outside database transactions. Preserve lifecycle, evidence,
authorization and retry/recovery fences.

~~~sh
python -m pytest -q
(cd dashboard && npm test && npm run build)
~~~

PostgreSQL integration tests require a **new disposable test database**
configured through `TEST_DATABASE_URL`. Without it, database-dependent tests
skip; do not call that a full integration pass. See the
[quickstart testing section](docs/development-quickstart.md#8-tests-and-evaluation).

Keep credentials, DSNs, private conversations, logs, database dumps and
review packets out of Git. Do not expose the loopback dashboard through a
public listener or reverse proxy. No automatic migration/reset or private
cloud fallback is performed by the launcher.
