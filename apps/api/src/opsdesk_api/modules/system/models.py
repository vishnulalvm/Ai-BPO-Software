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
    and an event never describes a change that was rolled back. A relay publishes the rows in id order and
    stamps ``published_at`` (Phase 07).
    """

    __tablename__ = "outbox_events"
    __table_args__ = (sa.Index("ix_outbox_events_unpublished", "id", postgresql_where=sa.text("published_at IS NULL")),)

    topic: Mapped[str] = mapped_column(sa.String(64))  # e.g. "task.updated"
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(default=utcnow, server_default=sa.func.now())
    published_at: Mapped[datetime | None]
