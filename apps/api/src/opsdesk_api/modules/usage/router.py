import csv
import io
from collections.abc import Iterator, Sequence
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import StreamingResponse

from opsdesk_api.core.db import utcnow
from opsdesk_api.core.errors import InvalidError, NotFoundError
from opsdesk_api.deps import CompanyContextDep, SessionDep, require
from opsdesk_api.modules.companies.repository import CompanyRepository
from opsdesk_api.modules.identity.context import CompanyContext
from opsdesk_api.modules.identity.permissions import Permission

from .limits import month_bounds, standing_of, zone_of
from .repository import ModelDay, UsageRepository
from .schemas import AgentUsageOut, ConnectionUsageOut, DayUsageOut, ModelUsageOut, PlanOut, UsageOut

router = APIRouter(tags=["usage"])

Month = Annotated[
    str | None,
    Query(pattern=r"^\d{4}-(0[1-9]|1[0-2])$", description="A month as `2026-12`. Omit for the month that is running."),
]
ManagesBilling = Annotated[CompanyContext, Depends(require(Permission.BILLING_MANAGE))]

# One hundred paise in a rupee, a million micros in a dollar.
MICROS_PER_PAISA = 10_000


def moment_in(month: str | None, timezone: str, now: datetime) -> datetime:
    """A moment inside the month that is asked for, where the company is."""
    if month is None:
        return now
    year, number = map(int, month.split("-"))
    if not 2000 <= year <= 2100:
        raise InvalidError("Choose a month between 2000 and 2100.", field="month")
    return datetime(year, number, 15, tzinfo=zone_of(timezone))


@router.get("/usage")
async def get_usage(request: Request, context: CompanyContextDep, session: SessionDep, month: Month = None) -> UsageOut:
    """What the company's agents did in a month and what it cost: against the plan, per agent, per day, per
    model and per connection."""
    company = await CompanyRepository(session).get(context.company_id)
    if company is None:
        raise NotFoundError("This company does not exist.")
    now = utcnow()
    zone = zone_of(company.timezone).key
    start, end = month_bounds(zone, moment_in(month, zone, now))
    current = start <= now < end
    standing = await standing_of(session, context.company_id, now=now)
    usage = UsageRepository(session)
    by_agent = await usage.by_agent(context.company_id, start=start, end=end)
    months = [f"{first:%Y-%m}" for first in await usage.months(context.company_id, zone)]
    this_month = f"{month_bounds(zone, now)[0]:%Y-%m}"
    rate = request.app.state.settings.ai_usd_inr
    return UsageOut(
        period_start=start,
        period_end=end,
        current=current,
        months=months if this_month in months else [this_month, *months],
        plan=PlanOut(
            name=standing.plan if standing else "Pilot",
            actions_included=standing.limit if standing else None,
            at_limit=standing.at_limit if standing else "continue",
        ),
        actions_used=sum(row.actions for row in by_agent),
        actions_limit=standing.limit if standing else None,
        stopped=bool(standing and standing.stopped and current),
        tokens_in=sum(row.tokens_in for row in by_agent),
        tokens_out=sum(row.tokens_out for row in by_agent),
        cost_minor=sum(row.cost_minor for row in by_agent),
        own_key_cost_minor=await usage.own_key_cost(context.company_id, start=start, end=end),
        by_agent=[
            AgentUsageOut(
                agent_id=row.agent_id,
                actions=row.actions,
                tokens_in=row.tokens_in,
                tokens_out=row.tokens_out,
                cost_minor=row.cost_minor,
            )
            for row in by_agent
        ],
        by_day=[
            DayUsageOut(day=row.day, actions=row.actions, cost_minor=row.cost_minor)
            for row in await usage.by_day(context.company_id, zone, start=start, end=end)
        ],
        by_model=[
            ModelUsageOut(
                provider=row.provider,
                model=row.model,
                key_source=row.key_source,
                calls=row.calls - row.failed,
                failed=row.failed,
                tokens_in=row.tokens_in + row.cache_read + row.cache_write,
                tokens_out=row.tokens_out,
                cost_minor=round(row.cost_micros * rate / MICROS_PER_PAISA),
            )
            for row in await usage.by_model(context.company_id, start=start, end=end)
        ],
        by_connection=[
            ConnectionUsageOut(kind=kind, calls=calls)
            for kind, calls in await usage.by_connection(context.company_id, start=start, end=end)
        ],
    )


HEAD = (
    "day",
    "provider",
    "model",
    "account",
    "calls",
    "failed_tries",
    "input_tokens",
    "cache_read_tokens",
    "cache_write_tokens",
    "output_tokens",
    "cost_usd",
)


def model_lines(days: Sequence[ModelDay]) -> Iterator[str]:
    """The model calls of a month as CSV, a line per day, model and account. The token columns are the
    ones the providers bill by, so the file can be laid beside a provider's own usage export."""
    out = io.StringIO()
    sheet = csv.writer(out)
    sheet.writerow(HEAD)
    for row in days:
        usage = row.usage
        sheet.writerow(
            [
                row.day.isoformat(),
                usage.provider,
                usage.model,
                "Opsdesk" if usage.key_source == "platform" else "own key",
                usage.calls - usage.failed,
                usage.failed,
                usage.tokens_in,
                usage.cache_read,
                usage.cache_write,
                usage.tokens_out,
                f"{usage.cost_micros / 1_000_000:.6f}",
            ]
        )
    yield out.getvalue()


@router.get("/usage/export", response_class=StreamingResponse)
async def export_usage(context: ManagesBilling, session: SessionDep, month: Month = None) -> StreamingResponse:
    """A month's model calls as CSV: per day, model and account, with the tokens as the provider bills them
    and the cost in US dollars at its list price. For checking Opsdesk's count against the provider's."""
    company = await CompanyRepository(session).get(context.company_id)
    if company is None:
        raise NotFoundError("This company does not exist.")
    zone = zone_of(company.timezone).key
    start, end = month_bounds(zone, moment_in(month, zone, utcnow()))
    days = await UsageRepository(session).model_days(context.company_id, zone, start=start, end=end)
    return StreamingResponse(
        model_lines(days),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="opsdesk-model-usage-{start:%Y-%m}.csv"'},
    )
