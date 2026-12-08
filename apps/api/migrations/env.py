"""Alembic environment: runs migrations through the async engine.

Migrations connect as the owner of the tables, not as the API's restricted role. The URL is, in order:
``config.attributes["database_url"]`` (set by tests), then ``OPSDESK_DATABASE_ADMIN_URL``, then the local
default (local development only), then ``OPSDESK_DATABASE_URL``.
"""

import asyncio

from alembic import context
from sqlalchemy import Connection
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from opsdesk_api.core.config import get_settings
from opsdesk_api.models import Base

config = context.config
target_metadata = Base.metadata


def database_url() -> str:
    override: str | None = config.attributes.get("database_url")
    return override or get_settings().admin_database_url


def run_migrations_offline() -> None:
    """Write SQL to stdout instead of running it: ``alembic upgrade head --sql``."""
    context.configure(url=database_url(), target_metadata=target_metadata, literal_binds=True, compare_type=True)
    with context.begin_transaction():
        context.run_migrations()


def run(connection: Connection) -> None:
    context.configure(connection=connection, target_metadata=target_metadata, compare_type=True)
    with context.begin_transaction():
        context.run_migrations()


async def run_migrations_online() -> None:
    engine = create_async_engine(database_url(), poolclass=NullPool)
    async with engine.connect() as connection:
        await connection.run_sync(run)
    await engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    asyncio.run(run_migrations_online())
