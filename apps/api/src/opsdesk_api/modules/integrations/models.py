from datetime import datetime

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
