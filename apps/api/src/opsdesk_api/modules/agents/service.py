from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from opsdesk_api.core.db import utcnow
from opsdesk_api.modules.tasks.enums import OPEN_STATUSES, TaskStatus
from opsdesk_api.modules.tasks.models import Task

from .enums import AgentStatus
from .models import Agent


@dataclass(frozen=True)
class TaskCounts:
    """What an agent's tasks say about it right now."""

    failed: int = 0
    running: int = 0
    open: int = 0
    completed_today: int = 0
    succeeded_7d: int = 0
    failed_7d: int = 0


def agent_status(agent: Agent, counts: TaskCounts) -> AgentStatus:
    """The same rules, in the same order, as the board has always shown."""
    if not agent.enabled:
        return AgentStatus.DISABLED
    if agent.paused:
        return AgentStatus.PAUSED
    if counts.failed:
        return AgentStatus.ATTENTION
    if counts.running:
        return AgentStatus.WORKING
    if counts.open:
        return AgentStatus.READY
    return AgentStatus.IDLE


def start_of_today(timezone: str, now: datetime) -> datetime:
    """Midnight today where the company is. An unknown zone name falls back to UTC."""
    try:
        zone = ZoneInfo(timezone)
    except (ZoneInfoNotFoundError, ValueError):
        zone = ZoneInfo("UTC")
    return datetime.combine(now.astimezone(zone).date(), time.min, tzinfo=zone)


class AgentStatsService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def task_counts(
        self, company_id: UUID, timezone: str, *, agent_ids: Sequence[UUID] | None = None, now: datetime | None = None
    ) -> dict[UUID, TaskCounts]:
        """Counts per agent, in one query. Agents with no tasks are absent: use ``TaskCounts()`` for them."""
        now = now or utcnow()
        today = start_of_today(timezone, now)
        week_ago = now - timedelta(days=7)

        def count(*conditions: sa.ColumnElement[bool]) -> sa.ColumnElement[int]:
            return sa.func.count().filter(*conditions)

        query = (
            sa.select(
                Task.agent_id,
                count(Task.status == TaskStatus.FAILED),
                count(Task.status == TaskStatus.RUNNING),
                count(Task.status.in_(OPEN_STATUSES)),
                count(Task.status == TaskStatus.COMPLETED, Task.finished_at >= today),
                count(Task.status == TaskStatus.COMPLETED, Task.finished_at >= week_ago),
                count(Task.status == TaskStatus.FAILED, Task.finished_at >= week_ago),
            )
            .where(Task.company_id == company_id)
            .group_by(Task.agent_id)
        )
        if agent_ids is not None:
            query = query.where(Task.agent_id.in_(agent_ids))
        rows = (await self.session.execute(query)).all()
        return {agent_id: TaskCounts(*(int(value) for value in values)) for agent_id, *values in rows}
