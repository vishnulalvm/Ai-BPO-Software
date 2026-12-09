from datetime import datetime
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from opsdesk_api.core.db import Base, IdMixin, TenantMixin, TimestampMixin, enum_column

from .enums import IntegrationKind, IntegrationStatus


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
