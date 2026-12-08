from collections.abc import Sequence
from typing import Any
from uuid import UUID

from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import selectinload

from opsdesk_api.core.repository import Repository

from .models import Agent, AgentTool, Workflow


class AgentRepository(Repository):
    async def list(self, company_id: UUID) -> Sequence[Agent]:
        """Agents in board order, each with its tools."""
        query = select(Agent).where(Agent.company_id == company_id).options(selectinload(Agent.tools))
        return (await self.session.scalars(query.order_by(Agent.sort_order, Agent.name))).all()

    async def get(self, company_id: UUID, agent_id: UUID) -> Agent | None:
        query = select(Agent).where(Agent.company_id == company_id, Agent.id == agent_id)
        return await self.session.scalar(query.options(selectinload(Agent.tools)))

    async def lock(self, company_id: UUID, agent_id: UUID) -> Agent | None:
        query = select(Agent).where(Agent.company_id == company_id, Agent.id == agent_id).with_for_update()
        return await self.session.scalar(
            query.options(selectinload(Agent.tools)).execution_options(populate_existing=True)
        )

    async def lock_all(self, company_id: UUID) -> Sequence[Agent]:
        query = select(Agent).where(Agent.company_id == company_id).order_by(Agent.sort_order, Agent.name)
        return (await self.session.scalars(query.with_for_update().execution_options(populate_existing=True))).all()

    async def name_taken(self, company_id: UUID, name: str, *, except_id: UUID | None = None) -> bool:
        query = select(Agent.id).where(Agent.company_id == company_id, func.lower(Agent.name) == name.lower())
        if except_id is not None:
            query = query.where(Agent.id != except_id)
        return await self.session.scalar(query.limit(1)) is not None

    async def next_sort_order(self, company_id: UUID) -> int:
        highest = await self.session.scalar(select(func.max(Agent.sort_order)).where(Agent.company_id == company_id))
        return 0 if highest is None else highest + 1

    async def set_tools(self, agent: Agent, integration_ids: Sequence[UUID]) -> None:
        """Replace the integrations the agent may use."""
        await self.session.execute(delete(AgentTool).where(AgentTool.agent_id == agent.id))
        self.session.add_all(
            AgentTool(company_id=agent.company_id, agent_id=agent.id, integration_id=integration_id)
            for integration_id in dict.fromkeys(integration_ids)
        )
        await self.session.flush()
        await self.session.refresh(agent, ["tools"])

    async def get_active_workflow(self, company_id: UUID, agent_id: UUID) -> Workflow | None:
        query = select(Workflow).where(
            Workflow.company_id == company_id, Workflow.agent_id == agent_id, Workflow.is_active
        )
        return await self.session.scalar(query)

    async def list_active_workflows(self, company_id: UUID) -> Sequence[Workflow]:
        query = select(Workflow).where(Workflow.company_id == company_id, Workflow.is_active)
        return (await self.session.scalars(query.order_by(Workflow.agent_id))).all()

    async def get_workflow(self, company_id: UUID, workflow_id: UUID) -> Workflow | None:
        query = select(Workflow).where(Workflow.company_id == company_id, Workflow.id == workflow_id)
        return await self.session.scalar(query)

    async def save_workflow(self, agent: Agent, graph: dict[str, Any], *, created_by: UUID | None = None) -> Workflow:
        """Store the graph as the agent's next version and make it the active one.

        Earlier versions are kept unchanged, because running tasks point at the version they started with.
        """
        # Lock the agent row: two saves at once must not compute the same version number.
        await self.session.execute(select(Agent.id).where(Agent.id == agent.id).with_for_update())
        latest = await self.session.scalar(select(func.max(Workflow.version)).where(Workflow.agent_id == agent.id))
        await self.session.execute(
            update(Workflow).where(Workflow.agent_id == agent.id, Workflow.is_active).values(is_active=False)
        )
        workflow = Workflow(
            company_id=agent.company_id,
            agent_id=agent.id,
            version=(latest or 0) + 1,
            graph=graph,
            is_active=True,
            created_by=created_by,
        )
        return await self.add(workflow)
