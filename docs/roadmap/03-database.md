# Phase 03: Database and data model

> Status: **Done** (branch `phase-03-database`) · Depends on: 02

## 1. Goal

Persist every entity the UI uses in PostgreSQL with a migration history, a seed equal to today's demo data, and repository/service layers ready for the API.

## 2. Requirements

**Functional**
- Tables for all types in `src/types.ts`.
- Seed command that loads the Northstar Distribution demo company.
- Readiness probe checks DB connectivity.

**Non-functional**
- Every tenant-owned row carries `company_id` (enables RLS in Phase 04).
- Reversible migrations; no manual schema edits.
- Money in integer paise; timestamps `timestamptz` UTC.

## 3. Tech stack

| Concern | Choice |
| --- | --- |
| Database | **PostgreSQL 15+** (Homebrew `postgresql@15` locally, already installed; managed 16/17 in prod) |
| Driver | **asyncpg** (via SQLAlchemy) |
| ORM | **SQLAlchemy 2.0** typed `Mapped[]` models, async session |
| Migrations | **Alembic** with autogenerate, reviewed by hand |
| IDs | UUIDv7, generated in `core/ids.py` (no extra package; Python 3.14 has `uuid.uuid7`) |
| Test DB | Native local Postgres, separate `opsdesk_test` database; a **Postgres 15 service container** in CI |

## 4. Data model

As built. Every table has a UUIDv7 `id` unless a key is shown. Every table except `companies` and `users` has `company_id` (FK to `companies`, `ON DELETE CASCADE`), not repeated below.

```
companies (slug UNIQUE, name, industry, location, timezone, currency, locale, created_at, updated_at)
departments (name, sort_order)                                  UNIQUE (company_id, name)
users (external_auth_id UNIQUE, email, name, created_at, updated_at)   UNIQUE lower(email); sign-in in Phase 04
memberships (PK user_id + company_id, role, title, created_at)
company_settings (PK company_id, status_labels JSONB, notifications JSONB, default_provider,
                  enabled_providers JSONB, billing_mode, monthly_action_limit, created_at, updated_at)
approval_rules (key, label, detail, enabled, threshold_minor, expression JSONB, sort_order,
                created_at, updated_at)                         UNIQUE (company_id, key)
integrations (kind, name, description, status, account, last_sync_at, note, permissions JSONB,
              created_at, updated_at)
agents (department_id, name, description, purpose, icon, hue, enabled, paused, provider,
        approval_policy, task_prefix, sort_order, last_activity_at, created_at, updated_at)
agent_tools (PK agent_id + integration_id)
workflows (agent_id, version, graph JSONB, is_active, created_by, created_at)
                                                                UNIQUE (agent_id, version); one active per agent
schedules (agent_id, title, description, priority, repeat_every, time_of_day, weekday, month_day,
           paused, next_run_at, last_run_at, run_count, created_at, updated_at)
tasks (ref, agent_id, workflow_id, schedule_id, title, description, category, status, priority,
       progress, eta_minutes, source JSONB, fields JSONB, validation JSONB, output, failure,
       route uuid[], temporal_workflow_id, finished_at, created_at, updated_at)
                                                                UNIQUE (company_id, ref)
task_steps (task_id, position, label, detail, state, at)        UNIQUE (task_id, position), deferred
task_events (task_id, at, message, tone)                        ← append-only
task_handoffs (task_id, from_agent_id, to_agent_id, at, by, note)
approvals (ref, task_id, agent_id, action, reason, amount_minor, status, requested_at,
           decided_at, decided_by, comment)                     UNIQUE (company_id, ref)
activity_events (at, type, agent_id, task_id, message, outcome) ← append-only
chats (user_id, title, created_at, updated_at)
chat_messages (chat_id, at, role, text, agent_id, task_id, agent_ids uuid[])
usage_records (agent_id, task_id, step, actions, tokens_in, tokens_out, cost_minor, at)

Later phases: integration_credentials (12), attachments (11), invitations (04)
```

