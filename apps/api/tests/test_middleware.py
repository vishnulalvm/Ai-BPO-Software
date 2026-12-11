import logging

import pytest
from httpx import ASGITransport, AsyncClient

from opsdesk_api.core.config import Settings
from opsdesk_api.main import create_app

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


@pytest.mark.parametrize("origin", ["tauri://localhost", "http://tauri.localhost"])
async def test_cors_lets_the_desktop_app_in_when_its_address_is_listed(settings: Settings, origin: str) -> None:
    """The desktop app's pages come from the app itself: "tauri://localhost" on macOS, "http://tauri.localhost"
    on Windows. Its requests carry the token and the company in headers, so they are asked for first."""
    listed = settings.model_copy(update={"cors_origins": [*settings.cors_origins, origin]})
    app = create_app(listed)
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as desktop:
            asked = await desktop.options(
                "/api/v1/me",
                headers={
                    "Origin": origin,
                    "Access-Control-Request-Method": "GET",
                    "Access-Control-Request-Headers": "authorization,x-company-id,idempotency-key,last-event-id",
                },
            )
            answered = await desktop.get(LIVE, headers={"Origin": origin})
    finally:
        await app.state.replies.close()
        await app.state.db.dispose()

    assert asked.status_code == 200
    assert asked.headers["access-control-allow-origin"] == origin
    assert "last-event-id" in asked.headers["access-control-allow-headers"]
    assert answered.headers["access-control-allow-origin"] == origin


async def test_cors_keeps_the_desktop_app_out_when_its_address_is_not_listed(client: AsyncClient) -> None:
    response = await client.get(LIVE, headers={"Origin": "tauri://localhost"})
    assert "access-control-allow-origin" not in response.headers
