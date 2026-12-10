from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy import func, select

from opsdesk_api.core.repository import Repository
from opsdesk_api.modules.ai.enums import CallStatus
from opsdesk_api.modules.ai.models import ModelCall

from .models import UsageRecord


@dataclass(frozen=True)
class AgentUsage:
    agent_id: UUID | None  # None: usage not tied to an agent
    actions: int
    tokens_in: int
    tokens_out: int
    cost_minor: int


@dataclass(frozen=True)
class DayUsage:
    day: date
    actions: int
    cost_minor: int


@dataclass(frozen=True)
class ModelUsage:
    """What one model did on one account. Tokens are as the provider bills them."""

    provider: str
    model: str
    key_source: str
    calls: int
    failed: int
    tokens_in: int
    cache_read: int
    cache_write: int
    tokens_out: int
    cost_micros: int


@dataclass(frozen=True)
class ModelDay:
    day: date
    usage: ModelUsage


def _sum(column: Any) -> sa.ColumnElement[int]:
    return func.coalesce(func.sum(column), 0)


class UsageRepository(Repository):
    """Sums over a period ``start <= at < end``. Nothing here is kept beside the records it adds up."""

    def _in(self, company_id: UUID, start: datetime, end: datetime) -> sa.ColumnElement[bool]:
        return sa.and_(UsageRecord.company_id == company_id, UsageRecord.at >= start, UsageRecord.at < end)

    async def by_agent(self, company_id: UUID, *, start: datetime, end: datetime) -> list[AgentUsage]:
        """Per agent, busiest first."""
        actions = _sum(UsageRecord.actions)
        query = (
            select(
                UsageRecord.agent_id,
                actions,
                _sum(UsageRecord.tokens_in),
                _sum(UsageRecord.tokens_out),
                _sum(UsageRecord.cost_minor),
            )
            .where(self._in(company_id, start, end))
            .group_by(UsageRecord.agent_id)
            .order_by(actions.desc(), UsageRecord.agent_id)
        )
        return [
            AgentUsage(agent_id, int(a), int(tokens_in), int(tokens_out), int(cost))
            for agent_id, a, tokens_in, tokens_out, cost in (await self.session.execute(query)).all()
        ]

    async def by_day(self, company_id: UUID, timezone: str, *, start: datetime, end: datetime) -> list[DayUsage]:
        """Per day where the company is, oldest first. Days without usage are not in it."""
        day = func.date(func.timezone(timezone, UsageRecord.at))
        query = (
            select(day, _sum(UsageRecord.actions), _sum(UsageRecord.cost_minor))
            .where(self._in(company_id, start, end))
            .group_by(day)
            .order_by(day)
        )
        return [DayUsage(d, int(a), int(c)) for d, a, c in (await self.session.execute(query)).all()]

    async def own_key_cost(self, company_id: UUID, *, start: datetime, end: datetime) -> int:
        """The part of the cost that the company pays its providers itself, in paise."""
        query = select(_sum(UsageRecord.cost_minor)).where(
            self._in(company_id, start, end), UsageRecord.key_source == "company"
        )
        return int(await self.session.scalar(query) or 0)

    async def by_connection(self, company_id: UUID, *, start: datetime, end: datetime) -> list[tuple[str, int]]:
        """How often agents reached out through each kind of connection, most used first."""
        used = func.jsonb_each_text(UsageRecord.tool_calls).table_valued("key", "value")
        calls = func.sum(sa.cast(used.c.value, sa.BigInteger))
        query = (
            select(used.c.key, calls)
            # A function in a join reads the row beside it: one line per connection the record names.
            .select_from(UsageRecord)
            .join(used, sa.true())
            .where(self._in(company_id, start, end))
            .group_by(used.c.key)
            .order_by(calls.desc(), used.c.key)
        )
        return [(str(kind), int(count)) for kind, count in (await self.session.execute(query)).all()]

    async def months(self, company_id: UUID, timezone: str, *, at_most: int = 24) -> list[date]:
        """The first day of every month that has usage, newest first."""
        month = func.date(func.date_trunc("month", func.timezone(timezone, UsageRecord.at)))
        query = (
            select(month).where(UsageRecord.company_id == company_id).group_by(month).order_by(month.desc())
        ).limit(at_most)
        return list((await self.session.scalars(query)).all())

    def _models(self, company_id: UUID, start: datetime, end: datetime, *by: Any) -> sa.Select[Any]:
        failed = func.count().filter(ModelCall.status == CallStatus.ERROR)
        return (
            select(
                *by,
                ModelCall.provider,
                ModelCall.model,
                ModelCall.key_source,
                func.count(),
                failed,
                _sum(ModelCall.tokens_in),
                _sum(ModelCall.cache_read),
                _sum(ModelCall.cache_write),
                _sum(ModelCall.tokens_out),
                _sum(ModelCall.cost_micros),
            )
            .where(ModelCall.company_id == company_id, ModelCall.at >= start, ModelCall.at < end)
            .group_by(*by, ModelCall.provider, ModelCall.model, ModelCall.key_source)
        )

    @staticmethod
    def _model(row: Sequence[Any]) -> ModelUsage:
        provider, model, source, calls, failed, tokens_in, cache_read, cache_write, tokens_out, cost = row
        return ModelUsage(
            provider=str(getattr(provider, "value", provider)),
            model=str(model),
            key_source=str(getattr(source, "value", source)),
            calls=int(calls),
            failed=int(failed),
            tokens_in=int(tokens_in),
            cache_read=int(cache_read),
            cache_write=int(cache_write),
            tokens_out=int(tokens_out),
            cost_micros=int(cost),
        )

    async def by_model(self, company_id: UUID, *, start: datetime, end: datetime) -> list[ModelUsage]:
        """Per model and account, from the record of every call. Costliest first."""
        rows = (await self.session.execute(self._models(company_id, start, end))).all()
        return sorted((self._model(row) for row in rows), key=lambda usage: (-usage.cost_micros, usage.model))

    async def model_days(self, company_id: UUID, timezone: str, *, start: datetime, end: datetime) -> list[ModelDay]:
        """Per day, model and account, oldest day first: what a provider's own usage export is checked
        against."""
        day = func.date(func.timezone(timezone, ModelCall.at))
        query = self._models(company_id, start, end, day).order_by(day, ModelCall.provider, ModelCall.model)
        return [ModelDay(row[0], self._model(row[1:])) for row in (await self.session.execute(query)).all()]