Indexes: `(company_id, status)` and `(company_id, agent_id)` on tasks, `(company_id, at)` on activity and usage, `(task_id, at)` on events and handoffs, `(chat_id, at)` on messages, `(company_id, status)` on approvals, `(company_id, sort_order)` on agents, `(company_id, next_run_at)` on schedules.

Workflow graphs are **versioned** and immutable: editing in the builder creates a new version; running tasks keep the version they started with.

Derived values stay derived: agent status and agent statistics are computed from flags and tasks, not stored, as in `lib/selectors.ts`. `tasks.finished_at` exists so the statistics can count finished tasks by day.

### Decision changes (made while building)

| # | Was | Now | Why |
| --- | --- | --- | --- |
| C1 | Driver "asyncpg or psycopg 3" | **asyncpg** | One choice was needed. Fastest async driver, the usual pairing with SQLAlchemy async |
| C2 | testcontainers in CI | **GitHub Actions `services: postgres:15`** | The same tests then run locally (no Docker) and in CI with only a different URL. No second code path |
| C3 | `task_steps`, `task_events`, `agent_tools`, `chat_messages` had no `company_id` | **Every tenant-owned table has `company_id`** | The doc's own rule. Without it, Phase 04's row-level security needs a subquery per row on the busiest tables. A test enforces the rule for future tables |
| C4 | Readable ids (`ACC-7842`, `APR-311`) had no home once keys are UUIDs | **`tasks.ref`, `approvals.ref`, `agents.task_prefix`, `companies.slug`** | People see and quote these references. Phase 06 adds the counter that issues new ones |
| C5 | `schedules` and task handoffs/route were missing | **`schedules`, `task_handoffs`, `tasks.route`, `tasks.schedule_id` added** | They are in `types.ts`, and the requirement is a table for every type |
| C6 | `users`, `memberships` deferred to Phase 04 | **Created now** (no sign-in yet) | `approvals.decided_by`, `workflows.created_by` and `chats.user_id` need the foreign key, and the seed has a user |
| C7 | Enum storage not specified | **String + CHECK constraint**, Python `StrEnum` | Adding a value is a simple constraint swap. Native Postgres enums are awkward to change. Autogenerate does not see CHECK changes: write those migrations by hand |
| C8 | `usage_records` deferred to Phase 15 | **Created now**, plus `company_settings.monthly_action_limit` | Phase 05 reads usage long before Phase 15. The seed stores one summary row per agent; Phase 15 adds per-step rows and an idempotency key |
| C9 | `integration_credentials`, `attachments` in this list | **Left to Phases 12 and 11** | Their design (encryption, storage) belongs there. The seed has no rows for them |
| C10 | `database_url` optional | **Required in staging and production**, a secret, defaults to the local database otherwise | Fail fast on missing configuration; never print a password |

Also decided: foreign keys between a company's own rows (for example `tasks.agent_id`) have no `ON DELETE` action. An agent with tasks cannot be deleted, so history is not lost by accident; Phase 06 should archive agents instead. Deleting a company still removes everything, because the check runs after the cascade.

## 5. Implementation steps

1. Start Postgres 15 (`brew services start postgresql@15`), create `opsdesk` and `opsdesk_test` DBs.
2. SQLAlchemy base with naming conventions (stable constraint names for Alembic), `TimestampMixin`, `TenantMixin(company_id)`.
3. Models per module under `modules/<domain>/models.py`.
4. `alembic init -t async`; first migration; review by hand.
5. Repositories with explicit queries (no lazy loading in async: use `selectinload`).
6. Seed script `uv run python -m opsdesk_api.seed` converting `apps/web/src/data/*` to rows (export seed as JSON, then load).
7. `/health/ready` executes `SELECT 1`.
8. Tests: migrations up/down on empty DB, repository CRUD, seed integrity (every pending approval points at a `waiting_approval` task).

## 6. Testing and definition of done

- `alembic upgrade head` and `downgrade base` both succeed in CI.
- Seed loads; row counts match the frontend seed.
- Repository tests run in transactions rolled back per test.

