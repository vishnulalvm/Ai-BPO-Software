"""Tables that serve the API itself, not one business domain."""

from datetime import datetime
from typing import Any
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from opsdesk_api.core.db import Base, IdMixin, TenantMixin, utcnow


class IdempotencyKey(IdMixin, TenantMixin, Base):
    """A write that a client may send twice (a retry after a lost reply) and that must happen once.

    The row is written in the same transaction as the work. A second request with the same key gets the
    stored reply. Rows are deleted after 24 hours.
    """

    __tablename__ = "idempotency_keys"
    __table_args__ = (
        sa.UniqueConstraint("company_id", "user_id", "key"),
        sa.Index("ix_idempotency_keys_company_id_created_at", "company_id", "created_at"),
    )

    user_id: Mapped[UUID] = mapped_column(sa.ForeignKey("users.id", ondelete="CASCADE"))
    key: Mapped[str] = mapped_column(sa.String(255))
    # SHA-256 of the method, path and body: the same key with a different request is a client bug.
    request_hash: Mapped[str] = mapped_column(sa.String(64))
    status_code: Mapped[int | None] = mapped_column(sa.SmallInteger)
    response: Mapped[Any | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(default=utcnow, server_default=sa.func.now())


class OutboxEvent(IdMixin, TenantMixin, Base):
    """Something that happened, to be told to other parts of the system (live updates, the workflow engine).

    Written in the same transaction as the change it describes, so a change is never saved without its event
    and an event never describes a change that was rolled back.

    A committed row has no ``seq`` at first. The database function ``publish_outbox`` (migration 0005) numbers
    committed rows, one caller at a time, so numbers become visible in order: a reader that has seen
    number N will never later find a smaller one. Ids and timestamps cannot promise that, because
    transactions commit in any order. Streams read "everything after N" (see ``live.py``).
    """

    __tablename__ = "outbox_events"
    __table_args__ = (
        sa.Index("ix_outbox_events_unnumbered", "created_at", "id", postgresql_where=sa.text("seq IS NULL")),
        sa.Index(
            "ix_outbox_events_company_id_seq",
            "company_id",
            "seq",
            unique=True,
            postgresql_where=sa.text("seq IS NOT NULL"),
        ),
        sa.Index("ix_outbox_events_published_at", "published_at"),
    )

    # When set, only this person is told (their own chats). Everyone in the company otherwise.
    user_id: Mapped[UUID | None] = mapped_column(sa.ForeignKey("users.id", ondelete="CASCADE"))
    topic: Mapped[str] = mapped_column(sa.String(64))  # e.g. "task.updated"
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(default=utcnow, server_default=sa.func.now())
    seq: Mapped[int | None] = mapped_column(sa.BigInteger)
    published_at: Mapped[datetime | None]  # when it was numbered; rows are deleted a day later


class EngineStatus(Base):
    """One row: when a workflow worker last said it was alive. The API reads it to tell people when nothing
    is running their tasks."""

    __tablename__ = "engine_status"
    __table_args__ = (sa.CheckConstraint("id = 1", name="single_row"),)

    id: Mapped[int] = mapped_column(sa.SmallInteger, primary_key=True, default=1)
    seen_at: Mapped[datetime | None]


class OutboxPosition(Base):
    """One row: how far the numbering has come, and up to which number old events have been deleted.

    Only ``publish_outbox`` and ``trim_outbox`` write it. The API's role may read it.
    """

    __tablename__ = "outbox_position"
    __table_args__ = (sa.CheckConstraint("id = 1", name="single_row"),)

    id: Mapped[int] = mapped_column(sa.SmallInteger, primary_key=True, default=1)
    last_seq: Mapped[int] = mapped_column(sa.BigInteger, default=0, server_default="0")
    trimmed_seq: Mapped[int] = mapped_column(sa.BigInteger, default=0, server_default="0")
