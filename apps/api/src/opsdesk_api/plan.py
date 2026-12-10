"""Command line: the plan a company is on.

    python -m opsdesk_api.plan                                  every company, its plan and this month's use
    python -m opsdesk_api.plan northstar --actions 2000 --at-limit stop --name Starter
    python -m opsdesk_api.plan northstar --no-limit

A plan is agreed between Opsdesk and the company, so only Opsdesk sets it: no endpoint does. The company
sees the change in its activity feed and its audit log.
"""

import argparse
import asyncio
import sys
from dataclasses import dataclass

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

# Every table, not only the ones named below: a row that is written points at tables this file never names.
import opsdesk_api.models  # noqa: F401
from opsdesk_api.core.config import Settings, get_settings
from opsdesk_api.core.db import Database
from opsdesk_api.modules.activity.enums import ActivityType
from opsdesk_api.modules.activity.service import Journal
from opsdesk_api.modules.companies.enums import AtLimit
from opsdesk_api.modules.companies.models import Company, CompanySettings
from opsdesk_api.modules.identity.context import EngineContext
from opsdesk_api.modules.usage.limits import Standing, amount, standing_of

NO_CHANGE = object()


def words(name: str, limit: int | None, at_limit: AtLimit) -> str:
    """A plan as a sentence names it: "Starter: 2,000 actions a month, agents stop at the limit"."""
    if limit is None:
        return f"{name}: no limit on actions"
    after = "agents stop at the limit" if at_limit is AtLimit.STOP else "agents go on above the limit"
    return f"{name}: {amount(limit)} actions a month, {after}"


@dataclass(frozen=True)
class Change:
    name: str | None = None
    # ``NO_CHANGE``, a number of actions, or None for no limit.
    actions: object = NO_CHANGE
    at_limit: AtLimit | None = None

    @property
    def empty(self) -> bool:
        return self.name is None and self.actions is NO_CHANGE and self.at_limit is None


async def set_plan(session: AsyncSession, slug: str, change: Change) -> Standing | None:
    """Put the company on the plan and say so in its feed. None: there is no company with this short name."""
    company = await session.scalar(sa.select(Company).where(Company.slug == slug))
    settings = (
        await session.scalar(
            sa.select(CompanySettings).where(CompanySettings.company_id == company.id).with_for_update()
        )
        if company
        else None
    )
    if company is None or settings is None:
        return None
    before = words(settings.plan_name, settings.monthly_action_limit, settings.at_limit)
    if change.name is not None:
        settings.plan_name = change.name
    if change.actions is not NO_CHANGE:
        settings.monthly_action_limit = change.actions  # type: ignore[assignment]
    if change.at_limit is not None:
        settings.at_limit = change.at_limit
    after = words(settings.plan_name, settings.monthly_action_limit, settings.at_limit)
    if after != before:
        await session.flush()
        await Journal(session, EngineContext(company_id=company.id, name="Opsdesk")).record(
            ActivityType.SYSTEM,
            f"Opsdesk changed the company's plan to {after}",
            topic="usage.plan",
            entity_id=company.id,
            data={"before": before, "after": after},
        )
    return await standing_of(session, company.id)


async def run(settings: Settings, slug: str | None, change: Change) -> int:
    # The owner connection: no person of the company is behind this.
    db = Database(settings.admin_database_url, pooled=False)
    try:
        async with db.session() as session:
            if slug is None:
                rows = (await session.execute(sa.select(Company.slug, Company.id).order_by(Company.slug))).all()
                for name, company_id in rows:
                    standing = await standing_of(session, company_id)
                    if standing is not None:
                        used = f"{amount(standing.used)} used this month"
                        print(f"{name:<24}{words(standing.plan, standing.limit, standing.at_limit)}; {used}")
                return 0
            standing = await set_plan(session, slug, change)
    finally:
        await db.dispose()
    if standing is None:
        print(f'There is no company with the short name "{slug}". Run the command without a name to list them.')
        return 1
    print(f"{slug} is on {words(standing.plan, standing.limit, standing.at_limit)}.")
    print(f"It has used {amount(standing.used)} actions this month.")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m opsdesk_api.plan", description="Show or set a company's plan.")
    parser.add_argument("company", nargs="?", help="the company's short name (slug). Omit to list every company")
    parser.add_argument("--name", help='what the plan is called, such as "Starter"')
    limit = parser.add_mutually_exclusive_group()
    limit.add_argument("--actions", type=int, metavar="N", help="agent actions included per month")
    limit.add_argument("--no-limit", action="store_true", help="no limit on actions")
    parser.add_argument("--at-limit", choices=[choice.value for choice in AtLimit], help="what agents do at the limit")
    args = parser.parse_args(argv)
    if args.actions is not None and args.actions < 0:
        parser.error("--actions must be 0 or more")
    if args.name is not None and not 1 <= len(args.name.strip()) <= 60:
        parser.error("--name must have 1 to 60 characters")
    change = Change(
        name=args.name.strip() if args.name else None,
        actions=None if args.no_limit else args.actions if args.actions is not None else NO_CHANGE,
        at_limit=AtLimit(args.at_limit) if args.at_limit else None,
    )
    if args.company is None and not change.empty:
        parser.error("name the company whose plan to change")
    return asyncio.run(run(get_settings(), args.company, change))


if __name__ == "__main__":
    sys.exit(main())