## 7. Dependencies and prerequisites

- Phase 02 app structure.
- Local Postgres running.

## 8. Scalability and extensions

- Partition `task_events`, `activity_events`, `usage_records` by month when they reach tens of millions of rows.
- Read replicas for reports.
- Use `pgvector` later for semantic search over documents and memories (Phase 09/11) instead of a separate vector DB.
- Keep JSONB for flexible per-kind data, but promote fields to columns when they are filtered on.

## 9. Outcome (as delivered)

- **Database core** (`core/db.py`, `core/ids.py`, `deps.py`): async engine and pool created by the app factory and closed on shutdown; `SessionDep` gives each request one session and one transaction (commit on return, rollback on error). `Base` has stable constraint names; mixins for id, timestamps and `company_id`.
- **Schema:** 20 tables in `modules/<domain>/models.py`, enums in `enums.py`, all imported by `opsdesk_api/models.py`. Migration `0001_initial_schema` (autogenerated, reviewed). Run with `just migrate`; new ones with `just migration "<what changed>"`.
- **Integrity in the database, not only in code:** money in paise (`BIGINT`), `timestamptz` everywhere, CHECK constraints for enums, progress 0 to 100, "pending means not decided", "finished means `finished_at` is set", one active workflow per agent, unique task and approval refs per company.
- **Repositories** (`modules/<domain>/repository.py`, base in `core/repository.py`): explicit queries, always filtered by `company_id`, relations loaded with `selectinload` (lazy loading raises). `AgentRepository.save_workflow` adds a version under a row lock. No service layer yet: there are no business rules to put in it until Phases 05 and 06.
- **Seed:** `just seed` (`--reset` to reload; refuses outside local/test). Data lives in `seed/northstar.json`, exported from `apps/web/src/data` by the Vitest test `seed-export.test.ts`, which fails when the two differ (`just seed-export` rewrites the file). The loader maps readable ids to UUIDs, shifts every timestamp so the demo reads as today, converts rupees to paise, and checks the rules foreign keys cannot (each pending approval points at a task that is waiting for approval). It rejects fields it does not know.
- **Row counts** (equal to the frontend seed): 1 company, 7 departments, 1 user, 7 integrations, 7 agents, 19 agent tools, 20 tasks, 78 steps, 55 log lines, 6 approvals, 20 activity events, 4 approval rules, 7 usage rows.
- **Readiness:** `/api/v1/health/ready` runs `SELECT 1` and returns 503 when the database is down.
- **Tests:** 96 pytest tests, 99% coverage. They cover migration up and down, "models and migrations agree" (fails when a model changes without a migration), constraints, company isolation in every repository, cascade delete, and the seed. Each test runs in a transaction that is rolled back. The tests refuse to run against a database whose name does not end in `_test`.
- **CI:** the API job has a Postgres 15 service. `just ci` passes locally.
- **Also fixed:** `apps/api/.coverage` was tracked in git; it is now ignored.

### Left open for later phases

- **Agent statistics (Phase 05).** "14 completed today" in the prototype is a typed-in number. It is not stored. Computed from the 20 seed tasks, the agents page will show small real numbers. If the demo should keep the big numbers, add a daily rollup table and seed it.
- **Default workflows (Phase 05 or 08).** The seed agents have no saved workflow, as in the prototype, where the builder draws a default. The graph refers to tools by the prototype's ids (`"gmail"`); the API should refer to integrations by kind or UUID.
- **Task reference counter (Phase 06).** New tasks need the next `ACC-…` number from the database, not a random one.
- **Deleting agents (Phase 06).** Blocked while the agent has tasks. Archive instead.
- **Same-company foreign keys (Phase 04).** Nothing in the schema stops a task in company A from pointing at an agent in company B. Repositories filter by company and row-level security will add the second lock; composite foreign keys are the strict option if wanted.
- **Row-level security roles (Phase 04).** Migrations and the app use one database role today. Phase 04 splits them.
