# Opsdesk

AI operations platform for Indian SMBs: AI agents run business workflows (accounts, sales, purchasing, inventory, support) and people approve risky actions. The frontend in `apps/web` started as a prototype and is being made fully functional, one phase at a time.

## Roadmap progress

- Plan: `docs/roadmap/00-architecture.md` (read first). One document per phase, `01-…` to `19-…`.
- Each phase doc has `Status: Proposed | In progress | Done`. Done docs end with an "Outcome (as delivered)" section.
- The phase index table in `00-architecture.md` has a Status column. Keep it in sync with the phase docs.
- **Current:** Phases 01 (repo foundation), 02 (backend skeleton), 03 (database and data model), 05 (API contract and reads), 06 (mutations: every action saved on the server), 07 (real-time updates: screens follow changes made elsewhere, over server-sent events fanned out by PostgreSQL) and 08 (workflow engine: a worker runs each task through its agent's workflow in Temporal; no step does real work yet) are Done. Phase 04 (auth and tenancy, with Clerk) is In progress: the code is complete, but sign-in has not been tried against a real Clerk application. The remaining steps are in section 9 of `04-auth-tenancy.md`; they start with the user creating the Clerk application and adding its keys. Branches are stacked: `phase-08-workflow-engine` on `phase-07-realtime` on `phase-06-mutations` on `phase-05-api-reads` on `phase-04-auth-tenancy` on `phase-03-database` on `phase-02-backend-skeleton` on `phase-01-repo-foundation`; none is merged to `main` or pushed yet. Work that finished phases left open is listed under "Pending work" in `00-architecture.md`. **Next:** Phase 09 (agent runtime: steps call a model and use tools), and finishing Phase 04 when the Clerk keys exist.

## Working rules

- One phase at a time. Ask the user for approval before starting a phase.
- Re-read the phase doc before starting. If a decision changes, update the doc.
- Branch per phase: `phase-NN-<name>`. Small, focused commits. `just ci` must pass before a phase is done.
- When a phase is finished:
  1. Set its Status to Done.
  2. Add an Outcome section.
  3. Update the Status column in `00-architecture.md`.
  4. Update "Current / Next" in this file.
- Ask the user before creating any new `.md` file.
- Dev machine: 8 GB RAM, M2. **No Docker locally.** Postgres 15 runs through Homebrew. Container images are built in GitHub Actions.
- Auth: Clerk only proves who the person is. Companies, memberships and roles are in our database. Hide controls with `useCan(permission)`; guard endpoints with `require(permission)`.
- Running without Clerk keys: the web app needs the API. With no `VITE_CLERK_PUBLISHABLE_KEY` it sends no token, and the API signs every request in as `OPSDESK_DEV_LOGIN_EMAIL` (`apps/api/.env`; local and test only, never together with `OPSDESK_AUTH_ISSUER`). Keep that working: the end-to-end tests depend on it.
- API contract: `packages/contracts` is generated. After changing an endpoint or a response schema run `just contracts` and commit the result; `just ci` fails when it is stale. The web app calls the API only through `client` and `unwrap` in `apps/web/src/lib/api.ts`.
- Web data: `WorkspaceGate` loads the company's data and `hydrate()` puts it in the Zustand store, which is the browser's copy. Every store action saves through a function in `apps/web/src/api/writes.ts`. A change to something that exists goes through the store's `edit()` (shown at once, undone when the save fails, sent in order with the last confirmed `version`). A create waits for the server and returns `Saved<T>`, so the form keeps its input and shows the reason. On 409 or 404 the store calls `reload()`. `apps/web/src/api/adapt.ts` is the one place that maps API shapes to `types.ts` (paise to rupees, null to undefined). `apps/web/src/data` is the source of the API's seed file and a test fixture; the app does not import it.
- Saved actions (API): a write endpoint checks `require(permission)`, locks the rows it changes (a task before its approval), and in one transaction changes them, calls `Journal.record` (activity line and outbox event) and answers with what is stored. Task status changes only through `transition()` in `modules/tasks/state.py`. Agents, the company profile and settings carry `version`: the request names it and `check_version` answers 409 `stale-version`. Creates and decisions run inside `Idempotency.run`; the browser sends `Idempotency-Key` through `once()`. Request bodies extend `ApiInput`.
- Live updates (API): an event is an `outbox_events` row written in the action's transaction. `Journal.record` writes the activity line and the event; name every other thing the action changes with `Journal.also(topic, id)`, or the other windows will not show it. Topics are `<family>.<what happened>`; a new family needs a handler in `apps/web/src/api/live.ts`. The relay (`modules/system/live.py`, started in the API's lifespan) numbers committed rows with `publish_outbox()` and wakes the streams. No Redis: fan-out is PostgreSQL `LISTEN/NOTIFY`. Events carry ids, not data; something only one person may see is sent with `only_user`.
- Live updates (web): `WorkspaceGate` starts `followCompany()` from the stream position that `fetchWorkspace` read first. For each event `live.ts` reads the changed thing again and gives it to a `receive…` store action, after this browser's saves to it are through (`savesSettled`). Rows read on request (`addTasks`, `addApprovals`) only add what is missing. The store holds every open task, but only the newest finished ones (`olderTasks` is the cursor for more, `taskCounts` the server's totals) and only the approval requests that wait, plus those of opened tasks: do not count finished tasks or decided requests from the store.
- Workflow engine: the worker is `opsdesk_api.engine` in `apps/api`, a second process (`just worker`, needs `just temporal`). The API never calls Temporal: an action that should move a task calls `wake_engine(session, task)` (`modules/tasks/signals.py`) in its transaction, and the worker's dispatcher starts or wakes the task's workflow. The database is the truth: the API applies a person's action at once and the workflow (`engine/workflow.py`) reads the task again (`View`) and follows; it keeps no position of its own. Task status still changes only through `transition()`.
- Workflow engine, writing: everything the engine writes is a method of `RunService` (`engine/runs.py`), one activity and one transaction each: lock the task, give up when another execution owns it (`temporal_run_id`) or the task is not where the run thinks, write, call `Journal`, answer with the task as it is. Keep each one safe to run twice. Workflow code must be deterministic: no clock, database or network in `workflow.py`; `plan.py` and `messages.py` stay pure.
- Workflow engine, steps: what a kind of step does is its executor in `engine/executors.py`. One that cannot do real work yet writes "Not run: …" under the step. Replace executors; do not pretend results. A reason people should read is raised as `StepFailedError`. The builder's `defaultWorkflow` (`apps/web/src/lib/workflow.ts`) and `standard_graph` (`engine/plan.py`) are the same flow: change both.
- Not real yet: no step calls a model or a tool, conditions take their first branch, and agents answer in chat with a fixed line. Do not add pretend progress in the browser.
- Web tests: `mockApi` answers `GET /stream` with a quiet open stream unless the test passes `eventStream().reply`; `stream.send(type, data)` then delivers an event. It answers `GET /engine` with a running engine.
- Engine tests: `running_engine()` in `apps/api/tests/engine.py` gives Temporal's time-skipping test server, a worker and a dispatcher that the test moves by hand (`engine.until(member, task_id, status, hours=1)` lets time pass until the task is there). The demo company's own queued tasks run too: an executor a test replaces must look at `job.task`.
- End-to-end tests change saved data. `e2e/global-setup.ts` loads the demo company again before every run and waits until the worker has brought its queued tasks to rest; a test that decides a seeded approval must pick another one on a retry (see `WAITING` in `e2e/saving.spec.ts`). Tests that let agents work go in `e2e/engine.spec.ts`, which runs after the others. Playwright starts Temporal (port 7243) and a worker itself.
- Database: the API connects as the restricted role `opsdesk_app` (row-level security applies); migrations and the seed use the owner. A new tenant table needs `ENABLE ROW LEVEL SECURITY`, the `tenant_isolation` policy and grants in its migration. Call `set_rls_context` before queries outside a request.
- Database: every tenant-owned table has `company_id`; repositories always filter on it. Enum columns are strings with a CHECK constraint, and Alembic's autogenerate does not see CHECK changes: write that migration by hand. pytest needs the `opsdesk_test` database and `just test` fails if a model changed without a migration.
- TypeScript: in `apps/web`, the `typescript` package is aliased to `@typescript/typescript6` (used by ESLint). `tsc` runs TypeScript 7 from `@typescript/native`. See the README.

