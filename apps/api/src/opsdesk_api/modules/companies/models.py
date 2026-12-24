from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from opsdesk_api.core.db import Base, IdMixin, TenantMixin, TimestampMixin, VersionMixin, enum_column
from opsdesk_api.modules.agents.enums import ModelProvider

from .enums import AtLimit, BillingMode


class Company(IdMixin, TimestampMixin, VersionMixin, Base):
    """A tenant. Every other tenant-owned table points here through ``company_id``."""

    __tablename__ = "companies"
    __table_args__ = (
        sa.CheckConstraint("slug ~ '^[a-z0-9]+(-[a-z0-9]+)*$'", name="slug_format"),
        sa.CheckConstraint("currency ~ '^[A-Z]{3}$'", name="currency_format"),
    )

    slug: Mapped[str] = mapped_column(unique=True)
    name: Mapped[str]
    industry: Mapped[str] = mapped_column(default="")
    location: Mapped[str] = mapped_column(default="")
    timezone: Mapped[str] = mapped_column(default="Asia/Kolkata")  # IANA name
    currency: Mapped[str] = mapped_column(sa.String(3), default="INR")  # ISO 4217; all money columns use it
    locale: Mapped[str] = mapped_column(default="en-IN")


class Department(IdMixin, TenantMixin, Base):
    __tablename__ = "departments"
    __table_args__ = (sa.UniqueConstraint("company_id", "name"),)

    name: Mapped[str]
    sort_order: Mapped[int] = mapped_column(default=0)


class CompanySettings(TimestampMixin, VersionMixin, Base):
    """One row per company. JSONB values are replaced whole: in-place edits are not tracked."""

    __tablename__ = "company_settings"
    __table_args__ = (sa.CheckConstraint("file_retention_days BETWEEN 30 AND 3650", name="file_retention_range"),)

    company_id: Mapped[UUID] = mapped_column(sa.ForeignKey("companies.id", ondelete="CASCADE"), primary_key=True)
    status_labels: Mapped[dict[str, str]] = mapped_column(JSONB, default=dict)
    notifications: Mapped[dict[str, bool]] = mapped_column(JSONB, default=dict)
    default_provider: Mapped[ModelProvider] = mapped_column(enum_column(ModelProvider, "default_provider"))
    enabled_providers: Mapped[dict[str, bool]] = mapped_column(JSONB, default=dict)
    billing_mode: Mapped[BillingMode] = mapped_column(enum_column(BillingMode, "billing_mode"))
    # The plan Opsdesk agreed with the company. It is set by Opsdesk (``python -m opsdesk_api.plan``), never
    # by the company: its name, the actions it includes per month (NULL: no limit) and what happens when
    # they are used up. A table of plans with prices comes with the payment provider.
    plan_name: Mapped[str] = mapped_column(sa.String(60), default="Pilot", server_default="Pilot")
    monthly_action_limit: Mapped[int | None]
    at_limit: Mapped[AtLimit] = mapped_column(
        enum_column(AtLimit, "at_limit"), default=AtLimit.CONTINUE, server_default=AtLimit.CONTINUE.value
    )
    # Whether agents work as a hierarchy: leads and managers split tasks among those who report to them.
    hierarchy: Mapped[bool] = mapped_column(default=False, server_default=sa.false())
    # Days an attached file is kept after it was uploaded. NULL: until somebody removes it.
    file_retention_days: Mapped[int | None]
