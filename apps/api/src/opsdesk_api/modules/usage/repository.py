from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from sqlalchemy import func, select

from opsdesk_api.core.repository import Repository

from .models import UsageRecord


@dataclass(frozen=True)
class AgentUsage:
    agent_id: UUID | None  # None: usage not tied to an agent
    actions: int
    cost_minor: int


class UsageRepository(Repository):
    async def by_agent(self, company_id: UUID, *, start: datetime, end: datetime) -> list[AgentUsage]:
        """Actions and cost per agent for records with ``start <= at < end``, busiest agent first."""
        actions = func.coalesce(func.sum(UsageRecord.actions), 0)
        cost = func.coalesce(func.sum(UsageRecord.cost_minor), 0)
        query = (
            select(UsageRecord.agent_id, actions, cost)
            .where(UsageRecord.company_id == company_id, UsageRecord.at >= start, UsageRecord.at < end)
            .group_by(UsageRecord.agent_id)
            .order_by(actions.desc())
        )
        rows = (await self.session.execute(query)).all()
        return [AgentUsage(agent_id=agent_id, actions=int(a), cost_minor=int(c)) for agent_id, a, c in rows]
