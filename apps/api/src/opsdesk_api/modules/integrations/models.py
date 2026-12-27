from datetime import datetime
from typing import Any
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from opsdesk_api.core.db import Base, IdMixin, TenantMixin, TimestampMixin, enum_column, utcnow

from .enums import IntegrationKind, IntegrationStatus, WriteKind


class Integration(IdMixin, TenantMixin, TimestampMixin, Base):
    """A company's connection to an outside system. Credentials are stored separately (Phase 12)."""

    __tablename__ = "integrations"
    __table_args__ = (sa.Index("ix_integrations_company_id_kind", "company_id", "kind"),)

    kind: Mapped[IntegrationKind] = mapped_column(enum_column(IntegrationKind, "kind"))
    name: Mapped[str]
    description: Mapped[str] = mapped_column(default="")
    status: Mapped[IntegrationStatus] = mapped_column(
        enum_column(IntegrationStatus, "status"), default=IntegrationStatus.NOT_CONNECTED
    )
    account: Mapped[str | None]
    last_sync_at: Mapped[datetime | None]
    note: Mapped[str | None]
    permissions: Mapped[list[str]] = mapped_column(JSONB, default=list)


class TriggerState(IdMixin, TenantMixin, Base):
    """How far the engine has looked for one agent's trigger: one row per agent whose workflow starts when
    something arrives in a connected account. Gone when the agent stops watching, so watching again
    begins from that moment and not from where it once stopped."""

    __tablename__ = "trigger_states"
    __table_args__ = (sa.UniqueConstraint("agent_id"),)

    agent_id: Mapped[UUID] = mapped_column(sa.ForeignKey("agents.id", ondelete="CASCADE"))
    integration_id: Mapped[UUID] = mapped_column(sa.ForeignKey("integrations.id", ondelete="CASCADE"))
    # What the trigger says ("New email arrives"), and where the look stands: for mail the time it has
    # looked up to, for a sheet the number of rows it has seen.
    source: Mapped[str]
    cursor: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    checked_at: Mapped[datetime | None]
    # Why the last look did not work, when it is something a person must change (a filter Gmail refuses).
    problem: Mapped[str | None]
    created_at: Mapped[datetime] = mapped_column(default=utcnow, server_default=sa.func.now())


class TriggerItem(IdMixin, TenantMixin, Base):
    """Something that arrived and was looked at for an agent: an email, a row. It becomes a task once."""

    __tablename__ = "trigger_items"
    __table_args__ = (sa.UniqueConstraint("agent_id", "external_id"),)

    agent_id: Mapped[UUID] = mapped_column(sa.ForeignKey("agents.id", ondelete="CASCADE"))
    # What the provider calls it: a message id, or a sheet and row.
    external_id: Mapped[str]
    # None: it was looked at and started nothing (mail the mailbox sent itself).
    task_id: Mapped[UUID | None] = mapped_column(sa.ForeignKey("tasks.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(default=utcnow, server_default=sa.func.now())


class OutsideWrite(IdMixin, TenantMixin, Base):
    """Something an agent put outside Opsdesk at a step of a task: rows at the end of a sheet, a voucher, a
    file in a shared folder.

    A step that runs again, after a retry or a worker that stopped, finds it here and does not add it a second
    time. A task that is run again finds it here too, and corrects it where it stands instead of putting a
    second one beside it (``runtime/outside.py``). The row then says what is there now: a write that was
    corrected stays one row, and one that was taken back keeps its row with ``gone_at``.
    """

    __tablename__ = "outside_writes"
    __table_args__ = (
        sa.Index(
            "uq_outside_writes_standing",
            "task_id",
            "node_id",
            "key",
            unique=True,
            postgresql_where=sa.text("gone_at IS NULL"),
        ),
    )

    task_id: Mapped[UUID] = mapped_column(sa.ForeignKey("tasks.id", ondelete="CASCADE"))
    node_id: Mapped[str]
    # The round of the task it was written in, or last corrected in (``Task.round``).
    round: Mapped[int] = mapped_column(default=1, server_default="1")
    # Which doing of the step wrote it (``Job.run`` and the attempt). Another doing of the same step in the
    # same round is a retry. None on rows from before this was kept.
    doing: Mapped[str | None]
    # A digest of what was added and where.
    key: Mapped[str]
    # Where it went, in words for the model and the log ("Orders!A14:C15").
    summary: Mapped[str]
    # What it is and where to find it again (``Place`` in ``runtime/outside.py``). None on rows from before
    # this was kept: Opsdesk knows of them and cannot correct them by itself.
    kind: Mapped[WriteKind | None] = mapped_column(enum_column(WriteKind, "kind"))
    place: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(default=utcnow, server_default=sa.func.now())
    # When it was taken back.
    gone_at: Mapped[datetime | None]


class IntegrationCredential(IdMixin, TenantMixin, TimestampMixin, Base):
    """What lets Opsdesk act in a company's connected account: the tokens the provider gave when a person
    of the company signed in there and agreed.

    ``access`` and ``refresh`` are encrypted (``core.secrets.Vault``). No endpoint answers with either, in
    any form, and nothing logs one. A connection has one row; disconnecting deletes it.
    """

    __tablename__ = "integration_credentials"
    __table_args__ = (sa.UniqueConstraint("integration_id"),)

    integration_id: Mapped[UUID] = mapped_column(sa.ForeignKey("integrations.id", ondelete="CASCADE"))
    # Who gave the tokens: "google". The connector says how they are used.
    provider: Mapped[str]
    # What the person agreed to, as the provider names it.
    scopes: Mapped[list[str]] = mapped_column(JSONB, default=list)
    access: Mapped[str]
    # None when the provider gave none: the connection then lasts as long as ``access`` does.
    refresh: Mapped[str | None]
    expires_at: Mapped[datetime | None]
    connected_by: Mapped[UUID | None] = mapped_column(sa.ForeignKey("users.id", ondelete="SET NULL"))
