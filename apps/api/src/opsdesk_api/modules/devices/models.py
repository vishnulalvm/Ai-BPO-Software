from datetime import datetime
from typing import Any
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from opsdesk_api.core.db import Base, IdMixin, TenantMixin, enum_column, utcnow

from .enums import CommandStatus


class Device(IdMixin, TenantMixin, Base):
    """The company's office computer: the one that runs Opsdesk Connector next to Tally and the shared
    folders. A company has one.

    It proves who it is with a token it was given when it was paired. Only the token's digest is kept, so
    nothing read from this table can act as the computer.
    """

    __tablename__ = "devices"
    __table_args__ = (sa.UniqueConstraint("company_id"), sa.UniqueConstraint("token_hash"))

    # What the computer calls itself.
    name: Mapped[str]
    token_hash: Mapped[str]
    paired_by: Mapped[UUID | None] = mapped_column(sa.ForeignKey("users.id", ondelete="SET NULL"))
    paired_at: Mapped[datetime] = mapped_column(default=utcnow, server_default=sa.func.now())
    # When it last asked for work. It asks all the time, so a while without is "offline".
    last_seen_at: Mapped[datetime | None]
    version: Mapped[str | None]
    platform: Mapped[str | None]
    # What it last said about itself: whether Tally answers and which company is open, and its folders.
    health: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    # Whether the integrations were last written as "the computer is not reachable".
    silent: Mapped[bool] = mapped_column(default=False, server_default=sa.false())


class PairingCode(IdMixin, TenantMixin, Base):
    """A code a person reads off the Integrations screen and types into the office computer. Good once,
    for a few minutes. Only its digest is kept."""

    __tablename__ = "pairing_codes"
    __table_args__ = (sa.UniqueConstraint("code_hash"),)

    code_hash: Mapped[str]
    created_by: Mapped[UUID] = mapped_column(sa.ForeignKey("users.id", ondelete="CASCADE"))
    expires_at: Mapped[datetime]
    created_at: Mapped[datetime] = mapped_column(default=utcnow, server_default=sa.func.now())


class DeviceCommand(IdMixin, TenantMixin, Base):
    """Something the office computer is asked to do: look up ledgers in Tally, post a voucher, save a file.

    The computer collects its commands (it calls out; nothing calls in) and sends each answer back.
    ``key`` makes one piece of work one command: asking again with the same key finds this row, and the
    computer keeps its own record by the same key, so a voucher is posted once whatever is repeated.
    """

    __tablename__ = "device_commands"
    __table_args__ = (
        sa.UniqueConstraint("device_id", "key"),
        sa.Index("ix_device_commands_device_id_status", "device_id", "status"),
    )

    device_id: Mapped[UUID] = mapped_column(sa.ForeignKey("devices.id", ondelete="CASCADE"))
    # Which part of the connector does it: "tally" or "folders".
    adapter: Mapped[str]
    command: Mapped[str]
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    key: Mapped[str]
    status: Mapped[CommandStatus] = mapped_column(enum_column(CommandStatus, "status"), default=CommandStatus.WAITING)
    result: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    # Why it failed, in the computer's words (or Tally's): content, not a sentence of Opsdesk's.
    error: Mapped[str | None]
    created_at: Mapped[datetime] = mapped_column(default=utcnow, server_default=sa.func.now())
    sent_at: Mapped[datetime | None]
    finished_at: Mapped[datetime | None]
