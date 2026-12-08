# Opsdesk: AI operations workspace

A desktop-first platform where AI agents run business operations (accounts, sales, purchasing, inventory, support) for a company, and people approve the risky actions.

**Current state: tasks run through their agent's workflow; no step does real work yet.** The web app loads a company's agents, tasks, approvals and settings from the API and PostgreSQL, and every action (approve, create a task, send a chat message, edit an agent or a setting) is saved there. A worker runs each task through the workflow drawn in the Agent Builder, in Temporal: it follows the steps and branches, waits for approval where the workflow asks for it, waits out delays, and hands the task to the next agent. The steps that need a tool or an AI model say "Not run" and the run goes on: no agent calls an AI model and nothing connects to Gmail, Tally or other systems yet. A sample company, **Northstar Distribution**, comes with the seed. The plan to make it fully functional is in [`docs/roadmap/`](docs/roadmap/00-architecture.md).

## Quick start

Requirements: Node 22 or newer, [pnpm](https://pnpm.io), [just](https://github.com/casey/just), [uv](https://docs.astral.sh/uv/) and PostgreSQL 15 or newer (`brew install pnpm just uv postgresql@15`). uv installs Python 3.12 if it is missing.

Do this once:

```bash
just install    # install dependencies and git hooks
brew services start postgresql@15
just db-create  # creates the opsdesk, opsdesk_test and opsdesk_e2e databases and the API's database role
just migrate    # creates the tables
just seed       # loads the Northstar Distribution demo company
cp apps/api/.env.example apps/api/.env
```

In `apps/api/.env`, remove the `#` in front of `OPSDESK_DEV_LOGIN_EMAIL=meera@northstar.example`. The API then treats every request as Meera Kulkarni, the demo company's owner, so you need no sign-in provider to start. It only works in local development.

Then, in two terminals:

```bash
just api        # API: http://localhost:8000, docs at /api/docs
just dev        # web app: http://localhost:5173
```

The web app needs the API. If the API is not running, the app says that it could not load and offers a retry.

To have agents run the tasks, install the Temporal CLI once (`brew install temporal`) and start two more terminals:

```bash
just temporal   # Temporal: localhost:7233, its own screen at http://localhost:8233
just worker     # the worker that runs the tasks
```

Without them everything else works: tasks are saved and wait in the queue, and the app says "Agents are not working right now." They start when the worker is back.

### Sign-in (optional)

Sign-in uses [Clerk](https://clerk.com). Clerk proves who a person is; companies, roles and invitations are in our database. It replaces the development sign-in above: remove `OPSDESK_DEV_LOGIN_EMAIL` when you set `OPSDESK_AUTH_ISSUER` (the API refuses to start with both).

1. Create a Clerk application with email and Google sign-in.
2. In the Clerk dashboard, open **Sessions → Customize session token** and add these claims. The API refuses a token without a verified email.

   ```json
   {
     "email": "{{user.primary_email_address}}",
     "email_verified": "{{user.email_verified}}",
     "name": "{{user.full_name}}"
   }
   ```

3. Copy `apps/web/.env.example` to `apps/web/.env` and set `VITE_CLERK_PUBLISHABLE_KEY` (Clerk dashboard → API keys).
4. In `apps/api/.env`, set `OPSDESK_AUTH_ISSUER` to the Frontend API URL shown next to the keys (`https://<your-instance>.clerk.accounts.dev`). To let Clerk email the people you invite, also set `OPSDESK_CLERK_SECRET_KEY`. That one is a secret: it stays in `.env`, which git ignores.
5. Run `just seed --owner you@example.com` with the address you will sign in with. You become an owner of the demo company.
6. Restart `just dev` and `just api`, then open http://localhost:5173.

Without step 5 you can still sign in: the app asks you to create a company.

Roles: **owner** (everything, including billing and deleting the company), **admin** (agents, integrations, settings, team), **manager** (approves), **operator** (creates and manages tasks), **viewer** (reads). The API enforces them; the web app hides what a role cannot use. Row-level security in PostgreSQL keeps each company's rows apart even if a query forgets its filter.

| Command          | What it does                                                 |
| ---------------- | ------------------------------------------------------------ |
| `just dev`       | Start the web app with hot reload                            |
| `just api`       | Start the API with auto-reload                               |
| `just temporal`  | Start a local Temporal server (needs `brew install temporal`). Its data is in `.temporal/` |
| `just worker`    | Start the worker that runs the tasks. Needs `just temporal`  |
| `just db-create` | Create the local databases (`opsdesk`, `opsdesk_test`, `opsdesk_e2e`) and the `opsdesk_app` role |
| `just migrate`   | Apply database migrations                                    |
| `just migration "<what changed>"` | Write a migration from model changes. Review it before committing |
| `just seed`      | Load the demo company. `--reset` deletes it first; `--owner <email>` gives that sign-in access |
| `just seed-export` | Rewrite the API's seed file from `apps/web/src/data`       |
| `just contracts` | Regenerate the web app's API types (`packages/contracts`) after changing an endpoint or schema |
| `just lint`      | ESLint, Prettier and Ruff checks                             |
| `just fmt`       | Format every file                                            |
| `just typecheck` | TypeScript and mypy checks                                   |
| `just test`      | Unit tests (Vitest and pytest). pytest uses `opsdesk_test`   |
| `just e2e`       | End-to-end tests (Playwright): the production build against the API and the `opsdesk_e2e` database |
| `just build`     | Production build to `apps/web/dist`                          |
| `just ci`        | Everything CI runs, in order                                 |

The first `just e2e` needs the test browser: `pnpm --filter @opsdesk/web exec playwright install --only-shell chromium`. Playwright starts its own API on port 8010 with the development sign-in, its own Temporal server on port 7243 (so it needs the Temporal CLI) and a worker, and loads the demo company into `opsdesk_e2e` each time, so it does not touch your `opsdesk` database or a running `just api`, `just temporal` or `just worker`.

## Repository layout

```
apps/
  web/                React frontend
    src/
      types.ts        The screens' data model
      api/            Reads from the API: fetch functions and queries, the adapter to types.ts, the loading gate
      data/           Demo data: source of the API's seed file, and a test fixture. The app does not import it
      store/          Zustand stores: the loaded company and its actions (useStore), signed-in user and companies (useSession)
      lib/            Formatting, hash router, selectors, workflow and schedule helpers, typed API client, permissions
      auth/           Sign-in gate (Clerk), first-run screens
      components/     Task card, task drawer, modals, shared UI primitives (components/ui)
      pages/          One file per screen
      test/           Test setup, the fetch stub, API replies typed from the contract
    e2e/              Playwright tests (run against the real API)
  api/                FastAPI service (Python package opsdesk_api)
    src/opsdesk_api/
      main.py         App factory
      core/           Settings, logging, errors (Problem Details), request middleware, database
      core/auth.py    Session token check (Clerk, JWKS)
      api/v1/         Health checks and the router that includes every module's endpoints
      openapi.py      Writes the OpenAPI document (`just contracts`)
      modules/        One folder per domain: enums, models, repository; service, schemas and router where it has endpoints
      engine/         The worker: the task workflow, its activities, the dispatcher (`python -m opsdesk_api.engine`)
      models.py       Every model in one import
      seed/           Demo company: northstar.json and its loader
    migrations/       Alembic migrations
    tests/            pytest (needs the opsdesk_test database)
packages/
  contracts/          Generated: the API's OpenAPI document and the TypeScript types made from it
docs/roadmap/         Architecture decisions and the phase-by-phase plan
justfile              Task runner
lefthook.yml          Pre-commit hooks (Prettier, ESLint)
.github/workflows/    CI
```

`apps/connector` arrives in a later phase. API settings use the `OPSDESK_` prefix; see `apps/api/.env.example`.

### Demo data

`apps/web/src/data` is the source of the demo data. The web app does not import it; the API loads a copy, `apps/api/src/opsdesk_api/seed/northstar.json`. A Vitest test (`seed-export.test.ts`) fails when the two differ; after changing the demo data, run `just seed-export` and commit the file.

## Screens

| Screen        | Route           | What it does                                                                                     |
| ------------- | --------------- | ------------------------------------------------------------------------------------------------ |
| Chat          | `#/chat`        | Message one or more agents. Each request becomes a task; agents can share or relay the work      |
| Board         | `#/board`       | One column per agent with its tasks. Drag tasks to hand off, reorder columns, repeating tasks    |
| Agents        | `#/agents`      | List of agents with status and tools                                                             |
| Agent builder | `#/agents/:id`  | Visual workflow canvas (trigger, action, condition, approval, message, notification, delay, loop) |
| Settings      | `#/settings`    | Company, team, departments, agents, status labels, approval rules, notifications, providers, usage |
| Task drawer   | over any screen | Approval request, steps, extracted data, log, and pause / resume / retry / cancel / hand off      |

## Stack

React 19, TypeScript (strict), Vite 8, Tailwind CSS 4, Zustand, TanStack Query, openapi-fetch with types from openapi-typescript, React Flow (`@xyflow/react`), dnd-kit, Lucide icons, Geist fonts. Sign-in: Clerk. Backend: Python 3.12, FastAPI, Pydantic, structlog, PostgreSQL with row-level security, SQLAlchemy 2 (async, asyncpg), Alembic, PyJWT, Temporal (Python SDK). Tooling: pnpm and uv workspaces, ESLint, Prettier, Ruff, mypy, Vitest, pytest, Playwright, lefthook, GitHub Actions.

TypeScript 7 runs `tsc`. Because typescript-eslint does not support TypeScript 7 yet, the `typescript` package in `apps/web` is aliased to `@typescript/typescript6` for tooling, and TypeScript 7 is installed as `@typescript/native`. Remove the alias once typescript-eslint supports TypeScript 7.

## Live updates

What another person does (or you, in another window) shows up without a reload. The API writes an event with every change; the browser keeps one stream open (`GET /api/v1/stream`, server-sent events), reads again whatever an event names, and catches up on what it missed after a lost connection. The dot in the header is green while this works, and says "Reconnecting…" when it does not. Between API processes the events travel through PostgreSQL (`LISTEN/NOTIFY`); there is no Redis. Details: [`docs/roadmap/07-realtime.md`](docs/roadmap/07-realtime.md).

The board loads every open task and the newest 100 finished ones. Older ones load with "Show older tasks" or when you search.

## Tasks that run

A task is one run in Temporal. The API never calls Temporal: an action leaves a note in the database, in the same transaction as the change, and the worker starts or wakes the task's run. The run reads the task from the database after everything it does, so a pause, a cancel or a decision takes effect at once, and a run that is lost goes on from the task's list of steps. Pausing stops a task after the step that is at work. In local development the worker waits 2 seconds before each working step (`OPSDESK_ENGINE_STEP_SECONDS`), so a run can be followed on the board. Details: [`docs/roadmap/08-workflow-engine.md`](docs/roadmap/08-workflow-engine.md).

## What is mocked today

- **Agents and tasks:** a task runs through its workflow, and the steps that need a tool or an AI model say "Not run" (Phases 09, 12 and 13). Conditions take their first branch.
- **Chat:** your message and the tasks it makes are saved. The agent's answer is one fixed line (Phase 10). Attached files are saved as names only (Phase 11).
- **Approvals:** the decision is saved and the run goes on or ends. Nothing is posted, paid or sent.
- **Integrations and AI providers:** status labels only. No connection, no API keys.

## Roadmap

Start with [`docs/roadmap/00-architecture.md`](docs/roadmap/00-architecture.md). Each phase has its own document, and phases are delivered one at a time. The target stack is FastAPI, PostgreSQL, Temporal and LangGraph behind this frontend. `FUTURE_IMPLEMENTATION.md` is the earlier sketch that the roadmap replaces.
