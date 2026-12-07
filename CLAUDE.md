# Opsdesk

AI operations platform for Indian SMBs: AI agents run business workflows (accounts, sales, purchasing, inventory, support) and people approve risky actions. The frontend prototype in `apps/web` is being made fully functional, one phase at a time.

## Roadmap progress

- Plan: `docs/roadmap/00-architecture.md` (read first). One document per phase, `01-…` to `19-…`.
- Each phase doc has `Status: Proposed | In progress | Done`. Done docs end with an "Outcome (as delivered)" section.
- The phase index table in `00-architecture.md` has a Status column. Keep it in sync with the phase docs.
- **Current:** Phase 01 (repo foundation) is Done on branch `phase-01-repo-foundation`. **Next:** Phase 02 (backend skeleton).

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
- TypeScript: in `apps/web`, the `typescript` package is aliased to `@typescript/typescript6` (used by ESLint). `tsc` runs TypeScript 7 from `@typescript/native`. See the README.

## Stack

- **Frontend:** React 19, TypeScript, Vite 8, Tailwind 4, Zustand, React Flow, dnd-kit.
- **Planned backend:** Python 3.12 (uv), FastAPI, PostgreSQL, SQLAlchemy 2 + Alembic, Temporal, LangGraph.

## Commands

```bash
just install    # dependencies and git hooks
just dev        # web app at http://localhost:5173
just lint       # ESLint and Prettier check
just typecheck
just test       # Vitest
just e2e        # Playwright on the production build
just ci         # everything CI runs
```
