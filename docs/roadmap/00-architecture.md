# Phase 00: Architecture overview and decisions

> Status: **Proposed**. This document is the map for every other phase. Read it first.

## 1. Goal

Turn the Opsdesk frontend prototype into a production system where AI agents really run business workflows (accounts, sales, support, inventory) for Indian SMBs, with people approving risky actions. Each phase below is small, independently testable and shippable.

## 2. Where we start

| Area | Today |
| --- | --- |
| Frontend | React 19, TypeScript (strict), Vite 8, Tailwind 4, Zustand (persisted to `localStorage`), React Flow builder, dnd-kit, hash router |
| Screens | Chat, Board, Agents, Agent Builder, Settings |
| Data | Seed files in `src/data/*`. Agents never run; approvals and integrations are local flags |
| Contract | `src/types.ts` (Company, Agent, Workflow, Task, Approval, Integration, Chat, Settings, UsageRecord) |
| Seam | `src/store/useStore.ts`: every action maps to one future endpoint |
| Quality | No tests, no lint, no CI. README partly stale |

## 3. Target architecture

```
          Browser / Tauri desktop shell
                      |
           React frontend (apps/web)
     TanStack Query  ·  SSE live channel
                      |  HTTPS (JWT)
              FastAPI API (apps/api) ─────── OIDC provider (Auth0 / Clerk)
         /        |          |        \
  PostgreSQL   Redis     Object store   Temporal server
  (RLS per    (pub/sub,  (S3 / R2,       |
   tenant)    cache,     local disk     Temporal worker (apps/worker)
              limits)    in dev)         |  activities
                                         ├─ LangGraph agent runtime ── Claude / OpenAI / Gemini
                                         ├─ Cloud connectors (Gmail, Sheets, Excel, CRM)
                                         └─ Connector gateway ⇄ Local connector (apps/connector)
                                                                   on customer LAN: Tally, folders, ERP
```

## 4. Key decisions (ADR summary)

| # | Decision | Choice | Why | Alternatives rejected |
| --- | --- | --- | --- | --- |
| D1 | Backend language | **Python 3.12+** | Best ecosystem for LLM agents, document parsing, Temporal Python SDK | TypeScript/NestJS (shared types, weaker AI tooling) |
| D2 | API framework | **FastAPI** + Pydantic v2 | Async, OpenAPI generated for free, most adopted modern Python API framework | Django REST (heavier), Litestar (smaller community) |
| D3 | Database | **PostgreSQL 15+** (15 installed locally; managed 16/17 in prod is compatible) | JSONB for workflow graphs, row-level security for tenants, LISTEN/NOTIFY | MySQL, MongoDB |
| D4 | ORM / migrations | **SQLAlchemy 2.0 (async)** + **Alembic** | Industry standard, typed, mature | SQLModel (thin layer, less control), Tortoise |
| D5 | Durable execution | **Temporal** | Retries, timers, human-in-the-loop waits, pause/resume as signals. Matches the task model exactly | Celery (no durable state), Prefect/Airflow (batch-oriented), Inngest (hosted-first) |
| D6 | Agent reasoning | **LangGraph** inside Temporal activities | Graph-based, tool calling, checkpoints, multi-provider | Raw SDK loops (more code), CrewAI (less control) |
| D7 | Frontend server state | **TanStack Query** + generated client (`openapi-typescript` + `openapi-fetch`) | Caching, optimistic updates, retries; types cannot drift from backend | RTK Query, SWR |
| D8 | Client state | **Zustand** kept for UI-only state | Already in place | — |
| D9 | Live updates | **Server-Sent Events** | One-way server→client is all we need; works through proxies; simple | WebSockets (bidirectional not needed yet) |
| D10 | Auth | **Managed OIDC** (Auth0 or Clerk), backend validates JWT via JWKS | No password handling, SSO later, zero RAM locally | Keycloak (heavy to self-host on 8 GB), hand-rolled auth |
| D11 | Tenancy | Shared DB, `company_id` on every row + **Postgres RLS** | Cheapest to run, strong isolation | DB-per-tenant (ops heavy early) |
| D12 | Monorepo | **pnpm workspaces** (JS) + **uv workspace** (Python), **just** as task runner | Fast, disk-efficient, de-facto standard | Nx (heavy), separate repos (contract drift) |
| D13 | Hosting region | India (AWS `ap-south-1` / GCP `asia-south1`) | Customers are Indian; DPDP Act 2023 data expectations; latency | — |

Every phase doc can amend these with a short "Decision change" note.

## 5. Repository layout (after Phase 01)

```
/
├─ apps/
│  ├─ web/          React frontend (current src/ moves here)
│  ├─ api/          FastAPI service
│  ├─ worker/       Temporal worker: workflows + activities + LangGraph agents
│  └─ connector/    Local connector for Tally / folders (Phase 13)
├─ packages/
│  └─ contracts/    Generated TypeScript API types (from OpenAPI)
├─ docs/roadmap/    These documents
├─ infra/           deploy manifests (Dockerfiles added in Phase 18)
├─ justfile         Cross-language commands (just dev, just test, just lint)
└─ .github/workflows/
```

