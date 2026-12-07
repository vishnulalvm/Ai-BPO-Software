# Phase 01: Repository foundation

> Status: **Proposed** · Depends on: none · Estimated effort: 1–2 days

## 1. Goal

Make the repository ready for a multi-service product: a monorepo layout, consistent tooling, automated tests and CI. No behaviour changes in the UI.

## 2. Requirements

**Functional**
- Commit the in-progress UI restructure (Chat / Board / Agents / Builder) as a clean baseline.
- Move the frontend into `apps/web` without breaking `dev`, `build`, `preview`.
- One command to install, lint, test and run everything.

**Non-functional**
- Lint and format enforced in CI and pre-commit.
- Unit test runner and E2E runner wired in, with first tests for the store.
- CI completes in under 5 minutes.

## 3. Tech stack and tools

| Concern | Choice | Notes |
| --- | --- | --- |
| JS package manager | **pnpm** (via Corepack) | Workspaces, strict dependency graph, saves disk |
| Python tooling | **uv** | Fast installer, lockfile, workspace support, manages Python versions |
| Task runner | **just** (`brew install just`) | One `justfile` for JS + Python commands |
| JS lint/format | **ESLint 9 flat config** + `typescript-eslint` + `eslint-plugin-react-hooks` + **Prettier** | Most widely adopted. Check `typescript-eslint` supports TypeScript 7 (native compiler); if not, pin TS 5.x for linting or use **Biome** as fallback |
| Python lint/format | **Ruff** (lint + format) | Replaces flake8/black/isort |
| Python types | **mypy --strict** (or pyright) | |
| Unit tests (web) | **Vitest** + React Testing Library + jsdom | Shares Vite config |
| E2E | **Playwright** | Chromium only locally to save RAM |
| API mocking | **MSW** | Used from Phase 05 |
| Git hooks | **lefthook** | Fast, language-agnostic (alternative: husky + lint-staged) |
| CI | **GitHub Actions** | Cache pnpm store and uv cache |
| Commits | Conventional Commits | Enables changelogs later |

## 4. Architecture and integration steps

```
apps/web        ← current src/, index.html, vite.config.ts, tsconfig.json, public/
apps/api        ← placeholder (Phase 02)
apps/worker     ← placeholder (Phase 08)
packages/contracts ← placeholder (Phase 05)
pnpm-workspace.yaml, pyproject.toml (uv workspace root), justfile, lefthook.yml
.github/workflows/ci.yml
```

## 5. Implementation steps

1. **Baseline commit** of current working tree (after review). Delete stale duplicate `ai-operations-frontend-prototype-prompt (1).md`; add `dist/` to `.gitignore`.
2. Enable Corepack, convert to pnpm (`pnpm import` from `package-lock.json`), add `pnpm-workspace.yaml`.
3. `git mv` frontend files into `apps/web`; fix paths; verify `pnpm --filter web dev` and `build`.
4. Add ESLint + Prettier configs; fix or suppress existing violations in one commit.
5. Add Vitest; write first tests:
   - `lib/selectors.ts` (agent status derivation).
   - `store/useStore.ts` actions: `decideApproval`, `runTaskAction`, `addTask`, `reorderAgent`.
   - `lib/workflow.ts` `defaultWorkflow` for each approval policy.
6. Add Playwright with one smoke test: open Board, open a waiting-approval task, approve, see status change.
7. Create `justfile`: `install`, `dev`, `lint`, `test`, `e2e`, `build`.
8. Add lefthook: format + lint staged files on commit.
9. Add CI workflow: install → lint → typecheck → unit → build → e2e (headless).
10. Rewrite `README.md` to match current screens and new layout; link this roadmap.

## 6. Testing and definition of done

- `just lint test build` passes locally and in CI.
- Playwright smoke test passes headless in CI.
- App behaves identically to before (manual check of all 5 screens).
- README accurate.

## 7. Dependencies and prerequisites

- Approval of current UI state for the baseline commit.
- GitHub repository (remote) for CI.
- Tools: `brew install just uv lefthook`, `corepack enable`.

## 8. Scalability and extensions

- Add **Turborepo** later if build times grow (remote caching).
- Add Renovate/Dependabot for dependency updates.
- Add Storybook for the `components/ui` primitives if a design system grows.
- Coverage thresholds can be raised phase by phase.

## 9. Risks

| Risk | Mitigation |
| --- | --- |
| TS 7 / Vite 8 too new for some plugins | Pin versions; fall back to Biome for lint |
| Moving files breaks imports | `git mv` + build check before any other change |
