import pytest
import sqlalchemy as sa
from fastapi import FastAPI
from httpx import AsyncClient

from opsdesk_api.core.db import Database
from opsdesk_api.deps import SessionDep
from opsdesk_api.models import User

pytestmark = pytest.mark.usefixtures("clean_database")


@pytest.fixture
async def routes(app: FastAPI, admin_db: Database) -> Database:
    """Adds two throwaway routes that write through the request session."""

    @app.post("/users/{name}")
    async def create(name: str, session: SessionDep) -> dict[str, str]:
        session.add(User(email=f"{name}@example.com", name=name))
        return {"name": name}

    @app.post("/users/{name}/fail")
    async def create_then_fail(name: str, session: SessionDep) -> None:
        session.add(User(email=f"{name}@example.com", name=name))
        await session.flush()
        raise RuntimeError("handler failed")

    return admin_db


async def names(db: Database) -> set[str]:
    async with db.session() as session:
        return set(await session.scalars(sa.select(User.name)))


async def test_request_session_commits_when_the_handler_returns(client: AsyncClient, routes: Database) -> None:
    response = await client.post("/users/kept")
    assert response.status_code == 200
    assert await names(routes) == {"kept"}


async def test_request_session_rolls_back_when_the_handler_raises(client: AsyncClient, routes: Database) -> None:
    response = await client.post("/users/lost/fail")
    assert response.status_code == 500
    assert await names(routes) == set()
