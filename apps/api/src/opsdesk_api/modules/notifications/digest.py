"""The day's summary: once a day, from the hour the server names, each company's people who asked for it
get one email about what the agents finished, what failed and what waits for a person.

The worker's dispatcher calls ``Digests.run`` every few minutes. ``notification_digests`` has one row per
company and day, which is what makes two workers send one summary. A day on which nothing happened and
nothing waits sends nothing. A worker that was not running at the hour sends it late, the same day; a day
that was missed altogether is not made up for.
"""

from datetime import date, datetime, time
from typing import Any
from uuid import UUID

import sqlalchemy as sa
import structlog
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from opsdesk_api.core.db import Database, utcnow
from opsdesk_api.modules.integrations.enums import IntegrationStatus
from opsdesk_api.modules.integrations.models import Integration
from opsdesk_api.modules.tasks.enums import TaskStatus
from opsdesk_api.modules.tasks.models import Task
from opsdesk_api.modules.usage.limits import zone_of

from .enums import Channel, DeliveryKind, Group
from .letters import Day, Listed, board_url
from .models import NotificationDelivery, NotificationDigest
from .routing import wants
from .service import Notifier

log = structlog.get_logger("opsdesk.notifications")

# How many tasks a summary names under each heading. The counts beside them are of all.
NAMED = 5


def listed(tasks: list[Task]) -> list[dict[str, str]]:
    return [{"id": str(task.id), "ref": task.ref, "title": task.title} for task in tasks]


async def gather(session: AsyncSession, company_id: UUID, day: date, start: datetime, now: datetime) -> dict[str, Any]:
    """The company's day so far, as the delivery keeps it: counts, and the first few tasks by name."""

    def of_today(status: TaskStatus) -> list[Any]:
        return [Task.company_id == company_id, Task.status == status, Task.finished_at >= start, Task.finished_at < now]

    finished = await session.scalar(sa.select(sa.func.count()).select_from(Task).where(*of_today(TaskStatus.COMPLETED)))
    failed = await session.scalar(sa.select(sa.func.count()).select_from(Task).where(*of_today(TaskStatus.FAILED)))
    failed_tasks = (
        await session.scalars(
            sa.select(Task).where(*of_today(TaskStatus.FAILED)).order_by(Task.finished_at.desc(), Task.id).limit(NAMED)
        )
    ).all()
    # A request waits until someone decides it, whatever day it was made on.
    waits = [Task.company_id == company_id, Task.status == TaskStatus.WAITING_APPROVAL]
    waiting = await session.scalar(sa.select(sa.func.count()).select_from(Task).where(*waits))
    waiting_tasks = (
        await session.scalars(sa.select(Task).where(*waits).order_by(Task.updated_at, Task.id).limit(NAMED))
    ).all()
    connections = (
        await session.scalars(
            sa.select(Integration.name)
            .where(Integration.company_id == company_id, Integration.status == IntegrationStatus.ATTENTION)
            .order_by(Integration.name)
        )
    ).all()
    return {
        "day": day.isoformat(),
        "finished": int(finished or 0),
        "failed": int(failed or 0),
        "waiting": int(waiting or 0),
        "failedTasks": listed(list(failed_tasks)),
        "waitingTasks": listed(list(waiting_tasks)),
        "connections": list(connections),
    }


def day_of(payload: dict[str, Any], *, web: str, company_id: UUID) -> Day:
    """A summary as its email shows it: every task with the address that opens it."""

    def tasks(rows: list[dict[str, str]]) -> list[Listed]:
        return [Listed(row["ref"], row["title"], board_url(web, company_id, UUID(row["id"]))) for row in rows]

    return Day(
        day=date.fromisoformat(payload["day"]),
        finished=int(payload.get("finished", 0)),
        failed=int(payload.get("failed", 0)),
        waiting=int(payload.get("waiting", 0)),
        failed_tasks=tasks(payload.get("failedTasks") or []),
        waiting_tasks=tasks(payload.get("waitingTasks") or []),
        connections=[str(name) for name in payload.get("connections") or []],
    )


class Digests:
    def __init__(self, db: Database, *, hour: int = 18) -> None:
        self.db = db
        self.hour = hour

    async def run(self, now: datetime | None = None) -> int:
        """Make the summary of every company whose hour has come and that has none for today. Returns how
        many emails are now owed."""
        now = now or utcnow()
        async with self.db.session() as session:
            clocks = (await session.execute(sa.text("SELECT * FROM digest_clocks()"))).all()
        owed = 0
        for clock in clocks:
            zone = zone_of(clock.timezone)
            here = now.astimezone(zone)
            if here.hour < self.hour or (clock.last_day is not None and clock.last_day >= here.date()):
                continue
            start = datetime.combine(here.date(), time.min, tzinfo=zone)
            owed += await self._make(UUID(str(clock.company_id)), here.date(), start, now)
        return owed

    async def _make(self, company_id: UUID, day: date, start: datetime, now: datetime) -> int:
        async with self.db.acting_for(company_id) as session:
            mine = await session.scalar(
                insert(NotificationDigest)
                .values(company_id=company_id, day=day)
                .on_conflict_do_nothing(index_elements=["company_id", "day"])
                .returning(NotificationDigest.id)
            )
            if mine is None:
                return 0  # another worker made it
            notifier = Notifier(session, company_id)
            people = await notifier.people()
            defaults = await notifier.defaults()
            chosen = await notifier.choices([person.user_id for person in people])
            readers = [
                person
                for person in people
                if wants(Group.DAILY_DIGEST, Channel.EMAIL, chosen[person.user_id], defaults)
            ]
            if not readers:
                return 0
            payload = await gather(session, company_id, day, start, now)
            if day_of(payload, web="", company_id=company_id).empty:
                return 0
            session.add_all(
                NotificationDelivery(
                    company_id=company_id, user_id=person.user_id, kind=DeliveryKind.DIGEST, payload=payload, due_at=now
                )
                for person in readers
            )
            await session.execute(
                sa.update(NotificationDigest).where(NotificationDigest.id == mine).values(people=len(readers))
            )
            log.info("digest_made", company_id=str(company_id), day=day.isoformat(), people=len(readers))
            return len(readers)
