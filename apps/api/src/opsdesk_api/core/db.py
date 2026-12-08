"""Database engine, session factory and the declarative base shared by every model."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from enum import StrEnum
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, SessionTransaction, mapped_column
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


class VersionMixin:
    """A counter that goes up with every saved edit. A client sends back the number it read; when the row has
    moved on, the edit is refused (409) and nobody's change is overwritten without being seen."""

    version: Mapped[int] = mapped_column(default=1, server_default="1")


def check_version(row: VersionMixin, expected: int, what: str = "This") -> None:
    """Refuse an edit made from an old copy, then count this one. Lock the row first (``FOR UPDATE``)."""
    from .errors import StaleVersionError  # here to keep this module free of web concerns at import time

    if row.version != expected:
        raise StaleVersionError(what)
    row.version = expected + 1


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


# Row-level security (see migration 0002). The policies read these three settings; an empty value matches no row.
_SET_CONTEXT = sa.text(
    "SELECT set_config('app.user_id', :user_id, true), "
    "set_config('app.user_email', :user_email, true), "
    "set_config('app.company_id', :company_id, true)"
)
_CONTEXT_KEY = "rls_context"


class _Keep:
    """Default for ``set_rls_context`` arguments: leave the value as it is."""


_KEEP = _Keep()


async def set_rls_context(
    session: AsyncSession,
    *,
    user_id: UUID | _Keep | None = _KEEP,
    user_email: str | _Keep | None = _KEEP,
    company_id: UUID | _Keep | None = _KEEP,
) -> None:
    """Tell the database who is asking and for which company, for the rest of this session.

    Pass only what changes; ``None`` clears a value. The values are transaction-local in Postgres (they never
    leak to the next request on a pooled connection) and are set again whenever this session starts a new
    transaction. All three are written every time, so nothing is inherited from an earlier use of the connection.

    ``user_email`` must be a verified address: it makes invitations sent to that address visible.
    """
    context = dict(session.info.get(_CONTEXT_KEY) or {"user_id": "", "user_email": "", "company_id": ""})
    if not isinstance(user_id, _Keep):
        context["user_id"] = str(user_id) if user_id else ""
    if not isinstance(user_email, _Keep):
        context["user_email"] = (user_email or "").lower()
    if not isinstance(company_id, _Keep):
        context["company_id"] = str(company_id) if company_id else ""
    session.info[_CONTEXT_KEY] = context
    await session.execute(_SET_CONTEXT, context)


@sa.event.listens_for(Session, "after_begin")
def _restore_rls_context(session: Session, transaction: SessionTransaction, connection: Connection) -> None:
    context = session.info.get(_CONTEXT_KEY)
    if context is not None:
        connection.execute(_SET_CONTEXT, context)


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

    @asynccontextmanager
    async def acting_for(self, company_id: UUID) -> AsyncIterator[AsyncSession]:
        """A unit of work for code that acts in one company with no person behind it (the worker)."""
        async with self.session() as session:
            await set_rls_context(session, user_id=None, user_email=None, company_id=company_id)
            yield session

    async def ping(self) -> None:
        async with self.engine.connect() as connection:
            await connection.execute(sa.text("SELECT 1"))

    async def dispose(self) -> None:
        await self.engine.dispose()
