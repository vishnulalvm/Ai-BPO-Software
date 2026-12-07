# Opsdesk

AI operations platform for Indian SMBs: AI agents run business workflows (accounts, sales, purchasing, inventory, support) and people approve risky actions. The frontend prototype in `apps/web` is being made fully functional, one phase at a time.

## Roadmap progress

- Plan: `docs/roadmap/00-architecture.md` (read first). One document per phase, `01-…` to `19-…`.
- Each phase doc has `Status: Proposed | In progress | Done`. Done docs end with an "Outcome (as delivered)" section.
- The phase index table in `00-architecture.md` has a Status column. Keep it in sync with the phase docs.
- **Current:** Phases 01 (repo foundation), 02 (backend skeleton) and 03 (database and data model) are Done. Branches are stacked: `phase-03-database` on `phase-02-backend-skeleton` on `phase-01-repo-foundation`; none is merged to `main` yet. **Next:** Phase 04 (auth and tenancy). It needs a decision first: Auth0 or Clerk.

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
- Database: every tenant-owned table has `company_id`; repositories always filter on it. Enum columns are strings with a CHECK constraint, and Alembic's autogenerate does not see CHECK changes: write that migration by hand. pytest needs the `opsdesk_test` database and `just test` fails if a model changed without a migration.
- TypeScript: in `apps/web`, the `typescript` package is aliased to `@typescript/typescript6` (used by ESLint). `tsc` runs TypeScript 7 from `@typescript/native`. See the README.

## Stack

- **Frontend:** React 19, TypeScript, Vite 8, Tailwind 4, Zustand, React Flow, dnd-kit.
- **Backend:** Python 3.12 (uv workspace), FastAPI in `apps/api` (package `opsdesk_api`), PostgreSQL 15, SQLAlchemy 2 async (asyncpg), Alembic. Planned: Temporal, LangGraph.

## Commands

```bash
just install    # dependencies and git hooks
just dev        # web app at http://localhost:5173
just api        # API at http://localhost:8000 (docs at /api/docs)
just db-create  # create the opsdesk and opsdesk_test databases (once)
just migrate    # apply database migrations
just migration "<what changed>"   # autogenerate a migration; review it by hand
just seed       # load the demo company (--reset to reload)
just seed-export  # rewrite the API seed file after changing apps/web/src/data
just lint       # ESLint, Prettier, Ruff
just typecheck  # tsc and mypy
just test       # Vitest and pytest
just e2e        # Playwright on the production build
just ci         # everything CI runs
```
