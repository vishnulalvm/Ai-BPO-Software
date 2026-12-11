"""Where a company stands in its month: the plan it is on, what it has used, and whether its agents may
go on.

The month is the calendar month where the company is. The count is a sum over ``usage_records``, which has
an index for it: no counter is kept beside the records, so there is nothing that can disagree with them.
"""

from dataclasses import dataclass
from datetime import datetime, time
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from opsdesk_api.core.db import utcnow
from opsdesk_api.modules.activity.enums import ActivityType
from opsdesk_api.modules.activity.service import Journal
from opsdesk_api.modules.companies.enums import AtLimit
from opsdesk_api.modules.companies.models import Company, CompanySettings
from opsdesk_api.modules.identity.context import EngineContext
from opsdesk_api.modules.notifications.service import Notifier
from opsdesk_api.modules.tasks.enums import EventTone

from .models import UsageNotice, UsageRecord

# The shares of a month's actions at which the company is told, once each.
NOTICE_AT = (80, 100)


def zone_of(timezone: str) -> ZoneInfo:
    """The company's time zone. A name that is no zone counts as UTC."""
    try:
        return ZoneInfo(timezone)
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo("UTC")


def month_bounds(timezone: str, now: datetime) -> tuple[datetime, datetime]:
    """The first moment of the month ``now`` is in, and of the next, where the company is."""
    zone = zone_of(timezone)
    here = now.astimezone(zone)
    start = datetime.combine(here.date().replace(day=1), time.min, tzinfo=zone)
    year, month = (start.year + 1, 1) if start.month == 12 else (start.year, start.month + 1)
    return start, datetime.combine(start.date().replace(year=year, month=month), time.min, tzinfo=zone)


@dataclass(frozen=True)
class Standing:
    plan: str
    period_start: datetime
    period_end: datetime
    used: int
    # Actions the plan includes in a month. None: no limit.
    limit: int | None
    at_limit: AtLimit

    @property
    def percent(self) -> int | None:
        """How much of the month's actions is used, rounded down. None: there is no limit."""
        if self.limit is None:
            return None
        return 100 if self.limit == 0 else self.used * 100 // self.limit

    @property
    def stopped(self) -> bool:
        """The month's actions are used up and the plan says agents stop there."""
        return self.limit is not None and self.used >= self.limit and self.at_limit is AtLimit.STOP

    @property
    def again(self) -> str:
        """The day agents work again, as a sentence names it: "1 January"."""
        return f"{self.period_end.day} {self.period_end:%B}"


def amount(number: int) -> str:
    return f"{number:,}"


def stop_reason(standing: Standing) -> str:
    """Why an agent does not start work now. Ends a sentence, as the reasons of ``NoAccess`` do."""
    return (
        f"this month's {amount(standing.limit or 0)} agent actions are used up. Agents work again from "
        f"{standing.again}, or when Opsdesk raises the plan"
    )


async def standing_of(session: AsyncSession, company_id: UUID, *, now: datetime | None = None) -> Standing | None:
    """Where the company stands this month. None: there is no such company."""
    row = (
        await session.execute(
            sa.select(Company.timezone, CompanySettings)
            .join(CompanySettings, CompanySettings.company_id == Company.id)
            .where(Company.id == company_id)
        )
    ).one_or_none()
    if row is None:
        return None
    timezone, settings = row
    start, end = month_bounds(timezone, now or utcnow())
    used = await session.scalar(
        sa.select(sa.func.coalesce(sa.func.sum(UsageRecord.actions), 0)).where(
            UsageRecord.company_id == company_id, UsageRecord.at >= start, UsageRecord.at < end
        )
    )
    return Standing(
        plan=settings.plan_name,
        period_start=start,
        period_end=end,
        used=int(used or 0),
        limit=settings.monthly_action_limit,
        at_limit=settings.at_limit,
    )


def notice(standing: Standing, percent: int) -> str:
    """The line in the activity feed when a share of the month is used."""
    limit = amount(standing.limit or 0)
    if percent < 100:
        return f"{percent}% of this month's agent actions are used: {amount(standing.used)} of {limit}"
    if standing.at_limit is AtLimit.STOP:
        return (
            f"This month's {limit} agent actions are used up. Agents do no more work until {standing.again}, "
            "or until Opsdesk raises the plan"
        )
    return f"This month's {limit} agent actions are used up. Agents go on working, above what the plan includes"


async def tell(session: AsyncSession, company_id: UUID, *, now: datetime | None = None) -> Standing | None:
    """Say so in the company's activity feed when it has just passed a share of its month. Once per share
    and month, however many steps finish together: the notice's row is the lock."""
    standing = await standing_of(session, company_id, now=now)
    if standing is None or standing.percent is None:
        return standing
    passed = [percent for percent in NOTICE_AT if standing.percent >= percent]
    if not passed:
        return standing
    at = now or utcnow()
    new = (
        await session.scalars(
            insert(UsageNotice)
            .values(
                [
                    {"company_id": company_id, "period_start": standing.period_start.date(), "percent": p, "at": at}
                    for p in passed
                ]
            )
            .on_conflict_do_nothing(index_elements=["company_id", "period_start", "percent"])
            .returning(UsageNotice.percent)
        )
    ).all()
    if new:
        # A company that jumps past both at once is told the later one only.
        journal = Journal(session, EngineContext(company_id=company_id, name="Opsdesk"))
        await journal.record(
            ActivityType.SYSTEM,
            notice(standing, max(new)),
            topic="usage.noticed",
            entity_id=company_id,
            outcome=EventTone.WARNING,
            data={"used": standing.used, "limit": standing.limit, "plan": standing.plan, "percent": max(new)},
        )
        # The people who look after the company's settings hear it wherever they are.
        await Notifier(session, company_id).usage(
            f"{notice(standing, max(new))}.",
            month=standing.period_start.date(),
            percent=max(new),
            stopped=max(new) >= 100 and standing.at_limit is AtLimit.STOP,
        )
    return standing
