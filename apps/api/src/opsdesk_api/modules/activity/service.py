from typing import Any
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from opsdesk_api.core.db import utcnow
from opsdesk_api.core.ids import uuid7
from opsdesk_api.modules.agents.models import Agent
from opsdesk_api.modules.audit import service as audit
from opsdesk_api.modules.identity.context import Acting, CompanyContext
from opsdesk_api.modules.system.outbox import emit
from opsdesk_api.modules.tasks.enums import EventTone

from .enums import ActivityType
from .models import ActivityEvent
from .schemas import ActivityEventOut


class Journal:
    """What every saved action leaves behind, in the action's own transaction.

    A line in the company's activity feed (for people), an entry in its audit log (for whoever must answer
    later for what was done) and outbox events (for live updates and the workflow engine): one that names
    what changed (``topic``, ``entity_id``) and one with the line itself. Services call ``record`` once per
    action, so none of them can be forgotten or disagree. An action that changes a second thing (a decision
    also moves the task on) names it with ``also``.
    """

    def __init__(self, session: AsyncSession, context: Acting) -> None:
        self.session = session
        self.context = context
        # None: the workflow engine did it, not a person.
        self.actor_id: UUID | None = context.user.id if isinstance(context, CompanyContext) else None

    @property
    def who(self) -> str:
        """Who did it, as it appears in logs: "Paused by Meera Kulkarni". For the engine: the agent."""
        if isinstance(self.context, CompanyContext):
            return self.context.user.name or self.context.user.email
        return self.context.name

    @property
    def _actor(self) -> str | None:
        return str(self.actor_id) if self.actor_id else None

    def also(self, topic: str, entity_id: UUID, *, only_user: UUID | None = None) -> None:
        """Name one more thing the action changed, so that open screens fetch it too. No activity line."""
        emit(
            self.session,
            self.context.company_id,
            topic,
            only_user=only_user,
            id=str(entity_id),
            actor=self._actor,
        )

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
        data: dict[str, Any] | None = None,
    ) -> None:
        """``data``: for the audit log only. What the person was shown when they decided, or what a
        setting was before and is now. Never a secret: the log is read and exported."""
        company_id = self.context.company_id
        now = utcnow()
        audit.write(
            self.session,
            self.context,
            topic,
            message,
            outcome=outcome.value,
            entity_id=entity_id,
            task_id=task_id,
            agent_id=agent_id,
            data=data,
            at=now,
        )
        line = ActivityEvent(
            id=uuid7(),
            company_id=company_id,
            at=now,
            type=kind,
            agent_id=agent_id,
            task_id=task_id,
            message=message,
            outcome=outcome,
        )
        self.session.add(line)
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
            actor=self._actor,
            agentId=str(agent_id) if agent_id else None,
            taskId=str(task_id) if task_id else None,
        )
        # The line never changes and every member may read the feed, so the event carries it whole.
        emit(
            self.session,
            company_id,
            "activity.created",
            activity=ActivityEventOut.model_validate(line).model_dump(mode="json", by_alias=True),
        )
        await self.session.flush()
