from collections.abc import AsyncIterator

import pytest
import sqlalchemy as sa
from fastapi import FastAPI
from httpx import AsyncClient

from opsdesk_api.core.db import Database
from opsdesk_api.deps import SessionDep
from opsdesk_api.models import Company


@pytest.fixture
async def companies(app: FastAPI, migrated: None) -> AsyncIterator[Database]:
    """Adds two throwaway routes that write through the request session, and cleans up what they commit."""

    @app.post("/companies/{slug}")
    async def create(slug: str, session: SessionDep) -> dict[str, str]:
        session.add(Company(slug=slug, name=slug))
        return {"slug": slug}

    @app.post("/companies/{slug}/fail")
    async def create_then_fail(slug: str, session: SessionDep) -> None:
        session.add(Company(slug=slug, name=slug))
        await session.flush()
        raise RuntimeError("handler failed")

    db: Database = app.state.db
    yield db
    async with db.session() as session:
        await session.execute(sa.delete(Company))


async def slugs(db: Database) -> set[str]:
    async with db.session() as session:
        return set(await session.scalars(sa.select(Company.slug)))


async def test_request_session_commits_when_the_handler_returns(client: AsyncClient, companies: Database) -> None:
    response = await client.post("/companies/kept")
    assert response.status_code == 200
    assert await slugs(companies) == {"kept"}


async def test_request_session_rolls_back_when_the_handler_raises(client: AsyncClient, companies: Database) -> None:
    response = await client.post("/companies/lost/fail")
    assert response.status_code == 500
    assert await slugs(companies) == set()
