from datetime import datetime
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column

from opsdesk_api.core.db import Base, IdMixin, TenantMixin, enum_column
from opsdesk_api.modules.tasks.enums import EventTone

from .enums import ActivityType


class ActivityEvent(IdMixin, TenantMixin, Base):
    """A line in the company-wide activity feed. Append-only."""

    __tablename__ = "activity_events"
    # Newest-first reads scan this index backwards.
    __table_args__ = (sa.Index("ix_activity_events_company_id_at", "company_id", "at"),)

    at: Mapped[datetime]
    type: Mapped[ActivityType] = mapped_column(enum_column(ActivityType, "type"))
    agent_id: Mapped[UUID | None] = mapped_column(sa.ForeignKey("agents.id", ondelete="SET NULL"))
    task_id: Mapped[UUID | None] = mapped_column(sa.ForeignKey("tasks.id", ondelete="SET NULL"))
    message: Mapped[str]
    outcome: Mapped[EventTone] = mapped_column(enum_column(EventTone, "outcome"), default=EventTone.INFO)
