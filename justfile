# Local development shortcuts. See docs/development-quickstart.md.
# Do not load or source dotenv files through the task runner.
set dotenv-load := false
set shell := ["bash", "-eu", "-c"]

default:
    @just --list

# Install Python and dashboard dependencies; build the frontend.
install:
    python3 -m venv .venv
    .venv/bin/python -m pip install -e '.[test,admin-web]'
    cd dashboard && npm install --no-audit --no-fund && npm run build

# Optional protected model configuration dependencies (Secret Service).
install-credentials:
    .venv/bin/python -m pip install -e '.[test,admin-web,credentials]'

# Rebuild after frontend changes.
build-dashboard:
    cd dashboard && npm run build

# Interactively create/update private non-secret local settings.
guided-env-file-configure:
    python3 scripts/dev_tasks.py configure

# Start/create dedicated persistent PostgreSQL (no app startup or migration).
setup-db:
    .venv/bin/python -m scripts.dev_db setup-db

# Apply only pending checksum-journaled migrations to the managed DB.
migrate-db:
    .venv/bin/python -m scripts.dev_db migrate-db

# Initialize/recover one synthetic persona and its local profile.
create-persona:
    .venv/bin/python -m scripts.dev_db create-persona

# Destructive, confirmed reset of the managed synthetic database only.
reset-db:
    .venv/bin/python -m scripts.dev_db reset-db

# Database state, reachability and migration journal.
db-status:
    .venv/bin/python -m scripts.dev_db db-status

# Stop the managed PostgreSQL container without deleting its volume.
stop-db:
    .venv/bin/python -m scripts.dev_db stop-db

# Start/attach to the persistent detached runtime only.
run-app:
    .venv/bin/python scripts/dev_tasks.py run-app

# Open the browser dashboard; never implicitly start the runtime.
start-admin-ui:
    .venv/bin/python scripts/dev_tasks.py start-admin-ui

# Start/attach the runtime and open the dashboard.
run-all:
    .venv/bin/python scripts/dev_tasks.py run-all

# Dashboard with explicit protected model configuration authority.
start-admin-ui-config:
    .venv/bin/python scripts/dev_tasks.py start-admin-ui-config

# Local model registry and budgets without an API-key keyring.
start-model-admin:
    .venv/bin/python scripts/dev_tasks.py start-model-admin

# Native administration/credential issuance UI.
start-native-admin:
    .venv/bin/python scripts/dev_tasks.py start-native-admin

# Authenticated persistent terminal conversation.
chat:
    .venv/bin/python scripts/dev_tasks.py chat

# Live scoped diagnostic metadata.
logs:
    .venv/bin/python scripts/dev_tasks.py logs

# Explicit recovery of a lost, revoked or stale managed development session.
recover-local-session:
    .venv/bin/python scripts/dev_tasks.py recover-local-session

# Runtime status and dependency checks.
status:
    .venv/bin/python scripts/dev_tasks.py status

doctor:
    .venv/bin/python scripts/dev_tasks.py doctor

# Graceful owned runtime stop/restart; no force or reset.
stop-app:
    .venv/bin/python scripts/dev_tasks.py stop-app

restart-app:
    .venv/bin/python scripts/dev_tasks.py restart-app

# Ordinary tests without the PostgreSQL integration DSN.
test:
    env -u TEST_DATABASE_URL .venv/bin/python -m pytest -q

test-dashboard:
    cd dashboard && npm test && npm run build

test-dev-tasks:
    .venv/bin/python -m pytest -q tests/dev_tasks_contract.py tests/dev_db_contract.py
