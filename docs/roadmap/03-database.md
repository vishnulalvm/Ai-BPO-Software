# Phase 03: Database and data model

> Status: **Proposed** · Depends on: 02 · Estimated effort: 2–3 days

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
| Driver | **asyncpg** (via SQLAlchemy) or **psycopg 3** |
| ORM | **SQLAlchemy 2.0** typed `Mapped[]` models, async session |
| Migrations | **Alembic** with autogenerate, reviewed by hand |
| IDs | UUIDv7 (`uuid-utils` / `uuid6` package) |
| Test DB | Native local Postgres, separate `opsdesk_test` database; **testcontainers** in CI |

## 4. Data model

```
companies (id, name, industry, location, timezone, currency, locale, created_at)
departments (id, company_id, name)
users (id, external_auth_id, email, name)                      ← Phase 04
memberships (user_id, company_id, role)                        ← Phase 04
agents (id, company_id, department_id, name, description, purpose, icon, hue,
        enabled, paused, provider, approval_policy, sort_order, last_activity_at,
        created_at, updated_at)
agent_tools (agent_id, integration_id)
workflows (id, company_id, agent_id, version, graph JSONB, is_active, created_by, created_at)
tasks (id, company_id, agent_id, workflow_id, title, description, category, status,
       priority, progress, eta_minutes, source JSONB, fields JSONB, validation JSONB,
       output, failure, temporal_workflow_id, created_at, updated_at)
task_steps (id, task_id, position, label, detail, state, at)
task_events (id, task_id, at, message, tone)                   ← append-only
approvals (id, company_id, task_id, agent_id, action, reason, amount_minor,
           status, requested_at, decided_at, decided_by, comment)
activity_events (id, company_id, at, type, agent_id, task_id, message, outcome)
integrations (id, company_id, kind, name, status, account, last_sync_at, note,
              permissions JSONB)
integration_credentials (integration_id, encrypted_payload, ...) ← Phase 12
attachments (id, company_id, owner_type, owner_id, name, size, mime, storage_key) ← Phase 11
chats (id, company_id, user_id, title, created_at, updated_at)
chat_messages (id, chat_id, at, role, text, agent_id, task_id, agent_ids uuid[])
company_settings (company_id PK, status_labels JSONB, notifications JSONB,
                  default_provider, enabled_providers JSONB, billing_mode)
approval_rules (id, company_id, label, detail, enabled, threshold_minor, expression JSONB)
usage_records (id, company_id, agent_id, task_id, step, actions, tokens_in,
               tokens_out, cost_minor, at)                     ← Phase 15
```

Indexes: `(company_id, status)` on tasks, `(company_id, at desc)` on activity, `(task_id, at)` on events, `(company_id, status)` on approvals.

Workflow graphs are **versioned** and immutable: editing in the builder creates a new version; running tasks keep the version they started with.

Derived values stay derived: agent status is computed (SQL view or service), not stored, as in `lib/selectors.ts`.

## 5. Implementation steps

1. Start Postgres 15 (`brew services start postgresql@15`), create `opsdesk` and `opsdesk_test` DBs.
2. SQLAlchemy base with naming conventions (stable constraint names for Alembic), `TimestampMixin`, `TenantMixin(company_id)`.
3. Models per module under `modules/<domain>/models.py`.
4. `alembic init -t async`; first migration; review by hand.
5. Repositories with explicit queries (no lazy loading in async: use `selectinload`).
6. Seed script `uv run python -m opsdesk_api.seed` converting `apps/web/src/data/*` to rows (export seed as JSON once, then load).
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
