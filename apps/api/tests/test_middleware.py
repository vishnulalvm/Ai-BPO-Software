import logging

import pytest
from httpx import AsyncClient

LIVE = "/api/v1/health/live"


async def test_generates_a_request_id(client: AsyncClient) -> None:
    response = await client.get(LIVE)
    assert len(response.headers["x-request-id"]) == 32


async def test_echoes_a_valid_incoming_request_id(client: AsyncClient) -> None:
    response = await client.get(LIVE, headers={"X-Request-ID": "trace-abc.123"})
    assert response.headers["x-request-id"] == "trace-abc.123"


@pytest.mark.parametrize("bad", ["has spaces", "x" * 129, "<script>"])
async def test_replaces_an_unsafe_incoming_request_id(client: AsyncClient, bad: str) -> None:
    response = await client.get(LIVE, headers={"X-Request-ID": bad})
    assert response.headers["x-request-id"] != bad


async def test_writes_one_access_log_line(client: AsyncClient, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger="opsdesk.request")
    response = await client.get(LIVE)
    # structlog hands the event dict to the stdlib record (wrap_for_formatter).
    access = [r.msg for r in caplog.records if isinstance(r.msg, dict) and r.msg.get("event") == "request"]
    assert len(access) == 1
    assert access[0]["method"] == "GET"
    assert access[0]["path"] == LIVE
    assert access[0]["status"] == 200
    assert access[0]["duration_ms"] >= 0
    assert response.status_code == 200


async def test_cors_preflight_from_the_web_app(client: AsyncClient) -> None:
    response = await client.options(
        LIVE,
        headers={"Origin": "http://localhost:5173", "Access-Control-Request-Method": "GET"},
    )
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "http://localhost:5173"


async def test_cors_rejects_unknown_origin(client: AsyncClient) -> None:
    response = await client.get(LIVE, headers={"Origin": "https://evil.example"})
    assert "access-control-allow-origin" not in response.headers