## Stack

- **Frontend:** React 19, TypeScript, Vite 8, Tailwind 4, Zustand, TanStack Query 5, openapi-fetch, React Flow, dnd-kit, Clerk (`@clerk/react`).
- **Backend:** Python 3.12 (uv workspace), FastAPI in `apps/api` (package `opsdesk_api`), PostgreSQL 15 with row-level security, SQLAlchemy 2 async (asyncpg), Alembic, PyJWT, Temporal (`temporalio`; the CLI's dev server locally). Planned: LangGraph.

## Commands

```bash
just install    # dependencies and git hooks
just dev        # web app at http://localhost:5173
just api        # API at http://localhost:8000 (docs at /api/docs)
just temporal   # Temporal at localhost:7233 (its own screen at http://localhost:8233); brew install temporal
just worker     # the worker that runs the tasks; needs just temporal
just db-create  # create the opsdesk, opsdesk_test and opsdesk_e2e databases and the opsdesk_app role (once)
just migrate    # apply database migrations
just migration "<what changed>"   # autogenerate a migration; review it by hand
just seed       # load the demo company (--reset to reload, --owner <email> to give a sign-in access)
just seed-export  # rewrite the API seed file after changing apps/web/src/data
just contracts  # regenerate packages/contracts after changing an endpoint or schema
just lint       # ESLint, Prettier, Ruff
just typecheck  # tsc and mypy
just test       # Vitest and pytest
just e2e        # Playwright: the production build against the API, a worker and the opsdesk_e2e database
just ci         # everything CI runs
```
