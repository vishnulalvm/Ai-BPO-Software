from datetime import date, datetime
from typing import Any
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from opsdesk_api.core.db import Base, IdMixin, TenantMixin, enum_column, utcnow
from opsdesk_api.modules.tasks.enums import EventTone

from .enums import Channel, DeliveryKind, DeliveryStatus, Group, NotificationKind


class Notification(IdMixin, TenantMixin, Base):
    """Something one person in a company is told. Private to that person: every read names the user.

    Written in the transaction of what it is about (``Notifier``), so a request that was rolled back tells
    nobody. ``key`` makes one happening one row per person, however often the engine does the step.
    """

    __tablename__ = "notifications"
    __table_args__ = (
        sa.UniqueConstraint("company_id", "user_id", "key"),
        sa.Index("ix_notifications_company_id_user_id_created_at", "company_id", "user_id", "created_at"),
    )

    user_id: Mapped[UUID] = mapped_column(sa.ForeignKey("users.id", ondelete="CASCADE"), index=True)
    kind: Mapped[NotificationKind] = mapped_column(enum_column(NotificationKind, "kind"))
    tone: Mapped[EventTone] = mapped_column(enum_column(EventTone, "tone"), default=EventTone.INFO)
    title: Mapped[str]
    body: Mapped[str | None]
    # What it is about, so the bell and the email can lead there.
    task_id: Mapped[UUID | None] = mapped_column(sa.ForeignKey("tasks.id", ondelete="CASCADE"), index=True)
    approval_id: Mapped[UUID | None] = mapped_column(sa.ForeignKey("approvals.id", ondelete="CASCADE"), index=True)
    integration_id: Mapped[UUID | None] = mapped_column(sa.ForeignKey("integrations.id", ondelete="SET NULL"))
    key: Mapped[str | None]
    # False: the person switched this kind off in Opsdesk and gets it by email only. Not listed in the bell.
    in_app: Mapped[bool] = mapped_column(default=True, server_default=sa.true())
    created_at: Mapped[datetime] = mapped_column(default=utcnow, server_default=sa.func.now())
    # When the person read it, or when what it asked for was done by someone (a request that was decided).
    read_at: Mapped[datetime | None]


class NotificationPreference(IdMixin, TenantMixin, Base):
    """One person's choice for one kind of news and one way of getting it. No row: the company's default."""

    __tablename__ = "notification_preferences"
    __table_args__ = (sa.UniqueConstraint("company_id", "user_id", "topic", "channel"),)

    user_id: Mapped[UUID] = mapped_column(sa.ForeignKey("users.id", ondelete="CASCADE"), index=True)
    # A ``Group``. ("group" is a word of SQL.)
    topic: Mapped[Group] = mapped_column(enum_column(Group, "topic"))
    channel: Mapped[Channel] = mapped_column(enum_column(Channel, "channel"))
    enabled: Mapped[bool]
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow, server_default=sa.func.now())


class NotificationDelivery(IdMixin, TenantMixin, Base):
    """An email that is owed to one person: about one notification, or the day's summary.

    The worker's ``Postman`` sends what is due. A try that fails is made again later (``due_at``), a few
    times; then the row says ``failed`` and why.
    """

    __tablename__ = "notification_deliveries"
    __table_args__ = (
        # What the postman looks for: rows that wait and are due.
        sa.Index(
            "ix_notification_deliveries_due_at_waiting",
            "due_at",
            postgresql_where=sa.text("status = 'waiting'"),
        ),
        sa.Index("ix_notification_deliveries_company_id_user_id_sent_at", "company_id", "user_id", "sent_at"),
        sa.CheckConstraint("attempts >= 0", name="attempts_not_negative"),
    )

    user_id: Mapped[UUID] = mapped_column(sa.ForeignKey("users.id", ondelete="CASCADE"), index=True)
    kind: Mapped[DeliveryKind] = mapped_column(
        enum_column(DeliveryKind, "kind"), default=DeliveryKind.NOTIFICATION, server_default="notification"
    )
    notification_id: Mapped[UUID | None] = mapped_column(
        sa.ForeignKey("notifications.id", ondelete="CASCADE"), index=True
    )
    # A summary's numbers and lists, as they were when it was made (``digest.Summary``).
    payload: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    channel: Mapped[Channel] = mapped_column(
        enum_column(Channel, "channel"), default=Channel.EMAIL, server_default="email"
    )
    status: Mapped[DeliveryStatus] = mapped_column(
        enum_column(DeliveryStatus, "status"), default=DeliveryStatus.WAITING, server_default="waiting"
    )
    attempts: Mapped[int] = mapped_column(default=0, server_default="0")
    due_at: Mapped[datetime] = mapped_column(default=utcnow, server_default=sa.func.now())
    created_at: Mapped[datetime] = mapped_column(default=utcnow, server_default=sa.func.now())
    sent_at: Mapped[datetime | None]
    # Where it went. Kept with the row: the person may change their address later.
    address: Mapped[str | None]
    # Why the last try failed, or why it was never sent. A sentence, never a provider's whole answer.
    problem: Mapped[str | None]


class NotificationDigest(IdMixin, TenantMixin, Base):
    """That a company's summary of one day was made. One row per day, so two workers make it once."""

    __tablename__ = "notification_digests"
    __table_args__ = (sa.UniqueConstraint("company_id", "day"),)

    # The day where the company is.
    day: Mapped[date]
    # How many people it was sent to. 0: nothing happened that day, or nobody asked for it.
    people: Mapped[int] = mapped_column(default=0, server_default="0")
    created_at: Mapped[datetime] = mapped_column(default=utcnow, server_default=sa.func.now())
