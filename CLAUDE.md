# Opsdesk

AI operations platform for Indian SMBs: AI agents run business workflows (accounts, sales, purchasing, inventory, support) and people approve risky actions. The frontend prototype in `apps/web` is being made fully functional, one phase at a time.

## Roadmap progress

- Plan: `docs/roadmap/00-architecture.md` (read first). One document per phase, `01-…` to `19-…`.
- Each phase doc has `Status: Proposed | In progress | Done`. Done docs end with an "Outcome (as delivered)" section.
- The phase index table in `00-architecture.md` has a Status column. Keep it in sync with the phase docs.
- **Current:** Phases 01 (repo foundation), 02 (backend skeleton) and 03 (database and data model) are Done. Phase 04 (auth and tenancy, with Clerk) is In progress: the code is complete and `just ci` passes, but sign-in has not been tried against a real Clerk application. The remaining steps are in section 9 of `04-auth-tenancy.md`; they start with the user creating the Clerk application and adding its keys. Branches are stacked: `phase-04-auth-tenancy` on `phase-03-database` on `phase-02-backend-skeleton` on `phase-01-repo-foundation`; none is merged to `main` yet. **Next:** finish Phase 04, then Phase 05 (API contract and reads).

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
- Auth: Clerk only proves who the person is. Companies, memberships and roles are in our database. Web app without `VITE_CLERK_PUBLISHABLE_KEY` runs in demo mode (no sign-in, every control on); keep that working. Hide controls with `useCan(permission)`; guard endpoints with `require(permission)`.
- Database: the API connects as the restricted role `opsdesk_app` (row-level security applies); migrations and the seed use the owner. A new tenant table needs `ENABLE ROW LEVEL SECURITY`, the `tenant_isolation` policy and grants in its migration. Call `set_rls_context` before queries outside a request.
- Database: every tenant-owned table has `company_id`; repositories always filter on it. Enum columns are strings with a CHECK constraint, and Alembic's autogenerate does not see CHECK changes: write that migration by hand. pytest needs the `opsdesk_test` database and `just test` fails if a model changed without a migration.
- TypeScript: in `apps/web`, the `typescript` package is aliased to `@typescript/typescript6` (used by ESLint). `tsc` runs TypeScript 7 from `@typescript/native`. See the README.

## Stack

- **Frontend:** React 19, TypeScript, Vite 8, Tailwind 4, Zustand, React Flow, dnd-kit, Clerk (`@clerk/react`).
- **Backend:** Python 3.12 (uv workspace), FastAPI in `apps/api` (package `opsdesk_api`), PostgreSQL 15 with row-level security, SQLAlchemy 2 async (asyncpg), Alembic, PyJWT. Planned: Temporal, LangGraph.

## Commands

```bash
just install    # dependencies and git hooks
just dev        # web app at http://localhost:5173
just api        # API at http://localhost:8000 (docs at /api/docs)
just db-create  # create the opsdesk and opsdesk_test databases and the opsdesk_app role (once)
just migrate    # apply database migrations
just migration "<what changed>"   # autogenerate a migration; review it by hand
just seed       # load the demo company (--reset to reload, --owner <email> to give a sign-in access)
just seed-export  # rewrite the API seed file after changing apps/web/src/data
just lint       # ESLint, Prettier, Ruff
just typecheck  # tsc and mypy
just test       # Vitest and pytest
just e2e        # Playwright on the production build
just ci         # everything CI runs
```
