import asyncio

import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from opsdesk_api.core.config import Settings
from opsdesk_api.core.db import Database
from opsdesk_api.models import Base, Company

from .factories import make_company

# The only tables that are not owned by one company. `outbox_position` is one row of counters for the
# event stream, which the API's role can read and cannot write. `gone_tasks` holds the ids of tasks whose
# company was deleted, until the worker has ended their workflows: there is no company left to own them.
GLOBAL_TABLES = {"companies", "users", "outbox_position", "engine_status", "gone_tasks"}


def test_every_tenant_table_has_a_company_id() -> None:
    """Row-level security (Phase 04) filters on company_id, so no tenant table may be without it."""
    missing = [
        name
        for name, table in Base.metadata.tables.items()
        if name not in GLOBAL_TABLES and "company_id" not in table.columns
    ]
    assert missing == []


def test_company_id_always_cascades_from_companies() -> None:
    for name, table in Base.metadata.tables.items():
        if name in GLOBAL_TABLES:
            continue
        (foreign_key,) = table.columns["company_id"].foreign_keys
        assert foreign_key.column.table.name == "companies", name
        assert foreign_key.ondelete == "CASCADE", name
        assert not table.columns["company_id"].nullable, name


def test_timestamps_are_timezone_aware() -> None:
    naive = [
        f"{table.name}.{column.name}"
        for table in Base.metadata.tables.values()
        for column in table.columns
        if isinstance(column.type, sa.DateTime) and not column.type.timezone
    ]
    assert naive == []


async def test_updated_at_moves_on_update(session: AsyncSession) -> None:
    company = await make_company(session)
    created_at, updated_at = company.created_at, company.updated_at
    await asyncio.sleep(0.002)
    company.name = "Renamed"
    await session.flush()
    assert company.updated_at > updated_at
    assert company.created_at == created_at


@pytest.fixture
async def db(migrated: None, settings: Settings) -> Database:
    return Database(settings.admin_database_url, pooled=False)


async def add_then_fail(db: Database) -> None:
    async with db.session() as session:
        session.add(Company(slug="rolled-back", name="Rolled back"))
        await session.flush()
        raise RuntimeError("boom")


async def test_session_commits_on_success_and_rolls_back_on_error(db: Database) -> None:
    try:
        async with db.session() as session:
            session.add(Company(slug="committed", name="Committed"))

        with pytest.raises(RuntimeError, match="boom"):
            await add_then_fail(db)

        async with db.session() as session:
            slugs = set(await session.scalars(sa.select(Company.slug)))
        assert slugs == {"committed"}
    finally:
        async with db.session() as session:
            await session.execute(sa.delete(Company))
        await db.dispose()


async def test_ping_fails_when_the_database_is_unreachable() -> None:
    db = Database("postgresql+asyncpg://localhost:1/nowhere", pooled=False)
    with pytest.raises(OSError):  # noqa: PT011 (the exact subclass depends on the platform)
        await db.ping()
    await db.dispose()
