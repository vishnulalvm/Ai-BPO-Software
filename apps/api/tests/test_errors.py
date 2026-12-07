import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from opsdesk_api.core.errors import PROBLEM_JSON, ConflictError, NotFoundError


@pytest.fixture
def app(app: FastAPI) -> FastAPI:
    """Adds routes that raise each kind of error."""

    @app.get("/boom/not-found")
    async def not_found() -> None:
        raise NotFoundError("Task TSK-1 does not exist", task_id="TSK-1")

    @app.get("/boom/conflict")
    async def conflict() -> None:
        raise ConflictError()

    @app.get("/boom/crash")
    async def crash() -> None:
        raise RuntimeError("secret connection string leaked")

    @app.get("/boom/validate")
    async def validate(limit: int) -> dict[str, int]:
        return {"limit": limit}

    return app


async def test_app_error_becomes_problem_details(client: AsyncClient) -> None:
    response = await client.get("/boom/not-found")
    assert response.status_code == 404
    assert response.headers["content-type"] == PROBLEM_JSON
    body = response.json()
    assert body == {
        "type": "/problems/not-found",
        "title": "Not found",
        "status": 404,
        "detail": "Task TSK-1 does not exist",
        "instance": "/boom/not-found",
        "request_id": response.headers["x-request-id"],
        "task_id": "TSK-1",
    }


async def test_app_error_without_detail(client: AsyncClient) -> None:
    body = (await client.get("/boom/conflict")).json()
    assert body["status"] == 409
    assert "detail" not in body


async def test_validation_error_lists_fields(client: AsyncClient) -> None:
    response = await client.get("/boom/validate", params={"limit": "many"})
    assert response.status_code == 422
    assert response.headers["content-type"] == PROBLEM_JSON
    body = response.json()
    assert body["type"] == "/problems/validation-error"
    assert body["errors"][0]["loc"] == ["query", "limit"]


async def test_unknown_route_is_problem_details(client: AsyncClient) -> None:
    response = await client.get("/api/v1/nope")
    assert response.status_code == 404
    assert response.headers["content-type"] == PROBLEM_JSON
    assert response.json()["type"] == "/problems/not-found"


async def test_wrong_method_keeps_allow_header(client: AsyncClient) -> None:
    response = await client.post("/api/v1/health/live")
    assert response.status_code == 405
    assert response.headers["allow"] == "GET"
    assert response.json()["type"] == "/problems/method-not-allowed"


async def test_unhandled_error_is_generic_500(client: AsyncClient) -> None:
    response = await client.get("/boom/crash")
    assert response.status_code == 500
    assert response.headers["content-type"] == PROBLEM_JSON
    body = response.json()
    assert body["type"] == "/problems/internal-error"
    assert "secret" not in response.text
    assert body["request_id"] == response.headers["x-request-id"]
