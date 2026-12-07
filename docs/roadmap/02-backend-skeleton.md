# Phase 02: Backend skeleton

> Status: **Proposed** · Depends on: 01 · Estimated effort: 1–2 days

## 1. Goal

A running, tested FastAPI service with production-grade structure, configuration, logging and error handling, but no business features yet.

## 2. Requirements

**Functional**
- `GET /api/v1/health/live` (process up) and `/health/ready` (DB reachable, from Phase 03).
- OpenAPI schema at `/api/openapi.json`; docs UI in dev only.
- CORS for the Vite dev origin.

**Non-functional**
- Typed configuration from environment; fails fast on missing values.
- Structured JSON logs with request id.
- Consistent error format (RFC 9457 Problem Details).
- Async throughout.

## 3. Tech stack

| Concern | Choice |
| --- | --- |
| Runtime | Python 3.12+ managed by **uv** |
| Framework | **FastAPI** (latest), **Uvicorn** (dev), Uvicorn workers behind Gunicorn or plain Uvicorn in containers (prod) |
| Validation | **Pydantic v2**, **pydantic-settings** |
| Logging | **structlog** (JSON in prod, pretty in dev) |
| HTTP client (outbound) | **httpx** |
| Tests | **pytest**, **pytest-asyncio**, `httpx.AsyncClient` with ASGI transport |
| Lint / types | Ruff, mypy strict |

## 4. Architecture

Layered, feature-sliced package. Routers stay thin; business rules live in services; data access in repositories.

```
apps/api/
├─ pyproject.toml
├─ src/opsdesk_api/
│  ├─ main.py              create_app(): middleware, routers, exception handlers
│  ├─ core/
│  │  ├─ config.py         Settings (pydantic-settings)
│  │  ├─ logging.py        structlog setup
│  │  ├─ errors.py         AppError hierarchy → Problem Details
│  │  └─ middleware.py     request id, timing, access log
│  ├─ api/v1/
│  │  ├─ router.py
│  │  └─ health.py
│  ├─ modules/             one folder per domain from Phase 03 on
│  │  └─ <domain>/{router,schemas,service,repository,models}.py
│  └─ deps.py              FastAPI dependencies (db session, current user later)
└─ tests/
   ├─ conftest.py
   └─ test_health.py
```

## 5. Implementation steps

1. `uv init apps/api --package`; add dependencies; register in uv workspace.
2. `Settings` with `ENV`, `LOG_LEVEL`, `CORS_ORIGINS`, `DATABASE_URL` (unused yet). `.env.example` committed, `.env` git-ignored.
3. App factory, request-id middleware (accept `X-Request-ID` or generate), structlog binding.
4. Exception handlers: `AppError`, `RequestValidationError`, unhandled → 500 Problem Details without leaking internals.
5. Health router.
6. Tests for health, error format, request id propagation.
7. `just api` → `uv run uvicorn opsdesk_api.main:app --reload --port 8000`.
8. Vite dev proxy: `/api` → `http://localhost:8000` (avoids CORS in dev).
9. CI job: `uv sync`, ruff, mypy, pytest.

## 6. Testing and definition of done

- `pytest` green, ≥ 90% coverage of `core/`.
- `curl localhost:8000/api/v1/health/live` returns `{"status":"ok"}`.
- Frontend can call it through the Vite proxy.
- CI runs backend job in parallel with frontend job.

## 7. Dependencies and prerequisites

- Phase 01 monorepo and CI.
- `uv` installed.

## 8. Scalability and extensions

- Stateless process → scale horizontally behind a load balancer.
- Add rate limiting (Phase 17), OpenTelemetry instrumentation (Phase 17).
- Background work never runs in the API process; it goes to Temporal (Phase 08).
- Consider splitting into services only when a module has a different scaling profile (e.g., connector gateway).