## 6. Development environment budget (8 GB RAM, M2)

Measured on 2026-12-05: 49 GB disk free, 8 GB RAM, ~3 GB swap in use. Disk is fine; RAM is the constraint. **Do not move the project to an external drive.**

| Process | Approx. RAM | How to run lean |
| --- | --- | --- |
| Vite dev server | 200–400 MB | — |
| FastAPI (uvicorn --reload) | 150 MB | — |
| Temporal worker | 200 MB | — |
| PostgreSQL | 100–200 MB | Homebrew `postgresql@15` (already installed), not Docker |
| Redis | 20 MB | Homebrew |
| Temporal dev server | 150 MB | `temporal server start-dev` (single binary, SQLite) |
| Browser + IDE | 2–3 GB | Close unused tabs |
| **Total** | ~4 GB | Leaves headroom |

LLMs are called via API; no local models.

**No Docker on the development machine.** Every service runs natively (Homebrew / single binaries). Docker Desktop would cost ~2 GB RAM and 10–60 GB disk. Container images are built in GitHub Actions (CI already has Docker), including testcontainers-based tests. If local containers are ever needed, use OrbStack (lighter than Docker Desktop).

Disk budget for Phases 01–17 without Docker: ~3–4 GB (web deps ~400 MB, Playwright Chromium ~300 MB, Python deps ~1 GB, Temporal CLI ~150 MB, caches ~1 GB). Phase 19 adds Rust (2–5 GB).

## 7. Phase index and order

| Phase | Document | Depends on | Delivers | Status |
| --- | --- | --- | --- | --- |
| 01 | [Repo foundation](01-repo-foundation.md) | — | Monorepo, lint, tests, CI | ✅ Done |
| 02 | [Backend skeleton](02-backend-skeleton.md) | 01 | Running FastAPI with health checks | Proposed |
| 03 | [Database and data model](03-database.md) | 02 | Schema + migrations + seed | Proposed |
| 04 | [Auth and tenancy](04-auth-tenancy.md) | 03 | Login, roles, RLS | Proposed |
| 05 | [API contract and reads](05-api-contract-reads.md) | 04 | Frontend reads from API | Proposed |
| 06 | [Mutations](06-mutations.md) | 05 | All actions persist server-side | Proposed |
| 07 | [Real-time updates](07-realtime.md) | 06 | Live board/drawer via SSE | Proposed |
| 08 | [Workflow engine](08-workflow-engine.md) | 06, 07 | Builder graphs run in Temporal | Proposed |
| 09 | [Agent runtime](09-agent-runtime.md) | 08 | LLM-powered steps | Proposed |
| 10 | [Chat](10-chat.md) | 09 | Real agent conversations | Proposed |
| 11 | [Files and documents](11-files-documents.md) | 06 | Uploads, extraction | Proposed |
| 12 | [Cloud integrations](12-cloud-integrations.md) | 08 | Gmail, Sheets, Excel, CRM | Proposed |
| 13 | [Local connector](13-local-connector.md) | 08 | Tally, local folders | Proposed |
| 14 | [Approvals and audit](14-approvals-audit.md) | 08 | Rule engine, audit log | Proposed |
| 15 | [Usage and billing](15-usage-billing.md) | 09 | Metering, Stripe | Proposed |
| 16 | [Notifications](16-notifications.md) | 07 | In-app, email, WhatsApp | Proposed |
| 17 | [Observability and security](17-observability-security.md) | 02+ (continuous) | Tracing, errors, hardening | Proposed |
| 18 | [Deployment](18-deployment.md) | 04+ | Staging and production | Proposed |
| 19 | [Desktop shell](19-desktop-shell.md) | 05+ | Tauri app (optional) | Proposed |

Phases 11–17 can be reordered by business priority once 08 is done. Phase 17 practices (logging, error handling) apply from Phase 02 onward.

## 8. Cross-cutting conventions

- **Contract first:** backend Pydantic schemas are the source of truth; the frontend consumes generated types. `src/types.ts` seeds the first schema.
- **IDs:** UUIDv7 (time-sortable) generated server-side.
- **Time:** store UTC (`timestamptz`), format in the company's time zone on the client.
- **Money:** integer minor units (paise) + currency code. Never floats.
- **Errors:** RFC 9457 Problem Details JSON from the API.
- **Versioning:** URL prefix `/api/v1`.
- **Secrets:** never in git, never in the browser. `.env` locally, secrets manager in cloud.
- **Definition of done (every phase):** code + tests green in CI + docs updated + demoable.

## 9. Workflow for each phase

1. Re-read the phase doc; update it if decisions changed.
2. Get approval to start.
3. Implement on a branch `phase-NN-<name>`, small commits.
4. Tests and CI green; manual demo.
5. Review, merge, mark the doc **Done**.
