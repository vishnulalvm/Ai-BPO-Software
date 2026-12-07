import asyncio

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from opsdesk_api.api.v1 import health
from opsdesk_api.core.config import Settings
from opsdesk_api.main import add_readiness_check, create_app


async def test_live_reports_ok_and_version(client: AsyncClient, app: FastAPI) -> None:
    response = await client.get("/api/v1/health/live")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "version": app.version}


async def test_ready_checks_the_database(client: AsyncClient, migrated: None) -> None:
    response = await client.get("/api/v1/health/ready")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "checks": {"database": "ok"}}


async def test_ready_is_unavailable_when_the_database_is_down() -> None:
    settings = Settings(env="test", database_url="postgresql+asyncpg://localhost:1/nowhere", _env_file=None)
    app = create_app(settings)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/api/v1/health/ready")
    assert response.status_code == 503
    assert response.json() == {"status": "unavailable", "checks": {"database": "fail"}}


async def test_ready_with_no_checks_is_ok(client: AsyncClient, app: FastAPI) -> None:
    app.state.readiness_checks.clear()
    response = await client.get("/api/v1/health/ready")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "checks": {}}


async def test_ready_reports_each_check(client: AsyncClient, app: FastAPI) -> None:
    async def passing() -> None:
        return None

    async def failing() -> None:
        raise ConnectionError("database down")

    app.state.readiness_checks.clear()
    add_readiness_check(app, "cache", passing)
    add_readiness_check(app, "database", failing)

    response = await client.get("/api/v1/health/ready")
    assert response.status_code == 503
    assert response.json() == {"status": "unavailable", "checks": {"cache": "ok", "database": "fail"}}


async def test_ready_fails_a_check_that_hangs(
    client: AsyncClient, app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(health, "CHECK_TIMEOUT_SECONDS", 0.01)

    async def hangs() -> None:
        await asyncio.sleep(1)

    app.state.readiness_checks.clear()
    add_readiness_check(app, "slow", hangs)
    response = await client.get("/api/v1/health/ready")
    assert response.status_code == 503
    assert response.json()["checks"] == {"slow": "fail"}


async def test_shutdown_closes_the_connection_pool(app: FastAPI, migrated: None) -> None:
    async with app.router.lifespan_context(app):
        await app.state.db.ping()
        assert app.state.db.engine.pool.checkedin() == 1
    assert app.state.db.engine.pool.checkedin() == 0
