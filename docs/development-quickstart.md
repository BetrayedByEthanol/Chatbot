# Development quickstart

[Repository home](../README.md) · [Phase 3.5 plan](phase3-5-plan.md)

This is the operational entry point for the local development machine. It
explains how to launch the persistent persona application, use the browser
administration and debugging tools, and run independent disposable tests.
It consolidates existing entry points; it is not a new installer or a
production deployment approval.

## Everyday commands with just

Install the [just command runner](https://just.systems/) using your
distribution's package manager or the official installation instructions.
It is an optional development convenience, not a runtime dependency.
From the repository root:

~~~sh
just install
just setup-db
just migrate-db
just create-persona
just doctor
just run-all
~~~

This is the recommended **first-time managed synthetic deployment**.
The database and persona commands are explicit, not automatically run by
the application launcher. For an existing external development database,
skip those three commands and use `just guided-env-file-configure`.
See [database setup](#2-choose-a-database-persistent-or-disposable) below.

Open http://127.0.0.1:8765/ and use the credential displayed in the
interactive launcher terminal. In separate terminals use `just chat`
and `just logs`. Run `just` or `just --list` to see the recipes.

| Shortcut | Actual action |
|---|---|
| `just install` | Create/reuse .venv, install Python extras, install/build dashboard |
| `just guided-env-file-configure` | Guided private local configuration, no provisioning |
| `just setup-db` | Start/create the dedicated persistent PostgreSQL container |
| `just migrate-db` | Apply pending migrations with exact checksum history |
| `just create-persona` | Initialize/recover one synthetic persona and private local profile |
| `just db-status` | Database reachability, volume, migration and initial-persona state |
| `just stop-db` | Stop the managed database without deleting its volume |
| `just reset-db` | Permanently reset only the managed synthetic database; remigrate and provision fresh persona after typed confirmation |
| `just run-app` | Start/attach detached runtime only |
| `just start-admin-ui` | Browser dashboard only, behavioral testing enabled |
| `just run-all` | Start/attach runtime and open unified managed dashboard (one local administrator credential) |
| `just start-native-admin` | Native UI, including trusted scoped session issuance |
| `just install-credentials` | Install optional protected-store dependencies |
| `just start-model-admin` | Model registry and budgets without an API-key keyring |
| `just start-admin-ui-config` | Dashboard with protected API credentials and model/budget configuration |
| `just chat` | Persistent authenticated terminal conversation |
| `just logs` | Scoped diagnostic tail at DEBUG or higher severity |
| `just recover-local-session` | Explicit replacement of a lost, revoked or stale managed client session |
| `just doctor`, `just status` | Dependency checks, runtime/worker status |
| `just stop-app`, `just restart-app` | Existing graceful stop/restart; no forced stop |
| `just build-dashboard` | Typecheck and rebuild frontend |
| `just test` | Ordinary pytest without TEST_DATABASE_URL |
| `just test-dashboard`, `just test-dev-tasks` | Frontend or shortcut/database contract tests |

### Guided configuration and credentials

The wizard writes a git-ignored `.env.development` (owned mode 0600)
in the repository root. It asks for the existing local PostgreSQL host
(loopback IP or local Unix socket directory), port, database, DB role,
provisioned user/instance/operator UUIDs, routing mode, installed model
tag, diagnostic level and optional private runtime directory. It does
not create or migrate a database, select a persona, validate model
quality, issue credentials or start services. It can be run again to
update settings; use '-' to clear an optional model or runtime directory.
Stop the runtime using its old settings before changing deployment/scope.

The file is parsed as a fixed allowlist of simple KEY=value fields by
[scripts/dev_tasks.py](../scripts/dev_tasks.py), **not sourced as shell code**.
Do not add passwords, API keys, bearer tokens or DSNs to this file.
Use local peer authentication or a private libpq pgpass file (0600);
`PGPASSFILE` may point to a privately managed file. Other ambient PG*
variables must be cleared, including PGPASSWORD and PGSERVICE. No
password is read or written by the wizard. For the dedicated managed
database, the shortcuts automatically use the generated private
`.dev-db/pgpass` instead of an ambient PGPASSFILE. For authentication arrangements
outside this bounded local profile, use the direct manual commands below.

The profile is authoritative for the generated application/inspection
DSNs, scoped IDs, primary model, routing, diagnostics and runtime
directory. It derives the connection string without a password. It
provides trusted admin/issuer scope only to the explicitly selected
admin recipes; operator responsibility for the actual identity remains
unchanged. Separately configured role/model-admin/global-health authority
is intentionally not inherited by these shortcuts; use the corresponding
direct commands for those trusted scopes. Existing client bearer prompts, OS/session variables, optional
worker/model environment overrides and restore quarantine are preserved.
`just start-model-admin` enables separate registry/budget configuration
without a keyring. Protected API credential changes still require the
working unlocked Secret Service backend and `just start-admin-ui-config`;
`just install-credentials` installs only its Python dependency. Registry mode still requires an already configured,
owner-approved local registry and resource policy. No external API or
automatic cloud fallback is configured by these shortcuts.

For the **managed synthetic development database**, `just chat` and
`just logs` automatically obtain separate scoped application and
metadata-only inspection credentials. No manual token entry or native
UI visit is required. Direct clients and other databases still use
manual credentials (section 3). Browser operator credentials are
printed by the launcher; browser inspection still uses its existing
explicit credential login. Private content requires separate consent.

`just start-admin-ui`, `just start-model-admin` and `just start-admin-ui-config` do not start the
runtime; use `just run-all` or `just run-app` when needed. Closing
the dashboard or terminal clients is not runtime shutdown. Stop the
managed runtime before launching a dashboard behavioral test; the same
owner lock still applies. The application/dashboard recipes never
provision/reset data or stop PostgreSQL/Ollama/other processes; database
setup, migration, persona bootstrap and stop are separate explicit tasks.
`just test` deliberately unsets
TEST_DATABASE_URL; do not enable other live-test opt-ins accidentally.
Use the isolated regression procedure in section 8 for database tests.

The [justfile](../justfile) is the task inventory. All manual commands
below remain supported for advanced or nonstandard setups.

## 1. Prerequisites and installation

- Linux (the local supervisor uses private Unix sockets and same-UID checks).
- Python 3.11 or newer; Node.js 22.16 or newer and npm.
- PostgreSQL 16 (managed Docker development database below, or an
  operator-provisioned external local database) and a running local
  Ollama server on 127.0.0.1:11434.
- A browser. Tkinter is optional for normal headless runtime operation,
  but needed for the native admin/credential issuance UI described below.
- Docker with Compose v2 and permission to use the local Docker daemon
  for managed PostgreSQL, isolated terminal review/model comparison and
  dashboard behavioral testing; not required for the persistent runtime
  with an existing PostgreSQL server. Host psql is optional for the
  managed workflow: the Python helper connects via psycopg.
- Optional desktop Secret Service, unlocked default collection and a
  session D-Bus connection for browser model configuration/credentials.

From a trusted checkout:

~~~sh
git clone https://github.com/BetrayedByEthanol/Chatbot.git
cd Chatbot
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[test,admin-web]'
(cd dashboard && npm install --no-audit --no-fund && npm run build)
~~~

The current dashboard has no committed npm lockfile; use the above
install command, as CI does. If a reviewed future checkout has a committed
lockfile, use npm ci instead. Rebuild after frontend changes. For optional
credential configuration, install the extra with
`python -m pip install -e '.[test,admin-web,credentials]'`.

Start PostgreSQL and Ollama using the normal host service management.
If Ollama is not already running, start `ollama serve` in a separate
terminal rather than starting a duplicate server. List models and, if
needed, install a chosen local model:

~~~sh
ollama list
# Small smoke-test example, not a recommended final persona model:
ollama pull qwen2.5:0.5b
~~~

No cloud API key is needed. Use models actually installed on your
development machine; newer Qwen and specialized models can be tested
later without committing to a final model architecture.

## 2. Choose a database: persistent or disposable

| Mode | Database | Intended use |
|---|---|---|
| Persistent development | Dedicated, migrated PostgreSQL database | Normal chat, persistent memory, dashboard and workers across restarts |
| Disposable evaluation | Wrapper-owned fresh PostgreSQL container/database | Human review, scenario injection and model comparison |
| Regression testing | Separate empty PostgreSQL database for each fresh suite run | Contract and integration tests |

Never point a test runner or fresh bootstrap procedure at a populated
persona database. The application launcher does not create/migrate a
database, reset state, issue initial user credentials or start
PostgreSQL/Ollama. Use the explicit managed database commands below for
a new synthetic deployment. For an already provisioned development
database, skip fresh bootstrap and use its real authorized IDs and
selected generation.

### Recommended: dedicated persistent Docker database

Use [compose.development.yaml](../compose.development.yaml) and the
[managed database helper](../scripts/dev_db.py) for a new synthetic
development database. No system PostgreSQL service or host psql is
required. Start Ollama separately and make sure the chosen local model
is installed. From the repository root, after `just install`:

~~~sh
just setup-db
just migrate-db
just create-persona
just db-status
just doctor
just start-native-admin
~~~

`create-persona` prompts for an initial label and an installed local
model tag, then requires explicit confirmation. It creates one new
synthetic user/definition/instance with the initial Foreground
selection, using the existing fixture seed pattern. Initial trusted
resource pools are configured through the existing owner API:
tool.readonly capacity 2, cognition.llm capacity 2 with P0 headroom 1.
These are provisional logical development defaults, not measured GPU
capacity or production budget settings. Existing pools are not
overwritten. The command creates the non-secret `.env.development`
profile and reuses the recorded initial identity on retry; it never
renames, reselects or duplicates an existing persona. If the profile
was lost after bootstrap, a retry can recover the same recorded IDs.
An existing unrelated profile or untracked persona state is rejected.
The command does not issue application/inspection credentials, change
tool grants or configure a model registry. The managed chat/logs
shortcuts issue their respective credentials at launch. For other
clients, use the native Credentials page (section 3) and the actual
selected generation; generation 1 applies only to the initial selection.

~~~sh
just run-all
# In separate terminals, no manual credential entry for managed development:
just chat
just logs
~~~

**Managed database scope:** PostgreSQL 16 Alpine, loopback
127.0.0.1:55432, database persona_dev_managed and role persona_dev.
Docker project and named volume are derived from the absolute checkout
path. Port 55432 must be available; no existing PostgreSQL service on
5432 is changed. The helper uses only the local Docker Unix socket and
its fixed Compose template, not ambient Docker/Compose settings.
A generated random password and matching pgpass file live in the
ignored `.dev-db/` directory (0700; files 0600). The generated
password is read by the container via a read-only file mount, not
passed in the command line. The matching profile's launcher supplies
the private pgpass path automatically. Do not copy these files into
Git, shared logs or chat. This is a trusted local Linux/rootful-Docker
development convenience; Docker administrators can access local
container data. It is not production least-privilege provisioning or
encrypted backup storage.

**Migration contract:** the helper accepts only its own authenticated
managed Docker container and volume. A new database must have an empty
application schema; no automatic adoption of a manually migrated
database. The separate persona_dev_setup schema records the managed
project identity, each ordered migration filename and SHA-256 digest,
and the initial bootstrap receipt. Each migration and its journal
entry commit together; a failed migration rolls back its own
transaction. A retry applies only the pending suffix. Changed,
missing, reordered or unknown applied migrations block rather than
replay or fabricate history. This does not certify external schema
changes, back up data, or authorize restored database startup.
The existing restore quarantine and activation guards remain in force.
Stop the runtime and close other database clients before migration
or provisioning; the existing runtime/evaluation ownership lock and
a database advisory lock serialize this managed workflow. These are
cooperative local protections, not an exclusive database-server lock
against arbitrary direct SQL or another operator. Do not run
provisioning/migration/configuration concurrently.

For ordinary subsequent sessions, when the runtime is stopped:

~~~sh
just setup-db
just migrate-db
just doctor
just run-all
~~~

No persona recreation or environment wizard is needed. After an update,
stop the runtime first and review migrations before applying them;
backup/recovery of valuable local state remains the operator's
responsibility. To shut down:

~~~sh
just stop-app
# Close any other database clients first.
just stop-db
just db-status
~~~

`stop-db` stops only its validated project container, preserves the
named volume and leaves Ollama and other databases untouched. Starting
again reuses the volume and credentials. No automatic downgrade or
Docker volume-removal task is provided. Do not move the checkout,
delete `.dev-db/`, change the Compose project identity or manually
prune its volume. If setup failed before creating a volume or local
credential/volume state is missing, the helper deliberately blocks.
Inspect the specific project with the trusted Docker operator; recover
the matching volume and private credential files or explicitly review
a fresh setup in a separate checkout. Do not blindly remove a volume,
regenerate its password or bypass the identity checks. If the current
profile belongs to another database, keep using its existing manual
procedures or set up a separate checkout.

### Reset the managed synthetic database

**Destructive and irreversible for the current database.** Close the
dashboard (Ctrl-C in its launcher), chat/log clients and any evaluation,
then run:

~~~sh
just stop-app
just reset-db
# Type RESET DEVELOPMENT DATABASE when prompted.
just run-all
~~~

Reset is limited to the exact checkout-owned managed Docker container,
volume, database, bootstrap profile and verified journal. It refuses
foreign databases, restore quarantine, active runtime/evaluation,
managed dashboard and other database clients. An owned stopped
PostgreSQL container is started when needed. It never uses FORCE or
deletes the Docker volume. After confirmation it disables new
connections, drops/recreates only the fixed managed database, applies
all ordered migrations and provisions one fresh Foreground persona and
the original initial resource pools. It updates the private profile
with fresh user/persona/principal IDs, preserves the label, model tag,
diagnostic level, runtime directory and database password, and returns
routing to legacy (prompting for a model if none was saved).
All conversation, memory, goals, tasks, configuration, budgets,
diagnostic history and old database bearer records are deleted. Local
managed bearer caches are removed. Ollama model files, repository files,
external backups and protected API keys in Secret Service are not erased.
Any old keyring references are orphaned; remove them explicitly if needed.

A private reset intent is recorded before destruction. If interrupted,
normal managed launches and migration commands refuse to continue.
Close all clients and rerun `just reset-db` with confirmation; a new
database created during the prior attempt is not dropped again. Its
verified migration prefix and bootstrap receipt are resumed. Do not
delete the reset intent, private credentials or volume to bypass a
failure. If ownership or profile identity cannot be verified, manual
review is required. There is no rollback or automatic backup of deleted
contents. This is not a production data-erasure or restore procedure.

The managed migration journal is for this synthetic development database
only. Existing manually migrated databases and disposable test
databases continue to use their separate documented procedures.

### Alternative: manually provision a persistent synthetic development database

For an external local database outside the managed Docker workflow,
an operator must create a dedicated local database, apply the ordered
SQL migrations once and provision a user/persona/selection. There is
no general-purpose production migration or adoption CLI.
The following **synthetic-only, one-time manual example** follows the
existing integration fixture's migration and initial seed pattern
([migration fixture](../tests/conftest.py),
[initial persona fixture](../tests/test_phase1_conversation.py)).
It is documentation, not a production identity provider or a supported
upgrade procedure. Do not rerun it on a populated database. The example
was statically checked against those fixtures; it has not been executed
as a complete setup on a new host.

Create a new empty database called `persona_dev_quickstart` using your
trusted local PostgreSQL operator. Use an account authorized for schema
creation/migrations and the development database. For example, with
an existing authorized PostgreSQL role (replace YOUR_DB_ROLE):

~~~sh
createdb -h 127.0.0.1 -U YOUR_DB_ROLE persona_dev_quickstart
~~~

If the name already exists, stop; use the existing reviewed setup or
choose a new database and adjust the example's explicit guard after
review. Do not drop/reset an existing database.

Use Bash masked input for the DSN; provide explicit 127.0.0.1 and the
database name. Example structure (not a real credential):
`host=127.0.0.1 port=5432 dbname=persona_dev_quickstart user=YOUR_DB_ROLE`.
If password authentication is required, provide it privately. Clear
ambient libpq PG* overrides before use; do not store passwords in
shell history or a committed environment file.

~~~bash
read -rsp 'Dedicated local development DSN: ' PERSONA_APPLICATION_DSN; echo
export PERSONA_APPLICATION_DSN
~~~

Only if this is the new empty synthetic database, from the repository root
run the following one-time initialization in the same terminal. It
deliberately refuses other database names, non-loopback hosts,
ambient PG* overrides, custom schemas/extensions and nonempty databases.
There must be no concurrent migration or provisioning process.

~~~python
# Run with: python - (paste this block, then Ctrl-D), or a private local file.
import os
from pathlib import Path
from uuid import uuid4

import psycopg
from psycopg.conninfo import conninfo_to_dict

dsn = os.environ["PERSONA_APPLICATION_DSN"]
info = conninfo_to_dict(dsn)
if (info.get("host") != "127.0.0.1"
        or info.get("dbname") != "persona_dev_quickstart"
        or {"service", "hostaddr", "options"} & info.keys()
        or any(k.startswith("PG") for k in os.environ)):
    raise SystemExit("Use the explicitly named new local development DB.")

migrations = sorted(Path("migrations").glob("*.sql"))
if not migrations:
    raise SystemExit("Run from the repository root.")
with psycopg.connect(dsn, autocommit=True) as conn:
    if conn.info.dbname != "persona_dev_quickstart":
        raise SystemExit("Wrong database.")
    if conn.execute("""
        SELECT EXISTS (
            SELECT 1 FROM pg_namespace
            WHERE nspname NOT IN ('pg_catalog', 'information_schema', 'public')
              AND nspname NOT LIKE 'pg_toast%'
              AND nspname NOT LIKE 'pg_temp_%'
        ) OR EXISTS (
            SELECT 1 FROM pg_class c JOIN pg_namespace n
              ON n.oid = c.relnamespace WHERE n.nspname = 'public'
        ) OR EXISTS (
            SELECT 1 FROM pg_extension WHERE extname <> 'plpgsql'
        ) OR EXISTS (
            SELECT 1 FROM pg_proc p JOIN pg_namespace n
              ON n.oid = p.pronamespace WHERE n.nspname = 'public'
        ) OR EXISTS (
            SELECT 1 FROM pg_type t JOIN pg_namespace n
              ON n.oid = t.typnamespace WHERE n.nspname = 'public'
        )
    """).fetchone()[0]:
        raise SystemExit("Database is not empty; do not initialize it.")

    for migration in migrations:
        with conn.transaction():
            conn.execute(migration.read_text())

    user, definition, instance, principal = (uuid4() for _ in range(4))
    with conn.transaction():
        conn.execute("INSERT INTO users(id) VALUES (%s)", (user,))
        conn.execute(
            "INSERT INTO persona_definitions(id,stable_key) VALUES (%s,%s)",
            (definition, f"development-{definition}"),
        )
        conn.execute(
            "INSERT INTO persona_instances(id,user_id,persona_id,label) "
            "VALUES (%s,%s,%s,%s)",
            (instance, user, definition, "Development persona"),
        )
        conn.execute(
            "INSERT INTO persona_selection(user_id,instance_id,generation,mode) "
            "VALUES (%s,%s,1,'FOREGROUND')",
            (user, instance),
        )

print("USER_UUID =", user)
print("PERSONA_DEFINITION_UUID =", definition)
print("INSTANCE_UUID =", instance)
print("OPERATOR_PRINCIPAL_UUID =", principal)
print("SELECTED_GENERATION = 1")
~~~

Keep the returned IDs locally; these are identifiers, not credentials.
This creates the minimal synthetic identity and initial Foreground
selection, not application or inspection sessions, a fully configured
resource/model registry or capability grants. Subsequent lifecycle and
domain changes must use existing owner commands, not SQL updates.
If a migration or seed fails, stop and investigate the dedicated
database; migrations commit individually and an interrupted setup is
not an empty database. Do not rerun from the start on a partial or existing
database. Use a fresh database for a reviewed retry or the normal
operator-managed upgrade process. No blanket destructive reset command.

## 3. Configure the runtime and scoped access

For initial local legacy routing, using an installed Ollama tag:

~~~bash
export PERSONA_MODEL_ROUTING=legacy
export PERSONA_APPLICATION_MODEL=qwen2.5:0.5b
# Optional overrides, only if actually installed:
# export SUMMARY_MODEL=YOUR_SUMMARY_MODEL
# export COGNITIVE_MODEL=YOUR_COGNITION_MODEL
# export OLLAMA_MODEL=YOUR_GOAL_EVALUATION_MODEL
~~~

### Legacy inference timeout and thinking

Development `just` launchers default the conversation timeout to **90
seconds** (previously 25) and set thinking off for qwen3.5 tags. The legacy
summary and cognition workers default to **120 seconds** (previously 25),
without changing their thinking settings. These are provisional development
defaults, not production latency targets.
Direct service launches preserve the original 25-second/provider-default
settings. Set explicit environment overrides before the supervisor starts:

~~~sh
PERSONA_CONVERSATION_TIMEOUT_SECONDS=120 PERSONA_CONVERSATION_THINKING=off just restart-app
~~~

The supported prefixes are `PERSONA_CONVERSATION_`, `PERSONA_SUMMARY_`,
`PERSONA_COGNITION_`, and `PERSONA_GOAL_EVALUATION_`; append
`TIMEOUT_SECONDS` (integer 1–300) or `THINKING` (`default`, `on`, `off`).
The two legacy summary workloads share the summary worker settings.
Explicit thinking settings are sent to Ollama; only enable/disable
thinking on models that support it. Goal-evaluation and direct launches
retain the 25-second default. Background thinking retains provider defaults,
including existing structured-call family behavior. The overrides are process environment, not persisted in the
profile; stop/restart with the intended environment. A dashboard-initiated
restart uses the dashboard launch environment. A longer transport timeout
is not an extension of a worker's claim lease or a promise of latency.
Summary and cognition workers request a 300-second lease, bounded by the
existing 300-second P0 operation timeout; the 120-second default leaves
headroom for preparation and commit. A transport timeout near 300 seconds
may still hit the operation fence, and crash recovery may wait longer.
Registry mode ignores these legacy overrides. Its model profiles can
persist their own timeout (1–300 seconds) and optional Ollama thinking
override; otherwise they inherit the provider timeout and existing gateway
default. Different workload policies may select different profiles of the
same installed model.

For managed development only, after fixing a failed summary/cognition
workload, read the failed operation UUID and version in **Execution**. Keep
its persona selected Foreground. Run one explicit same-UID local recovery:

~~~sh
.venv/bin/python -m scripts.retry_failed_inference OPERATION_UUID VERSION --confirm
~~~

Use the exact observed version. The command can stage a fresh admission only
for the current uncommitted failed range. It never resets an attempt counter,
advances a watermark, changes selection, or retries an external effect.
A successful command prints the new operation ID and range, not a completion
receipt. If the command is interrupted or not confirmed, inspect current
range and operation history before issuing another command. The existing
producer reconciles staged-but-not-enqueued work. See
[C4-R8](c4-background-inference-reliability.md) for the diagnostic and recovery contract.

Reuse the privately configured `PERSONA_APPLICATION_DSN`. For an
existing registry-mode deployment, use its owner-approved
`PERSONA_MODEL_ROUTING=registry` instead and verify its workload
profiles/routing/resource budgets; do not force legacy mode just to
bypass a policy. The legacy example does not exercise registered model
accounting/budget admission. Local-only development must not enable an
automatic cloud fallback.

Set the real IDs from your trusted provisioning:

~~~bash
export PERSONA_INSPECTION_DSN="$PERSONA_APPLICATION_DSN"
export PERSONA_INSPECTION_INSTANCE_ID="YOUR_INSTANCE_UUID"
export PERSONA_DIAGNOSTIC_COLLECTION_USER_ID="YOUR_USER_UUID"
export PERSONA_DIAGNOSTIC_COLLECTION_INSTANCE_ID="$PERSONA_INSPECTION_INSTANCE_ID"
export PERSONA_DIAGNOSTIC_LEVEL=DEBUG
~~~

The two diagnostic collection IDs must match the intended real scope.
Collection is opt-in and set **before starting** the supervisor.
INFO is the default level. Use DEBUG for diagnosis or TRACE when needed;
levels never grant access to raw prompts or private text.

The launcher defaults to a per-UID private runtime directory. If choosing
an explicit `PERSONA_RUNTIME_DIR`, use one short absolute directory owned
by the current user with mode 0700 or stricter and use the same value
for all clients. Never start multiple runtime directories against the
same deployment database. Default core workers are text, memory, affect,
summary-schedule, summary, cognition, preparation and notifications.
The procedure and goal-evaluation worker roles are opt-in through
`PERSONA_LOCAL_WORKERS` (comma-separated allowlist); starting a worker
does not authorize its tasks. Resource/capability setup remains owner
configuration. See [runtime launcher](p35-f6a-local-runtime-launcher.md).

### Automatic managed local sessions

The [local session manager](../scripts/dev_sessions.py) is limited to the
trusted same-UID interactive development shortcuts and the initial
synthetic user/instance/principal in the existing managed bootstrap
receipt. It verifies the local Docker/DB identity, exact migration
history, profile IDs and restore safety checks before using the existing
application and inspection owner issuers. It does not create an identity,
change selection, add a public login endpoint or give the clients direct
domain mutation authority. An explicitly supplied application/inspection
token retains the ordinary manual client path.

On the first launch, `just chat` issues a one-hour application session
for the configured selected Foreground generation and a new conversation.
`just logs` independently issues a one-hour DEVELOPER metadata-only
inspection session. It does not confer private read, export, capture or
administrative mutation rights. It may inspect the configured inactive
instance as permitted by the existing inspection owner. Neither launch
records presence or switches personas.

The bearer secrets are held in separate git-ignored
`.dev-db/local-application.json` and `.dev-db/local-inspection.json` files
(owned 0600 under the existing private 0700 directory). Only their
digests are stored by the existing PostgreSQL session owners. The files
are local plaintext secrets protected by OS permissions, not encrypted
vaults or production credential storage. They are never printed,
included in command arguments or stored in .env.development. The chosen
bearer is passed only through the existing client credential environment
mechanism. The same-UID OS account and local Docker administrator remain
trusted; do not share these files or copy them into evidence. A stable,
separate issuer attribution and database advisory lock serialize each
kind's issuance and cache publication.

Reopening either shortcut revalidates the owner's current session
record and reuses a live credential. On expiry, the next launch issues
a fresh credential; application renewal retains its conversation UUID
and current generation. It does not adopt arbitrary previously issued
manual sessions or their conversations. There is no renewal timer,
background service or silent mid-client retry. If a running client
expires, close it and reopen the shortcut; do not replay uncertain
requests with a new key. Use existing status/resume/delivery fences.
Manual lifecycle switches still follow the existing client handoff
contract; the configured profile is not silently rewritten.

An explicitly revoked session, a lost/mismatched cache with an existing
owner record, or changed selection generation blocks automatic renewal.
To recover intentionally:

~~~sh
just recover-local-session
# Choose application or inspection, then confirm the explicit replacement.
just chat
# Or reopen just logs for an inspection recovery.
~~~

This revokes the exact preceding managed session if it is still live
or unrevoked, then uses the existing owner issuer to replace it.
Application recovery retains the previous conversation UUID; the
configured instance must be selected Foreground, with its current
generation. Recovery does not undo a lifecycle change or access another
persona. A malformed or unsafe local cache must first be reviewed and
safely moved aside by the trusted operator; never print its contents.
Deleting a cache alone is not permission to reissue a revoked session.
A crash after issuance but before cache publication requires explicit
recovery. Previously issued manual credentials are not revoked by this
workflow. Normal production/session-issuer policies and direct clients
remain unchanged.

### Manual application and inspection credentials

Use the trusted native administration client for existing scoped issuance;
the browser operator credential does not mint application or inspection
authority. Configure the optional issuer in a trusted local shell:

~~~bash
export PERSONA_SESSION_ISSUER_DSN="$PERSONA_APPLICATION_DSN"
export PERSONA_SESSION_ISSUER_USER_ID="YOUR_USER_UUID"
export PERSONA_SESSION_ISSUER_INSTANCE_ID="$PERSONA_INSPECTION_INSTANCE_ID"
export PERSONA_SESSION_ISSUER_PRINCIPAL_ID="YOUR_OPERATOR_PRINCIPAL_UUID"
persona-admin-ui
~~~

In the native **Credentials** page:

1. Select **Show configured issuer scope** and verify user, instance
   and issuer principal against your authorized deployment.
2. Enter the current selected Foreground generation (1 for the newly
   seeded example), optional existing conversation UUID if applicable,
   and lifetime (default 3600 seconds). Select **Issue application bearer…**
   and confirm the exact scope.
3. Enter the authorized inspection principal UUID, role DEVELOPER,
   METADATA_ONLY content and desired lifetime (default 300 seconds).
   Select **Issue inspection bearer…** and confirm. No consent grant
   needed for metadata-only inspection.
4. Save the returned tokens only in a private local session/approved
   credential store. The secrets are returned once. Never send them to
   the repository, paste them into shell commands or share terminal
   output. Use the same intended application conversation on reconnect.

For a headless authorized operator, the existing
[SessionIssuer](../src/persona_agent/local_admin_core.py) and
[application/inspection owner functions](mvp-07a-authenticated-application.md)
are the underlying interfaces; no generic public sign-up endpoint.
Private inspection requires separate, current, explicit consent and
the corresponding scope, not a stronger role label. See
[native admin and authorization](p35-f6b-local-administration-ui.md)
and [inspection CLI](p35-f2a-developer-cli.md).

## 4. Start and use the browser admin UI

From the repository root, with the virtual environment and scoped
settings above:

~~~sh
persona-local doctor
persona-admin-web --start-runtime --enable-evaluation
~~~

Open [http://127.0.0.1:8765/](http://127.0.0.1:8765/). The launcher normally
opens the browser automatically. It must run in a trusted interactive
terminal; it displays a one-time bootstrap credential value for the
life of the launcher. Login uses the separate opaque browser session,
not a saved credential. Omit `--start-runtime` to open the dashboard
without starting the supervisor. Use `--no-browser` for manual navigation,
`--port 8766` for an available alternate loopback port, or
`--dashboard-dir` to select the trusted built assets explicitly.

### Managed single-administrator dashboard

`just run-all` uses unified administration automatically for the
managed initial synthetic profile. Copy the single local administrator
credential from the launcher and connect once. Runtime controls,
model registry/budgets, metadata inspection/live logs, behavioral
testing and scoped persona controls share that browser session (up to
eight hours). The existing owner-issued inspection and application
bearers are held only on the server and never exposed to the browser.
Login provisions metadata-only inspection and, if the configured
persona is selected Foreground, a separate application session.
Presence changes require explicit owner approval; the dashboard never
automatically selects or activates a persona. A login while the configured persona is selected Background instead
provisions a restricted, generation-bound lifecycle recovery bearer.
It permits same-persona presence previews, approvals and receipts, not
ordinary application actions, inspection grants or cross-persona switches.
Return still requires explicit confirmation. After Return, the next
application-control request provisions a separate Foreground credential
within the existing browser session lifetime. The recovery bearer itself
never becomes an application credential. If another persona is selected,
neither delegate is issued. Migration 0159 is required before starting
the updated runtime; run `just migrate-db` with the runtime stopped.
Cross-persona switches and private inspection grants remain in explicit
native/manual tooling. No private read/export/capture is granted merely
by being the local administrator. The dashboard is still loopback-only
with same-origin JSON, opaque cookie, expiry, logout and owner fences.

`just start-admin-ui` and `just start-model-admin` use the same managed
mode without starting the runtime. `just start-admin-ui-config` adds
the protected backend explicitly. Close an existing managed dashboard
before opening another. Direct launchers and externally managed profiles
retain the separate authority modes below.

| Login authority | Use this credential | Available pages |
|---|---|---|
| Local operator · runtime controls | Terminal-issued operator credential | Runtime management, Diagnostic configuration, Behavioral testing (explicit opt-in) |
| Local configuration · models, credentials and budgets | Separate terminal-issued configuration credential, see below | Model registry, Model credentials, Budgets & usage |
| Inspection · metadata & diagnostics | Scoped inspection token | Instance overview, live diagnostics, logs & failures, turn/execution diagnostics, persona state, memory & workflow |
| Application · persona selection & presence | Existing scoped application bearer | Explicit persona lifecycle actions |
| Application · operational controls | Existing scoped application bearer | Supported owner-authorized operational controls |

For separate-authority deployments, disconnect/change authority to use
a different credential. Restarting any dashboard rotates its bootstrap
credentials and invalidates browser sessions. Do not reuse an unrelated
instance's bearer. The browser does not replace all native admin forms.
See [dashboard launcher](p35-adm-1c-launcher.md).

### Optional model registry and budget editor

For managed development, open **Model registry** or **Budgets & usage**
directly in the unified dashboard from `just run-all`. For an external
profile using separate authority, close the dashboard and run
`just start-model-admin`, then use its separate configuration credential.
Both modes use the same existing owner previews/approvals.
No protected backend is selected in this mode. Credential inventory/check
can be read, but credential mutations and cloud credential resolution are
blocked. Existing cloud provider metadata can still be managed; no new
cloud provider can be enabled without its protected key. This does not
alter independently configured runtime authority.

In **Model registry → overview**:

1. **Running model configuration** reads a bounded snapshot from the
   actual supervisor via its existing same-UID control socket. It shows
   startup routing mode, model/timeout/thinking for legacy conversation,
   summary, cognition and optional goal evaluation, plus worker liveness.
   An older or stopped supervisor may not provide these settings. Registry
   workers resolve a profile per dispatch, so they have no fixed active
   model to report. Liveness is not execution progress.
2. **Installed Ollama models** automatically reads the selected numeric
   loopback endpoint's `/api/tags` catalog. The list is bounded to 128
   distinct valid tags and includes model file size when available. It
   neither pulls nor loads models, determines their capabilities, nor runs
   inference. The Profiles editor also offers a discovered-tag selector;
   exact manual model identifiers remain supported.
3. **Workload assignments** shows declared registry candidate order,
   profile/provider timeout, thinking and audit-persona restrictions.
   Select an installed tag directly, set timeout and thinking, and
   explicitly attest structured output support where needed. Choose
   **Save assignment (review)** then **Confirm edit**. One revision creates
   an enabled local provider if absent, creates or updates a dedicated
   profile, and replaces that workload's policy with a fixed assignment.
   New profiles use provisional limits of 48,000 context characters,
   4,096 output tokens and one concurrent dispatch. Existing dedicated
   profile limits are preserved. Disabled providers require explicit
   enabling; shared profiles and dependent restrictions are never
   silently rewritten. Advanced editors retain fallback/adaptive order,
   profile permissions and restrictions. Candidate order is not actual
   dispatch selection.
   Use Route & probes for explicit eligibility and synthetic admission
   checks, and existing turn/operation diagnostics for historical dispatches.

To switch from the legacy development defaults:

- In Overview, save assignments for conversation, short/long summary,
  cognitive reflection and any enabled goal-evaluation workload.
  Confirm each reviewed edit. Do not claim structured or thinking
  support without checking the actual model. Verify budget/resource
  policy and route/probe results.
- In the unified dashboard's **Deployment routing** panel choose Registry,
  then **Save routing configuration**. The managed profile revision is
  checked and each configured model workload must have an eligible
  private profile. Saving persists configuration, not execution
  permission. The panel separately reports saved and running routing.
- Choose **Apply saved routing (restart runtime)** to invoke the existing
  graceful restart path. The launcher reloads the private profile;
  verify the new running settings. The runtime still checks restore,
  admission and resource policies. No UI edit automatically enables
  optional workers or switches persona.
- For external/separate-authority profiles, stop the runtime and use
  `just guided-env-file-configure` to change deployment routing, then restart.

Once registry routing is active, committed changes are read at the
existing revision-pinned inference boundaries. They persist across
restarts. An already admitted request retains historical attribution;
a profile timeout does not extend an operation's lease. Synthetic probes
still have their shorter 15-second maximum transport timeout. The
original JSON serialization is preserved for profiles without overrides,
so historical receipt digests and revision fingerprints remain valid.

For API key operations,
use `just install-credentials` and `just start-admin-ui-config` instead.
For manual protected configuration, ensure an unlocked Secret Service
collection and matching session D-Bus address, then set:

~~~bash
export PERSONA_CREDENTIAL_BACKEND=secret-service
export PERSONA_ADMIN_DSN="$PERSONA_APPLICATION_DSN"
export PERSONA_ADMIN_USER_ID="YOUR_USER_UUID"
export PERSONA_ADMIN_INSTANCE_ID="$PERSONA_INSPECTION_INSTANCE_ID"
export PERSONA_ADMIN_PRINCIPAL_ID="YOUR_OPERATOR_PRINCIPAL_UUID"
persona-admin-web --enable-credentials --start-runtime --enable-evaluation
~~~

Use the **separate configuration credential** printed in the terminal.
With the existing operator UI or owner CLI, register the local Ollama
provider, model profile(s) with supported capabilities/permitted
workloads/privacy limits, routing policy and resource budgets. Use
synthetic probes and exact preview/confirmation; inspect owner readback.
Before switching to registry mode, verify required profiles/policies
and budget/resource admission. Set `PERSONA_MODEL_ROUTING=registry` and
perform a planned restart using that configuration. Legacy model
environment overrides are not a substitute for registry routing.
Keep external APIs disabled/unconfigured in the current development
scope. Adding a future provider requires its supported adapter, explicit
configuration and authorized verification; do not use environment API
key fallbacks. For full details:
[protected credential setup](p35-adm-2a-protected-credentials.md),
[model configuration](p35-adm-2b-model-configuration.md),
[resource budgets](p35-adm-2c-resource-budgets.md).

## 5. Normal conversation and persistent lifecycle

For the managed development deployment, use `just chat` in a second
terminal. For manual clients, activate the same Python environment,
use the same runtime directory and connect:

~~~sh
persona-local open chat
~~~

Enter the authorized application bearer at the masked prompt.
`persona-chat` is the equivalent direct client. Ordinary text chat
acknowledges delivery automatically after successful display/flush; it
does not claim the human read it. If ACK delivery is uncertain, use the
reported `/ack RESPONSE_UUID` to recover rather than resend text.
Manual delivery testing remains available via
`persona-local open chat --manual-ack` or `persona-chat --manual-ack`
(using the manual client credential path). Useful chat commands:

| Chat command | Meaning |
|---|---|
| /help | List commands |
| /status | Current session/response status |
| /presence | Explicit primary activity |
| /resume TURN_UUID | Read/recover an existing turn |
| /ack RESPONSE_UUID | Confirm response delivery (explicit confirmation) |
| /retry | Retry the exact uncertain submission key |
| /quit | Close the chat client only |

Use the same conversation identity where appropriate. Do not create a
different submission to retry an unknown outcome. Application credentials
are bound to selection/generation; after a lifecycle change use the
owner-returned successor credential or trusted fresh provisioning.

Runtime commands (trusted local operator; same runtime directory):

~~~sh
persona-local status
persona-local stop
# After configuring a stopped runtime:
persona-local start
# For a deliberate stop and restart with the current configuration:
persona-local restart
~~~

Only run the requested action, not the entire example as a routine.
Closing the dashboard server with Ctrl-C, the browser, or chat does not
stop workers or change persona presence. Explicit lifecycle actions
control Foreground/Background/selection separately. Stop/restart acts on
owned processes and preserves the DB/Ollama. `persona-local stop --force`
is a crash-style stop, not the default and not proof external work stopped.
Unknown-effect recovery remains owner-mediated.

## 6. Debugging, monitoring and logging

No separate monitoring daemon or graphical start script is necessary:
the browser dashboard and the developer CLI are the existing entry points.

### Browser diagnostics

- Login as **Local operator** to view process/worker state and use
  **Diagnostic configuration**. The live threshold change applies to the
  actual application buffer; worker live-level adjustment is currently
  unsupported. Verify owner readback and confirm the exact change.
- Login as **Inspection** to see **Live diagnostics**, **Logs & failures**,
  **Turn diagnostics**, **Execution diagnostics**, **Persona state** and
  **Memory & workflow**. Filter by domain/severity/turn/operation or trace
  and use bounded metadata export when needed.
- The collection scope is fixed at startup; changing the browser
  diagnostic level cannot enable missing collection. If the startup scope
  changes, perform an explicit planned runtime restart with the new
  authorized settings. Do not reset the database.

### Terminal diagnostics

Use `just logs` for automatic managed metadata-only access. For the
manual CLI, use a separate terminal with the virtual environment,
`PERSONA_INSPECTION_DSN` and `PERSONA_INSPECTION_INSTANCE_ID`
set to the authorized scope. The CLI prompts for the inspection bearer
(or accepts a privately provided `PERSONA_INSPECTION_TOKEN`).

~~~sh
persona doctor
persona debug --follow --level debug
~~~

Ctrl-C exits the reader only. Other examples (run separately):

~~~sh
persona debug --follow --domain model --level debug
persona debug --limit 100 --format json
persona trace --turn TURN_UUID
persona trace --operation OPERATION_UUID --format json
persona inspect context --turn TURN_UUID
persona inspect conversation
persona inspect memory
persona inspect thoughts
persona inspect emotions
persona inspect relationship
persona inspect goals --tree
persona inspect operations
persona inspect background
persona inspect models
persona inspect budgets
~~~

Only use UUIDs within the authorized scope. JSON/text reads have the same
access restrictions. Preserve the continuation cursor when resuming live
logs. Empty/filtered/gapped output is not proof of no processing;
unavailable or not-recorded metrics must stay unknown. Collection is
bounded and retention-limited, not an unrestricted system log or
persistent worker stdout/stderr archive. Separate diagnostic metadata,
durable owner events/audit and cognitive state. Raw content is not
enabled by TRACE.

For broader operator aggregate health, `persona-global-health --limit 50`
requires separately configured `PERSONA_GLOBAL_HEALTH_DSN` and
`PERSONA_GLOBAL_HEALTH_PRINCIPAL_ID`; it is not a process heartbeat.
See [diagnostic configuration](p35-adm-6a-diagnostic-controls.md),
[developer CLI](p35-f2a-developer-cli.md) and
[administrative owner ledger](p35-f7c-administrative-closure.md).

## 7. Development-machine functional validation (C4)

Use only a dedicated synthetic deployment, not private or production
persona data. Record the exact Git checkout, local model tag, worker
configuration and PASS/FAIL/BLOCKED/NOT RUN for each actual check:

- Doctor and launcher, terminal chat response/ACK, reconnect with
  preserved conversation/memory; inspect the same turn in the browser.
- Verify operator vs inspection vs application/configuration access
  separation. Confirm unauthorized reads/actions fail. Review a synthetic
  private state only with explicit scoped consent; withdraw and confirm
  private display clears.
- Observe worker process state and actual persisted owner progress;
  check diagnostic level/readback, filters and cursor gaps.
- Exercise goal creation/approval, priority/status, model/budget
  changes, safe cancellation/retry and private correction through
  the required owner paths; use native UI where browser parity is absent.
- Explicit departure/return/switch, correct successor credential,
  close browser/chat without stopping runtime, stop/restart preserving
  state, no unrelated process or database changes.
- If enabling browser model configuration, test actual desktop protected
  store availability, safe rotation/revocation with authorized synthetic
  credentials where appropriate; no live external-provider call required.

This checklist is a practical development entry point, not the complete
original acceptance matrix. See [ADM-7 manual checklist](p35-adm-7-integrated-acceptance.md)
and [F7 consolidated evidence](p35-f7-consolidated-acceptance.md).
Record model/hardware observations without production latency targets.
Final target-host acceptance, actual cloud verification and independent
quality review remain separate.

## 8. Tests and evaluation

### Quick regression checks

~~~sh
python -m pytest -q
(cd dashboard && npm test && npm run build)
~~~

Database-dependent pytest tests skip without TEST_DATABASE_URL. For a full
integration suite, create another **new empty disposable** PostgreSQL
database and supply its DSN privately. Do not run these tests against
persona_dev_quickstart or any populated database.

~~~bash
read -rsp 'Disposable regression database DSN: ' TEST_DATABASE_URL; echo
export TEST_DATABASE_URL
python -m pytest -q
unset TEST_DATABASE_URL
~~~

The session fixture applies ordered migrations; use a new empty database
for a fresh test run. The explicit browser/live evaluation and managed database acceptance
files are not collected by normal pytest naming. The driver-free
shortcut and managed DB contracts are also explicitly invoked by
`just test-dev-tasks`. The real managed database test runs against a
separate temporary checkout path and unused loopback port 55432 in
CI; do not invoke it against a running development deployment. Their dedicated setup
is documented in the [ADM workflow](../.github/workflows/adm-dashboard.yml)
and [ADM-7 ledger](p35-adm-7-integrated-acceptance.md).

### Behavioral testing in the browser

Start the dashboard with `--enable-evaluation` (section 4). Stop the
managed persistent runtime before launching a test; evaluation and
runtime share the ownership lock. Also ensure no unrelated competing
Ollama workload. This does not constitute a global hardware lock.
Use **Local operator → Behavioral testing**, choose a suite, installed
model ID(s), model-only/full/both mode where supported, thinking
setting and confirm the isolated run. Actual tests use their own Docker
PostgreSQL instance/database and local Ollama. Do not point them at your
persistent database. Check result, evidence status, timings and
cooperative cancellation; read the independent review packet using
the existing review tooling. Browser-hosted chat is not implemented.

### Terminal human review and goal injection (isolated)

These wrappers do not require manual persistent database provisioning:

~~~sh
scripts/start-terminal-review-human --model qwen2.5:0.5b
scripts/start-terminal-injection-test-goal-creation --model qwen2.5:0.5b
~~~

Run one at a time; choose a different installed model if desired.
For the human harness use /session NAME, /restart, /state, /rate and /quit.
Each wrapper creates its own disposable PostgreSQL Compose project and
publishes private evidence; cleanup is ownership-scoped. Failure to
publish evidence may retain the project for recovery. The standalone
wrappers do not acquire the dashboard evaluation controller's runtime
lock; stop competing development/model activity before using them.

### Model comparison

Configure the **disposable** .env.e2e from
[.env.e2e.example](../.env.e2e.example) according to
[model-comparison instructions](model-comparison.md). Keep it out of Git.
Example for two installed models (not final model recommendations):

~~~sh
scripts/compare-persona-models --models qwen2.5:0.5b,qwen2.5:1.5b --mode both --thinking default
~~~

Each case has fresh state and a private comparison directory.
Use full vs model-only to distinguish runtime behavior from model-forced
reply paths. A passing contract/behavioral check or lower latency does
not choose a quality winner. Complete independent blinded human review
before making a quality claim. Read [model comparison](model-comparison.md),
[terminal harnesses](terminal-review-harnesses.md) and
[behavioral dashboard](p35-adm-6b-behavioral-testing.md) for precise
output, scoring, ownership and recovery instructions.

## 9. Troubleshooting

| Symptom | Check/action |
|---|---|
| Command not found | Activate the installed virtual environment; reinstall editable package if necessary. |
| Dashboard unavailable / missing assets | Build dashboard/dist; check Python admin-web extra, Node version, interactive terminal, loopback port and trusted asset path. |
| Database unreachable or incomplete schema | Run persona-local doctor; verify private DSN and migration state. Never initialize over an existing DB. |
| Restore startup blocked | Investigate restore interlock and schema/evidence; do not bypass quarantine or activation guards. |
| Ollama unavailable / model not listed | Verify server at loopback 11434, ollama list, exact model tags and running settings in Model registry → overview. Registry mode requires owner probes. |
| MODEL_UNAVAILABLE with detail TIMEOUT, INVALID_PROVIDER_RESPONSE, ROUTE_UNAVAILABLE or BUDGET_UNAVAILABLE | Inspect the finite failure detail and exact runtime/registry settings. Use existing retry/recovery keys rather than submit duplicate text. Not all model failures have a more specific detail; persistent diagnostics retain the existing reason contract. |
| Managed chat/logs credential revoked, stale or lost | Review the configured scope; use just recover-local-session only for an intentional replacement. |
| Browser credential rejected | Check selected authority, configured instance, expiry/revocation and application generation; issue a fresh appropriate credential via trusted owner. |
| Model registry/budget pages unavailable | Managed profiles use just run-all with one administrator credential. For external profiles, use just start-model-admin and its separate configuration credential. Only protected API credentials require the protected backend. |
| Interrupted reset | Close all clients and dashboard; stop runtime; rerun just reset-db with confirmation. Do not remove the intent file or volume. |
| Empty live logs | Verify both collection UUIDs and startup level, runtime state and matching inspection scope; generate a synthetic turn. |
| Runtime or evaluation busy | Check supervisor status and ownership; cancel/stop through the correct owner. Never delete locks, reset leases or kill arbitrary processes to force admission. |
| Worker alive but no progress | Inspect queues, resource pools, authorization, model eligibility, background preparation/epoch and actual owner results. Liveness is not a progress certificate. |
| Test failed / disposable container retained | Inspect the invocation-specific private report and printed recovery instructions. Do not run broad Docker prune/down or delete unrelated volumes. |

Never expose the loopback dashboard remotely; never commit DSNs, bearer
tokens, API keys, raw prompts, private logs, transcripts or database dumps.
Use explicit approved scope for any private content and keep retention
and restore fences intact.

## 10. Further reading and deferred acceptance

- [Current development roadmap](development-roadmap.md) and
  [implementation matrix](user-story-implementation-matrix.md).
- [Original Phase 3.5 exit criteria](phase3-5-plan.md#exit-criteria),
  [F7 evidence](p35-f7-consolidated-acceptance.md) and
  [ADM-7 acceptance](p35-adm-7-integrated-acceptance.md).
- [F7a target-host protocol](p35-f7a-target-host-validation.md) — reopen
  when final hardware and workload-model choices exist, and approve
  thresholds before measuring. Development observations are not an SLA.
- [F7b provider verification](p35-f7b-provider-verification.md) — local-only
  scope or explicit authorized synthetic live-provider verification; no
  cloud API call is needed for this quickstart.

The entry points and environment variables above were reviewed against
the merged implementation. This documentation change does not add a
bootstrap executable, change application authority, select final hardware
or models, activate external APIs or establish formal acceptance.
