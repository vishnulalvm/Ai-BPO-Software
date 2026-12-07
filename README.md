# Opsdesk: AI operations workspace

A desktop-first platform where AI agents run business operations (accounts, sales, purchasing, inventory, support) for a company, and people approve the risky actions.

**Current state: frontend prototype with the start of a backend.** The web app runs in the browser on demo data for a sample company, **Northstar Distribution**. The API has the database schema and the same demo data, but no business endpoints yet. No agent calls an AI model and nothing connects to Gmail, Tally or other systems yet. The plan to make it fully functional is in [`docs/roadmap/`](docs/roadmap/00-architecture.md).

## Quick start

Requirements: Node 22 or newer, [pnpm](https://pnpm.io), [just](https://github.com/casey/just), [uv](https://docs.astral.sh/uv/) and PostgreSQL 15 or newer (`brew install pnpm just uv postgresql@15`). uv installs Python 3.12 if it is missing.

```bash
just install    # install dependencies and git hooks
just dev        # web app: http://localhost:5173
```

The API needs a database. Do this once:

```bash
brew services start postgresql@15
just db-create  # creates the opsdesk and opsdesk_test databases
just migrate    # creates the tables
just seed       # loads the Northstar Distribution demo company
just api        # API: http://localhost:8000, docs at /api/docs
```

The web app does not read from the API yet (Phase 05), so `just dev` works without the database.

| Command          | What it does                                                 |
| ---------------- | ------------------------------------------------------------ |
| `just dev`       | Start the web app with hot reload                            |
| `just api`       | Start the API with auto-reload                               |
| `just db-create` | Create the local `opsdesk` and `opsdesk_test` databases      |
| `just migrate`   | Apply database migrations                                    |
| `just migration "<what changed>"` | Write a migration from model changes. Review it before committing |
| `just seed`      | Load the demo company. `just seed --reset` deletes it first  |
| `just seed-export` | Rewrite the API's seed file from `apps/web/src/data`       |
| `just lint`      | ESLint, Prettier and Ruff checks                             |
| `just fmt`       | Format every file                                            |
| `just typecheck` | TypeScript and mypy checks                                   |
| `just test`      | Unit tests (Vitest and pytest). pytest uses `opsdesk_test`   |
| `just e2e`       | End-to-end tests on the production build (Playwright)        |
| `just build`     | Production build to `apps/web/dist`                          |
| `just ci`        | Everything CI runs, in order                                 |

The first `just e2e` needs the test browser: `pnpm --filter @opsdesk/web exec playwright install --only-shell chromium`.

## Repository layout

```
apps/
  web/                React frontend
    src/
      types.ts        Domain types: the proposed API contract
      data/           Demo seed data, one file per entity
      store/          Zustand store: all state and actions
      lib/            Formatting, hash router, selectors, workflow and schedule helpers
      components/     Task card, task drawer, modals, shared UI primitives (components/ui)
      pages/          One file per screen
      test/           Test setup
    e2e/              Playwright tests
  api/                FastAPI service (Python package opsdesk_api)
    src/opsdesk_api/
      main.py         App factory
      core/           Settings, logging, errors (Problem Details), request middleware, database
      api/v1/         Routers (health so far)
      modules/        One folder per domain: enums, models, repository
      models.py       Every model in one import
      seed/           Demo company: northstar.json and its loader
    migrations/       Alembic migrations
    tests/            pytest (needs the opsdesk_test database)
docs/roadmap/         Architecture decisions and the phase-by-phase plan
justfile              Task runner
lefthook.yml          Pre-commit hooks (Prettier, ESLint)
.github/workflows/    CI
```

`apps/worker` and `apps/connector` arrive in later phases. API settings use the `OPSDESK_` prefix; see `apps/api/.env.example`.

### Demo data

`apps/web/src/data` is still the source of the demo data. The API loads a copy, `apps/api/src/opsdesk_api/seed/northstar.json`. A Vitest test (`seed-export.test.ts`) fails when the two differ; after changing the demo data, run `just seed-export` and commit the file.

## Screens

| Screen        | Route           | What it does                                                                                     |
| ------------- | --------------- | ------------------------------------------------------------------------------------------------ |
| Chat          | `#/chat`        | Message one or more agents. Each request becomes a task; agents can share or relay the work      |
| Board         | `#/board`       | One column per agent with its tasks. Drag tasks to hand off, reorder columns, repeating tasks    |
| Agents        | `#/agents`      | List of agents with status and tools                                                             |
| Agent builder | `#/agents/:id`  | Visual workflow canvas (trigger, action, condition, approval, message, notification, delay, loop) |
| Settings      | `#/settings`    | Company, departments, agents, status labels, approval rules, notifications, providers, demo reset |
| Task drawer   | over any screen | Approval request, steps, extracted data, log, and pause / resume / retry / cancel / hand off      |

## Stack

React 19, TypeScript (strict), Vite 8, Tailwind CSS 4, Zustand, React Flow (`@xyflow/react`), dnd-kit, Lucide icons, Geist fonts. Backend: Python 3.12, FastAPI, Pydantic, structlog, PostgreSQL, SQLAlchemy 2 (async, asyncpg), Alembic. Tooling: pnpm and uv workspaces, ESLint, Prettier, Ruff, mypy, Vitest, pytest, Playwright, lefthook, GitHub Actions.

TypeScript 7 runs `tsc`. Because typescript-eslint does not support TypeScript 7 yet, the `typescript` package in `apps/web` is aliased to `@typescript/typescript6` for tooling, and TypeScript 7 is installed as `@typescript/native`. Remove the alias once typescript-eslint supports TypeScript 7.

## What is mocked today

- **Agents and tasks:** work is simulated in the browser. No AI model is called.
- **Approvals:** change local state only. Nothing is posted, paid or sent.
- **Integrations and AI providers:** status labels only. No sign-in, no API keys.
- **Persistence:** browser `localStorage` under `opsdesk-demo-v1`. **Settings → Reset demo data** restores the seed.

## Roadmap

Start with [`docs/roadmap/00-architecture.md`](docs/roadmap/00-architecture.md). Each phase has its own document, and phases are delivered one at a time. The target stack is FastAPI, PostgreSQL, Temporal and LangGraph behind this frontend. `FUTURE_IMPLEMENTATION.md` is the earlier sketch that the roadmap replaces.
