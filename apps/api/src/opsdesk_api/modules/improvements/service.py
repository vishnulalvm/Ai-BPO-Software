"""What agents say should change: suggestions that a person accepts or rejects.

An agent reports an obstacle that would come back (``suggest``). It changes nothing. A person with
``agents.edit`` decides (``ImprovementService.decide``); accepting changes something by itself in one case
only, an agent's own instructions, and through ``AgentService`` like any other edit of an agent.
"""

from typing import Any
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from opsdesk_api.core.db import utcnow
from opsdesk_api.core.errors import ConflictError, InvalidError, NotFoundError
from opsdesk_api.core.ids import uuid7
from opsdesk_api.modules.activity.enums import ActivityType
from opsdesk_api.modules.activity.service import Journal
from opsdesk_api.modules.agents.models import Agent
from opsdesk_api.modules.agents.schemas import AgentUpdate
from opsdesk_api.modules.agents.service import AgentService
from opsdesk_api.modules.identity.context import CompanyContext, EngineContext
from opsdesk_api.modules.identity.models import User
from opsdesk_api.modules.tasks.models import Task

from .enums import ImprovementKind, ImprovementStatus
from .models import Improvement
from .schemas import ImprovementOut

# Suggestions that may wait for a person at one time. An agent that goes on suggesting is told to stop.
MAX_OPEN = 20
# Decided suggestions that are listed: the newest.
DECIDED_SHOWN = 50


def _same(text: str) -> str:
    return " ".join(text.split()).casefold()


async def suggest(
    session: AsyncSession,
    agent: Agent,
    *,
    kind: ImprovementKind,
    title: str,
    problem: str,
    suggestion: str,
    instructions: str | None,
    task_id: UUID | None,
) -> str:
    """An agent reports something that should change. Answers with a sentence for the model: whether the
    suggestion was kept for a person to decide, or why not."""
    company_id = agent.company_id
    query = sa.select(Improvement.status, Improvement.title, Improvement.agent_id).where(
        Improvement.company_id == company_id, Improvement.status != ImprovementStatus.ACCEPTED
    )
    known = (await session.execute(query)).all()
    if any(row.agent_id == agent.id and _same(row.title) == _same(title) for row in known):
        # Also one a person rejected: the same suggestion is not put to them twice.
        return "Not kept: you suggested this before. It waits for a person, or a person decided against it."
    if sum(1 for row in known if row.status is ImprovementStatus.OPEN) >= MAX_OPEN:
        return "Not kept: too many suggestions already wait for a person. Do not suggest more for now."
    improvement = Improvement(
        id=uuid7(),
        company_id=company_id,
        agent_id=agent.id,
        task_id=task_id,
        kind=kind,
        status=ImprovementStatus.OPEN,
        title=title,
        problem=problem,
        suggestion=suggestion,
        instructions=instructions if kind is ImprovementKind.INSTRUCTIONS else None,
    )
    session.add(improvement)
    await session.flush()
    await Journal(session, EngineContext(company_id, agent.name)).record(
        ActivityType.AGENT,
        f"{agent.name} suggested an improvement: “{title}”",
        topic="improvement.suggested",
        entity_id=improvement.id,
        agent_id=agent.id,
        task_id=task_id,
        data={"kind": kind.value, "title": title},
    )
    return (
        "Kept as a suggestion. A person at the company decides about it under Settings, Improvements. Nothing "
        "has changed: go on with the work as you are set up now."
    )


