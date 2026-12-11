"""Sends the emails that are owed. The worker's dispatcher calls ``Postman.send_due`` every few seconds.

::

    notification_deliveries (waiting, due) ──▶ one email per person ──▶ sent | tried again later | failed

- **One email per person at a time.** Everything that waits for a person goes into one email. After an
  email, the next one to that person waits ``gap`` seconds and takes along what happened meanwhile: fifty
  tasks that fail together are one email, not fifty.
- **Tried again.** Before an email is handed to the mail server its rows are given their next time
  (``RETRY_AFTER``), in a transaction of their own. A worker that stops in the middle therefore loses
  nothing: the rows come due again. That also means an email can go out twice when the worker stops right
  after the mail server took it. A second copy of a notification does no harm; a lost one does.
- **Not sent** when the person read it in Opsdesk first, when what it asked for was done meanwhile, when
  the person left the company, when it waited longer than a day, or when this server has no mail server.
  The row says which.

No database connection is held while an email is on its way.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID

import sqlalchemy as sa
import structlog
from sqlalchemy.ext.asyncio import AsyncSession

from opsdesk_api.core.db import Database, utcnow
from opsdesk_api.modules.companies.models import Company
from opsdesk_api.modules.identity.models import Membership, User

from .digest import day_of
from .enums import DeliveryKind, DeliveryStatus
from .letters import Item, Letter, about, home_url, item_for, settings_url, summary
from .mail import Email, Mailer, MailError
from .models import Notification, NotificationDelivery

log = structlog.get_logger("opsdesk.notifications")

# Seconds until the next try, after the first, second, ... try failed. One more try than entries.
RETRY_AFTER = (60, 300, 900, 3600, 3 * 3600)
MAX_AGE = timedelta(hours=24)
BATCH = 50

NO_MAIL_SERVER = "Email is not set up on this server."
READ_FIRST = "It was read in Opsdesk before the email went out."
LEFT = "The person is no longer in this company."
TOO_OLD = "It waited more than a day for the mail server."


@dataclass(frozen=True)
class Parcel:
    """One email on its way, and the rows it settles."""

    email: Email
    deliveries: tuple[UUID, ...]
    attempts: int


class Postman:
    def __init__(self, db: Database, mailer: Mailer | None, *, web_url: str, gap_seconds: float = 300.0) -> None:
        self.db = db
        self.mailer = mailer
        self.web = web_url
        self.gap = timedelta(seconds=gap_seconds)

    async def send_due(self, now: datetime | None = None) -> int:
        """Send what is due. Returns how many emails went out."""
        now = now or utcnow()
        async with self.db.session() as session:
            people = (
                await session.execute(
                    sa.text("SELECT * FROM due_notification_people(:at, :batch)"), {"at": now, "batch": BATCH}
                )
            ).all()
        sent = 0
        for row in people:
            company_id, user_id = UUID(str(row.company_id)), UUID(str(row.user_id))
            async with self.db.acting_for(company_id) as session:
                parcels = await self._pack(session, company_id, user_id, now)
            for parcel in parcels:
                sent += await self._hand_over(company_id, parcel)
        return sent

    async def _pack(self, session: AsyncSession, company_id: UUID, user_id: UUID, now: datetime) -> list[Parcel]:
        """The emails to send this person now. Rows that will not be sent are closed here with the reason."""
        rows = list(
            (
                await session.scalars(
                    sa.select(NotificationDelivery)
                    .where(
                        NotificationDelivery.company_id == company_id,
                        NotificationDelivery.user_id == user_id,
                        NotificationDelivery.status == DeliveryStatus.WAITING,
                        NotificationDelivery.due_at <= now,
                    )
                    .order_by(NotificationDelivery.created_at, NotificationDelivery.id)
                    .with_for_update(skip_locked=True)
                )
            ).all()
        )
        if not rows:
            return []

        def drop(delivery: NotificationDelivery, why: str) -> None:
            delivery.status, delivery.problem = DeliveryStatus.DROPPED, why

        if self.mailer is None:
            for delivery in rows:
                drop(delivery, NO_MAIL_SERVER)
            return []
        member = (
            await session.execute(
                sa.select(User, Company.name)
                .join(Membership, Membership.user_id == User.id)
                .join(Company, Company.id == Membership.company_id)
                .where(Membership.company_id == company_id, Membership.user_id == user_id)
            )
        ).one_or_none()
        if member is None:
            for delivery in rows:
                drop(delivery, LEFT)
            return []
        user, company = member
        about_ids = [delivery.notification_id for delivery in rows if delivery.notification_id is not None]
        notifications = {
            notification.id: notification
            for notification in (
                await session.scalars(
                    sa.select(Notification).where(Notification.company_id == company_id, Notification.id.in_(about_ids))
                )
            ).all()
        }
        news: list[tuple[NotificationDelivery, Notification]] = []
        digests: list[NotificationDelivery] = []
        for delivery in rows:
            if now - delivery.created_at > MAX_AGE:
                drop(delivery, TOO_OLD)
            elif delivery.kind is DeliveryKind.DIGEST:
                digests.append(delivery)
            else:
                notification = notifications.get(delivery.notification_id) if delivery.notification_id else None
                if notification is None or notification.read_at is not None:
                    drop(delivery, READ_FIRST)
                else:
                    news.append((delivery, notification))

        if news and self.gap:
            last = await session.scalar(
                sa.select(sa.func.max(NotificationDelivery.sent_at)).where(
                    NotificationDelivery.company_id == company_id,
                    NotificationDelivery.user_id == user_id,
                    NotificationDelivery.kind == DeliveryKind.NOTIFICATION,
                    NotificationDelivery.status == DeliveryStatus.SENT,
                )
            )
            if last is not None and now - last < self.gap:
                # Too soon after the last email: these go together when the gap is over.
                for delivery, _ in news:
                    delivery.due_at = last + self.gap
                news = []

        preferences = settings_url(self.web, company_id, "notifications")
        name = user.name or user.email
        parcels: list[Parcel] = []

        def parcel(letter: Letter, deliveries: list[NotificationDelivery]) -> None:
            for delivery in deliveries:
                # The lease: when this try does not come back, the row is due again then.
                delivery.attempts += 1
                delivery.due_at = now + timedelta(seconds=RETRY_AFTER[min(delivery.attempts, len(RETRY_AFTER)) - 1])
            parcels.append(
                Parcel(
                    Email(name, user.email, letter.subject, letter.text, letter.html, preferences),
                    tuple(delivery.id for delivery in deliveries),
                    max(delivery.attempts for delivery in deliveries),
                )
            )

        if news:
            items: list[Item] = [
                item_for(
                    notification.kind,
                    notification.title,
                    notification.body,
                    web=self.web,
                    company_id=company_id,
                    task_id=notification.task_id,
                )
                for _, notification in news
            ]
            parcel(about(items, to=name, company=company, preferences_url=preferences), [d for d, _ in news])
        for delivery in digests:
            day = day_of(delivery.payload or {}, web=self.web, company_id=company_id)
            board = home_url(self.web, company_id)
            parcel(summary(day, to=name, company=company, board=board, preferences_url=preferences), [delivery])
        return parcels

    async def _hand_over(self, company_id: UUID, parcel: Parcel) -> int:
        """Send one email and write down how it went. Returns 1 when it went out."""
        assert self.mailer is not None
        problem: MailError | None = None
        try:
            await self.mailer.send(parcel.email)
        except MailError as error:
            problem = error
        except Exception as error:  # a fault in composing or sending must not stop the other emails
            log.exception("notification_email_error", company_id=str(company_id))
            problem = MailError(f"Opsdesk could not write the email ({type(error).__name__}).")
        given_up = problem is not None and (problem.final or parcel.attempts > len(RETRY_AFTER))
        async with self.db.acting_for(company_id) as session:
            values: dict[str, object]
            if problem is None:
                values = {
                    "status": DeliveryStatus.SENT,
                    "sent_at": utcnow(),
                    "address": parcel.email.to_address,
                    "problem": None,
                }
            else:
                values = {"problem": str(problem)}
                if given_up:
                    values["status"] = DeliveryStatus.FAILED
            await session.execute(
                sa.update(NotificationDelivery)
                .where(
                    NotificationDelivery.company_id == company_id,
                    NotificationDelivery.id.in_(parcel.deliveries),
                    NotificationDelivery.status == DeliveryStatus.WAITING,
                )
                .values(**values)
            )
        if problem is None:
            log.info("notification_email_sent", company_id=str(company_id), about=len(parcel.deliveries))
            return 1
        log.warning(
            "notification_email_failed",
            company_id=str(company_id),
            problem=str(problem),
            attempts=parcel.attempts,
            given_up=given_up,
        )
        return 0
