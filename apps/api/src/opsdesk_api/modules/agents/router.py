from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Response, status

from opsdesk_api.core.errors import NotFoundError
from opsdesk_api.deps import CompanyContextDep, SessionDep, require
from opsdesk_api.modules.companies.repository import CompanyRepository
from opsdesk_api.modules.files.schemas import FileOut
from opsdesk_api.modules.identity.context import CompanyContext
from opsdesk_api.modules.identity.permissions import Permission
from opsdesk_api.modules.system.idempotency import IdempotencyDep, Reply

from .models import Agent, Workflow
from .repository import AgentRepository
from .schemas import (
    AgentChangeOut,
    AgentCreate,
    AgentOrder,
    AgentOut,
    AgentStats,
    AgentUpdate,
    WorkflowGraph,
    WorkflowOut,
)
from .service import AgentChange, AgentService, AgentStatsService, TaskCounts, agent_status

router = APIRouter(tags=["agents"])

EditsAgents = Annotated[CompanyContext, Depends(require(Permission.AGENTS_EDIT))]


def agent_out(agent: Agent, counts: TaskCounts) -> AgentOut:
    return AgentOut(
        id=agent.id,
        name=agent.name,
        department_id=agent.department_id,
        description=agent.description,
        purpose=agent.purpose,
        icon=agent.icon,
        hue=agent.hue,
        enabled=agent.enabled,
        paused=agent.paused,
        provider=agent.provider,
        approval_policy=agent.approval_policy,
        task_prefix=agent.task_prefix,
        tools=[tool.id for tool in agent.tools],
        skills=[skill.id for skill in agent.skills],
        servers=[server.id for server in agent.servers],
        files=[FileOut.model_validate(file) for file in agent.files],
        last_activity_at=agent.last_activity_at,
        status=agent_status(agent, counts),
        stats=AgentStats(
            completed_today=counts.completed_today,
            succeeded_7d=counts.succeeded_7d,
            failed_7d=counts.failed_7d,
            open_tasks=counts.open,
        ),
        level=agent.level,
        manager_id=agent.manager_id,
        version=agent.version,
    )


def workflow_out(workflow: Workflow) -> WorkflowOut:
    return WorkflowOut(
        id=workflow.id,
        agent_id=workflow.agent_id,
        version=workflow.version,
        graph=WorkflowGraph.model_validate(workflow.graph),
        created_at=workflow.created_at,
    )


async def _timezone(session: SessionDep, company_id: UUID) -> str:
    company = await CompanyRepository(session).get(company_id)
    return company.timezone if company else "UTC"


@router.get("/agents")
async def list_agents(context: CompanyContextDep, session: SessionDep) -> list[AgentOut]:
    """Every agent in board order, with its status and statistics worked out from its tasks."""
    agents = await AgentRepository(session).list(context.company_id)
    counts = await AgentStatsService(session).task_counts(
        context.company_id, await _timezone(session, context.company_id)
    )
    return [agent_out(agent, counts.get(agent.id, TaskCounts())) for agent in agents]


@router.get("/agents/{agent_id}")
async def get_agent(agent_id: UUID, context: CompanyContextDep, session: SessionDep) -> AgentOut:
    agent = await AgentRepository(session).get(context.company_id, agent_id)
    if agent is None:
        raise NotFoundError("This agent does not exist.")
    counts = await AgentStatsService(session).task_counts(
        context.company_id, await _timezone(session, context.company_id), agent_ids=[agent.id]
    )
    return agent_out(agent, counts.get(agent.id, TaskCounts()))


@router.get("/agents/{agent_id}/workflow")
async def get_agent_workflow(agent_id: UUID, context: CompanyContextDep, session: SessionDep) -> WorkflowOut:
    """The workflow version the agent runs now. 404 until one is saved in the builder."""
    workflow = await AgentRepository(session).get_active_workflow(context.company_id, agent_id)
    if workflow is None:
        raise NotFoundError("This agent has no saved workflow.")
    return workflow_out(workflow)


@router.get("/workflows")
async def list_workflows(context: CompanyContextDep, session: SessionDep) -> list[WorkflowOut]:
    """The active workflow of every agent that has one."""
    workflows = await AgentRepository(session).list_active_workflows(context.company_id)
    return [workflow_out(workflow) for workflow in workflows]


async def agent_change_out(session: SessionDep, change: AgentChange) -> AgentChangeOut:
    agent = change.agent
    counts = await AgentStatsService(session).task_counts(
        agent.company_id, await _timezone(session, agent.company_id), agent_ids=[agent.id]
    )
    return AgentChangeOut(
        agent=agent_out(agent, counts.get(agent.id, TaskCounts())),
        workflow=workflow_out(change.workflow) if change.workflow else None,
    )


@router.post("/agents", status_code=status.HTTP_201_CREATED, response_model=AgentChangeOut)
async def create_agent(
    body: AgentCreate, context: EditsAgents, session: SessionDep, idempotency: IdempotencyDep
) -> Reply:
    """Add an agent, with its workflow when the builder sends one. 422 `invalid-workflow` lists what to fix."""

    async def work() -> AgentChangeOut:
        return await agent_change_out(session, await AgentService(session, context).create(body))

    return await idempotency.run(work, status_code=status.HTTP_201_CREATED)


# Before "/agents/{agent_id}", so "order" is not read as an id.
@router.put("/agents/order", status_code=status.HTTP_204_NO_CONTENT)
async def order_agents(body: AgentOrder, context: EditsAgents, session: SessionDep) -> Response:
    """Set the order of the board's columns. 409 when the list is not every agent, once."""
    await AgentService(session, context).reorder(body.agent_ids)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.patch("/agents/{agent_id}")
async def update_agent(agent_id: UUID, body: AgentUpdate, context: EditsAgents, session: SessionDep) -> AgentChangeOut:
    """Change the fields sent. With `workflow`, the graph becomes the agent's next version in the same step.

    409 `stale-version` when someone saved an edit after `version` was read.
    """
    return await agent_change_out(session, await AgentService(session, context).update(agent_id, body))