class ImprovementService:
    """Reading and deciding the suggestions as a person. Callers have checked ``agents.edit`` for a decision."""

    def __init__(self, session: AsyncSession, context: CompanyContext) -> None:
        self.session = session
        self.context = context
        self.company_id = context.company_id

    def _query(self) -> Any:
        return (
            sa.select(Improvement, User.name, Task.ref)
            .outerjoin(User, User.id == Improvement.decided_by_id)
            .outerjoin(Task, Task.id == Improvement.task_id)
            .where(Improvement.company_id == self.company_id)
        )

    async def list(self) -> list[ImprovementOut]:
        """What waits for a decision, oldest first, then the newest of what was decided."""
        waiting = self._query().where(Improvement.status == ImprovementStatus.OPEN)
        decided = self._query().where(Improvement.status != ImprovementStatus.OPEN)
        rows = [
            *(await self.session.execute(waiting.order_by(Improvement.created_at, Improvement.id))).all(),
            *(
                await self.session.execute(
                    decided.order_by(Improvement.decided_at.desc(), Improvement.id).limit(DECIDED_SHOWN)
                )
            ).all(),
        ]
        return [self._out(improvement, who, ref) for improvement, who, ref in rows]

    @staticmethod
    def _out(improvement: Improvement, decided_by: str | None, ref: str | None) -> ImprovementOut:
        return ImprovementOut(
            id=improvement.id,
            kind=improvement.kind,
            status=improvement.status,
            title=improvement.title,
            problem=improvement.problem,
            suggestion=improvement.suggestion,
            instructions=improvement.instructions,
            replaced=improvement.replaced,
            agent_id=improvement.agent_id,
            task_id=improvement.task_id,
            task_ref=ref,
            created_at=improvement.created_at,
            comment=improvement.comment,
            decided_by=decided_by,
            decided_at=improvement.decided_at,
        )

    async def decide(
        self, improvement_id: UUID, *, accept: bool, comment: str = "", agent_version: int | None = None
    ) -> ImprovementOut:
        """A person's answer. Accepting a suggestion that came with new instructions puts them in place of
        the agent's, if the agent is as the person read it (``agent_version``): 409 otherwise."""
        query = sa.select(Improvement).where(
            Improvement.company_id == self.company_id, Improvement.id == improvement_id
        )
        improvement = await self.session.scalar(query.with_for_update())
        if improvement is None:
            raise NotFoundError("This suggestion does not exist.")
        if improvement.status is not ImprovementStatus.OPEN:
            raise ConflictError(f"This suggestion was already {improvement.status.value}. Nothing was changed.")

        journal = Journal(self.session, self.context)
        did = f"{journal.who} {'accepted' if accept else 'rejected'} the improvement “{improvement.title}”"
        data: dict[str, object] = {"kind": improvement.kind.value, "accepted": accept}
        if accept and improvement.instructions is not None:
            agent = await self._agent(improvement.agent_id)
            if agent_version is None:
                raise InvalidError("Say which version of the agent you read.", field="agentVersion")
            improvement.replaced = agent.description
            # Like any other edit of the agent: the same checks, the same line in the audit log.
            await AgentService(self.session, self.context).update(
                agent.id, AgentUpdate(version=agent_version, description=improvement.instructions)
            )
            did += f" and changed {agent.name}'s instructions"
            data |= {"before": improvement.replaced, "after": improvement.instructions}
        improvement.status = ImprovementStatus.ACCEPTED if accept else ImprovementStatus.REJECTED
        improvement.comment = comment.strip()
        improvement.decided_by_id, improvement.decided_at = self.context.user.id, utcnow()
        if improvement.comment:
            data["comment"] = improvement.comment
        await self.session.flush()
        await journal.record(
            ActivityType.AGENT,
            did,
            topic="improvement.decided",
            entity_id=improvement.id,
            agent_id=improvement.agent_id,
            data=data,
        )
        row, who, ref = (await self.session.execute(self._query().where(Improvement.id == improvement.id))).one()
        return self._out(row, who, ref)

    async def _agent(self, agent_id: UUID | None) -> Agent:
        agent = None
        if agent_id is not None:
            query = sa.select(Agent).where(Agent.company_id == self.company_id, Agent.id == agent_id)
            agent = await self.session.scalar(query)
        if agent is None:
            raise ConflictError("The agent this suggestion is about was removed. Reject the suggestion.")
        return agent
