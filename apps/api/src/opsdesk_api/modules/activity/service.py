from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from opsdesk_api.core.db import utcnow
from opsdesk_api.modules.agents.models import Agent
from opsdesk_api.modules.identity.context import CompanyContext
from opsdesk_api.modules.system.outbox import emit
from opsdesk_api.modules.tasks.enums import EventTone

from .enums import ActivityType
from .models import ActivityEvent


class Journal:
    """What every saved action leaves behind, in the action's own transaction.

    A line in the company's activity feed (for people) and an outbox event (for live updates and the
    workflow engine). Services call ``record`` once per action, so neither can be forgotten or disagree.
    """

    def __init__(self, session: AsyncSession, context: CompanyContext) -> None:
        self.session = session
        self.context = context

    @property
    def who(self) -> str:
        """The acting person's name, as it appears in logs: "Paused by Meera Kulkarni"."""
        return self.context.user.name or self.context.user.email

    async def record(
        self,
        kind: ActivityType,
        message: str,
        *,
        topic: str,
        entity_id: UUID | None = None,
        outcome: EventTone = EventTone.INFO,
        agent_id: UUID | None = None,
        task_id: UUID | None = None,
    ) -> None:
        company_id = self.context.company_id
        now = utcnow()
        self.session.add(
            ActivityEvent(
                company_id=company_id,
                at=now,
                type=kind,
                agent_id=agent_id,
                task_id=task_id,
                message=message,
                outcome=outcome,
            )
        )
        if agent_id is not None:
            await self.session.execute(
                sa.update(Agent)
                .where(Agent.company_id == company_id, Agent.id == agent_id)
                .values(last_activity_at=now, updated_at=Agent.updated_at)  # activity is not an edit
            )
        emit(
            self.session,
            company_id,
            topic,
            id=str(entity_id) if entity_id else None,
            actor=str(self.context.user.id),
            agentId=str(agent_id) if agent_id else None,
            taskId=str(task_id) if task_id else None,
        )
        await self.session.flush()
