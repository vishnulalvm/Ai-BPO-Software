"""Database engine, session factory and the declarative base shared by every model."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from enum import StrEnum
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.pool import NullPool

from .ids import uuid7

# Stable constraint names, so Alembic can address every constraint in upgrades and downgrades.
NAMING_CONVENTION = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_N_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


def utcnow() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    metadata = sa.MetaData(naming_convention=NAMING_CONVENTION)
    type_annotation_map = {  # noqa: RUF012 (SQLAlchemy reads this as a class-level setting)
        datetime: sa.DateTime(timezone=True),
        str: sa.Text,
    }


class IdMixin:
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid7)


class TimestampMixin:
    """Set in Python so the values are on the object after a flush, with a server default for rows inserted by SQL."""

    created_at: Mapped[datetime] = mapped_column(default=utcnow, server_default=sa.func.now())
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow, server_default=sa.func.now())


class TenantMixin:
    """Every tenant-owned row names its company. Row-level security (Phase 04) filters on this column."""

    company_id: Mapped[UUID] = mapped_column(sa.ForeignKey("companies.id", ondelete="CASCADE"))


def enum_column[E: StrEnum](enum: type[E], name: str) -> sa.Enum:
    """A string column limited to the enum's values by a CHECK constraint.

    Not a native Postgres enum: adding a value is then a constraint swap in a migration, not an ``ALTER TYPE``.
    Alembic's autogenerate does not see CHECK changes, so a new value needs a hand-written migration.
    """
    return sa.Enum(
        enum,
        name=name,
        native_enum=False,
        create_constraint=True,
        length=32,
        values_callable=lambda members: [member.value for member in members],
        validate_strings=True,
    )


class Database:
    """Owns the connection pool. One per process, created by the app factory and disposed on shutdown."""

    def __init__(self, url: str, *, pool_size: int = 5, max_overflow: int = 5, pooled: bool = True) -> None:
        if pooled:
            self.engine = create_async_engine(url, pool_size=pool_size, max_overflow=max_overflow, pool_pre_ping=True)
        else:
            self.engine = create_async_engine(url, poolclass=NullPool)
        # expire_on_commit=False: objects stay readable after commit, with no implicit reload (which async forbids).
        self.sessionmaker = async_sessionmaker(self.engine, expire_on_commit=False)

    @asynccontextmanager
    async def session(self) -> AsyncIterator[AsyncSession]:
        """A unit of work: commits when the block finishes, rolls back when it raises."""
        async with self.sessionmaker() as session:
            try:
                yield session
                await session.commit()
            except BaseException:
                await session.rollback()
                raise

    async def ping(self) -> None:
        async with self.engine.connect() as connection:
            await connection.execute(sa.text("SELECT 1"))

    async def dispose(self) -> None:
        await self.engine.dispose()
