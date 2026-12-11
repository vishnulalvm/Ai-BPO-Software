# Opsdesk task runner. Run `just` to list recipes.

set dotenv-load := false

default:
    @just --list

# Install all dependencies (JavaScript and Python)
install:
    pnpm install
    uv sync --all-packages

# Start the web app at http://localhost:5173
dev:
    pnpm --filter @opsdesk/web dev

# Start the API at http://localhost:8000 (docs at /api/docs)
api:
    cd apps/api && uv run uvicorn --factory opsdesk_api.main:create_app --reload --port 8000

# Start Temporal at localhost:7233 (its own screen at http://localhost:8233). Install once: brew install temporal
temporal:
    mkdir -p .temporal
    temporal server start-dev --db-filename .temporal/dev.db --log-level warn

# Start the worker that runs the tasks. Needs `just temporal`
worker:
    cd apps/api && uv run python -m opsdesk_api.engine

# Create the local databases and the API's restricted role (PostgreSQL must be running: brew services start postgresql@15)
db-create:
    createdb opsdesk 2>/dev/null || true
    createdb opsdesk_test 2>/dev/null || true
    createdb opsdesk_e2e 2>/dev/null || true
    psql -d postgres -qc "CREATE ROLE opsdesk_app LOGIN" 2>/dev/null || psql -d postgres -qc "ALTER ROLE opsdesk_app LOGIN"

# Apply database migrations to the local database
migrate:
    cd apps/api && uv run alembic upgrade head

# Write a new migration from model changes; review the file before committing
migration message:
    cd apps/api && uv run alembic revision --autogenerate -m "{{ message }}"

# Load the demo company (--reset: delete it and load it again; --owner you@example.com: give that sign-in access)
seed *args:
    cd apps/api && uv run python -m opsdesk_api.seed {{ args }}

# Show every company's plan, or set one: just plan northstar --actions 2000 --at-limit stop --name Starter
plan *args:
    cd apps/api && uv run python -m opsdesk_api.plan {{ args }}

# Rewrite the backend seed file from the web app's demo data
seed-export:
    pnpm --filter @opsdesk/web exec vitest run src/data/seed-export.test.ts --update

# Regenerate the web app's API types from the API's OpenAPI document. Run after changing an endpoint or a schema
contracts:
    cd apps/api && uv run python -m opsdesk_api.openapi > ../../packages/contracts/openapi.json
    pnpm --filter @opsdesk/contracts generate

# Fail when the generated API types are out of date
contracts-check: contracts
    git diff --exit-code -- packages/contracts || (echo "The API changed. Run 'just contracts' and commit packages/contracts." && exit 1)

# Lint and check formatting
lint:
    pnpm lint
    pnpm format:check
    uv run ruff check
    uv run ruff format --check

# Format all files
fmt:
    pnpm format
    uv run ruff check --fix
    uv run ruff format

# Type-check every package
typecheck:
    pnpm typecheck
    uv run mypy apps/api/src apps/api/tests apps/api/migrations apps/connector/src apps/connector/tests

# Run unit tests
test:
    pnpm test
    cd apps/api && uv run pytest --cov --cov-fail-under=90
    cd apps/connector && uv run pytest --cov --cov-fail-under=90

# Give a real model sample steps and check its answers. Costs money: needs a provider key in apps/api/.env
evals *args:
    cd apps/api && uv run pytest tests/evals.py {{ args }}

# Run end-to-end tests: the built web app against the API and the opsdesk_e2e database (see `just db-create`)
e2e:
    pnpm --filter @opsdesk/web e2e

# The same tests against the web app as the desktop app builds it: the API on another site, under the app's content security policy
e2e-desktop:
    OPSDESK_E2E_DESKTOP=1 pnpm --filter @opsdesk/web e2e

# Open the desktop app on the web app's dev server. Needs Rust (rustup), which this repository does not ask for otherwise, and `just api`
desktop:
    pnpm --filter @opsdesk/desktop app

# Build every package
build:
    pnpm build

# Everything CI runs, in the same order
ci: contracts-check lint typecheck test build e2e
