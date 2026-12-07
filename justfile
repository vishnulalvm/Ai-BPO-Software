# Opsdesk task runner. Run `just` to list recipes.

set dotenv-load := false

default:
    @just --list

# Install all dependencies
install:
    pnpm install

# Start the web app at http://localhost:5173
dev:
    pnpm --filter @opsdesk/web dev

# Lint and check formatting
lint:
    pnpm lint
    pnpm format:check

# Format all files
fmt:
    pnpm format

# Type-check every package
typecheck:
    pnpm typecheck

# Run unit tests
test:
    pnpm test

# Run end-to-end tests (builds the web app first)
e2e:
    pnpm --filter @opsdesk/web e2e

# Build every package
build:
    pnpm build

# Everything CI runs, in the same order
ci: lint typecheck test build e2e
