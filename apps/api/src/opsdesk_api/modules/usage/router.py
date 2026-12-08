from datetime import datetime, time

from fastapi import APIRouter

from opsdesk_api.core.db import utcnow
from opsdesk_api.deps import CompanyContextDep, SessionDep
from opsdesk_api.modules.agents.service import start_of_today
from opsdesk_api.modules.companies.repository import CompanyRepository

from .repository import UsageRepository
from .schemas import AgentUsageOut, UsageOut

router = APIRouter(tags=["usage"])


def month_bounds(timezone: str, now: datetime) -> tuple[datetime, datetime]:
    """The first moment of this month and of the next, where the company is."""
    today = start_of_today(timezone, now)
    start = today.replace(day=1)
    year, month = (start.year + 1, 1) if start.month == 12 else (start.year, start.month + 1)
    return start, datetime.combine(start.date().replace(year=year, month=month), time.min, tzinfo=start.tzinfo)


@router.get("/usage")
async def get_usage(context: CompanyContextDep, session: SessionDep) -> UsageOut:
    """Agent actions and their cost this month, against the monthly limit."""
    companies = CompanyRepository(session)
    company = await companies.get(context.company_id)
    settings = await companies.get_settings(context.company_id)
    start, end = month_bounds(company.timezone if company else "UTC", utcnow())
    by_agent = await UsageRepository(session).by_agent(context.company_id, start=start, end=end)
    return UsageOut(
        period_start=start,
        period_end=end,
        actions_used=sum(row.actions for row in by_agent),
        actions_limit=settings.monthly_action_limit if settings else None,
        cost_minor=sum(row.cost_minor for row in by_agent),
        by_agent=[
            AgentUsageOut(agent_id=row.agent_id, actions=row.actions, cost_minor=row.cost_minor) for row in by_agent
        ],
    )
