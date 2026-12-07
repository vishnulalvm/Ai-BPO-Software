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
    uv run mypy apps/api/src apps/api/tests

# Run unit tests
test:
    pnpm test
    cd apps/api && uv run pytest --cov

# Run end-to-end tests (builds the web app first)
e2e:
    pnpm --filter @opsdesk/web e2e

# Build every package
build:
    pnpm build

# Everything CI runs, in the same order
ci: lint typecheck test build e2e
