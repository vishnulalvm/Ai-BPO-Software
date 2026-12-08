from uuid import UUID

from fastapi import APIRouter

from opsdesk_api.core.errors import NotFoundError
from opsdesk_api.deps import CompanyContextDep, SessionDep
from opsdesk_api.modules.companies.repository import CompanyRepository

from .models import Agent, Workflow
from .repository import AgentRepository
from .schemas import AgentOut, AgentStats, WorkflowGraph, WorkflowOut
from .service import AgentStatsService, TaskCounts, agent_status

router = APIRouter(tags=["agents"])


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
        last_activity_at=agent.last_activity_at,
        status=agent_status(agent, counts),
        stats=AgentStats(
            completed_today=counts.completed_today,
            succeeded_7d=counts.succeeded_7d,
            failed_7d=counts.failed_7d,
            open_tasks=counts.open,
        ),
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
