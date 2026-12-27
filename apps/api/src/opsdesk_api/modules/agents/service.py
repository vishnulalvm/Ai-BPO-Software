import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from opsdesk_api.core.db import check_version, utcnow
from opsdesk_api.core.errors import ConflictError, InvalidError, NotFoundError
from opsdesk_api.modules.activity.enums import ActivityType
from opsdesk_api.modules.activity.service import Journal
from opsdesk_api.modules.companies.repository import CompanyRepository
from opsdesk_api.modules.files.service import attach, claim_files, take_off
from opsdesk_api.modules.identity.context import CompanyContext
from opsdesk_api.modules.integrations.repository import IntegrationRepository
from opsdesk_api.modules.tasks.enums import OPEN_STATUSES, TaskStatus
from opsdesk_api.modules.tasks.models import Task
from opsdesk_api.modules.tasks.signals import wake_queued_tasks

from .enums import AgentStatus, ModelProvider
from .graph import InvalidWorkflowError, check_graph
from .models import Agent, Workflow
from .repository import AgentRepository
from .schemas import AGENT_FILES_AT_MOST, AgentCreate, AgentUpdate, WorkflowGraph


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


PROVIDER_NAME = {ModelProvider.CLAUDE: "Claude", ModelProvider.OPENAI: "OpenAI", ModelProvider.GEMINI: "Gemini"}


def task_prefix_of(name: str) -> str:
    """ "Vendor Payments Agent" → "VEN". The start of the agent's task references."""
    letters = re.sub(r"[^A-Za-z]", "", name)[:3].upper()
    return letters if len(letters) >= 2 else "TSK"


class AgentsChangedError(ConflictError):
    code = "agents-changed"

    def __init__(self) -> None:
        super().__init__("The list of agents changed after you opened it. Reload to see it, then move the agent again.")


@dataclass
class AgentChange:
    agent: Agent
    # The workflow the agent runs after the change.
    workflow: Workflow | None


def agent_facts(agent: Agent) -> dict[str, Any]:
    """The settings of an agent that decide what it may do, as the audit log compares them."""
    return {
        "name": agent.name,
        "provider": agent.provider.value,
        "approvalPolicy": agent.approval_policy.value,
        "enabled": agent.enabled,
        "paused": agent.paused,
        "skills": [skill.name for skill in agent.skills],
        "servers": [server.name for server in agent.servers],
        "files": [file.name for file in agent.files],
    }


class AgentService:
    """Adding and editing agents. Callers have checked ``agents.edit``."""

    def __init__(self, session: AsyncSession, context: CompanyContext) -> None:
        self.session = session
        self.context = context
        self.company_id = context.company_id
        self.agents = AgentRepository(session)
        self.journal = Journal(session, context)

    # Checks that need the database

    async def _check_name(self, name: str, except_id: UUID | None = None) -> None:
        if await self.agents.name_taken(self.company_id, name, except_id=except_id):
            raise InvalidError(f"Another agent is already called {name}. Choose a different name.", field="name")

    async def _check_department(self, department_id: UUID) -> None:
        departments = await CompanyRepository(self.session).list_departments(self.company_id)
        if department_id not in {department.id for department in departments}:
            raise InvalidError("Choose a department that exists in this company.", field="departmentId")

    async def _check_provider(self, provider: ModelProvider) -> None:
        settings = await CompanyRepository(self.session).get_settings(self.company_id)
        if settings is None:  # pragma: no cover (created together with the company)
            return
        if not settings.enabled_providers.get(provider, provider is settings.default_provider):
            name = PROVIDER_NAME[provider]
            raise InvalidError(
                f"{name} is switched off for this company. Switch it on in Settings, or pick another provider.",
                field="provider",
            )

    async def _check_tools(self, tools: Sequence[UUID]) -> None:
        known = {integration.id for integration in await IntegrationRepository(self.session).list(self.company_id)}
        if not set(tools) <= known:
            raise InvalidError("Choose tools from this company's integrations.", field="tools")

    async def _check_skills(self, skills: Sequence[UUID]) -> None:
        if not await self.agents.known_skills(self.company_id, skills):
            raise InvalidError(
                "One of these skills is not here any more. Reload to see the ones there are.", field="skills"
            )

    async def _check_servers(self, servers: Sequence[UUID]) -> None:
        if not await self.agents.known_servers(self.company_id, servers):
            raise InvalidError(
                "One of these MCP servers is not here any more. Reload to see the ones there are.", field="servers"
            )

    async def _set_files(self, agent: Agent, files: Sequence[UUID]) -> None:
        """Keep these files with the agent and no others. The ones it has stay whoever added them; a new one is
        an upload of the person who saves."""
        has = {file.id: file for file in agent.files}
        for file_id, file in has.items():
            if file_id not in files:
                await take_off(self.session, file, agent_id=agent.id)
        new = [file_id for file_id in files if file_id not in has]
        claimed = await claim_files(
            self.session, self.company_id, self.context.user.id, new, at_most=AGENT_FILES_AT_MOST
        )
        attach(self.session, claimed, agent_id=agent.id)
        await self.session.flush()
        await self.session.refresh(agent, ["files"])

    async def _save_workflow(self, agent: Agent, graph: WorkflowGraph) -> Workflow:
        agent_ids = {other.id for other in await self.agents.list(self.company_id)}
        problems = check_graph(graph, agent_ids=agent_ids, own_id=agent.id)
        if problems:
            raise InvalidWorkflowError(problems)
        stored = graph.model_dump(mode="json", by_alias=True, exclude_none=True)
        return await self.agents.save_workflow(agent, stored, created_by=self.context.user.id)

    # Commands

    async def create(self, data: AgentCreate) -> AgentChange:
        await self._check_name(data.name)
        await self._check_department(data.department_id)
        await self._check_provider(data.provider)
        await self._check_tools(data.tools)
        await self._check_skills(data.skills)
        await self._check_servers(data.servers)
        agent = await self.agents.add(
            Agent(
                company_id=self.company_id,
                department_id=data.department_id,
                name=data.name,
                description=data.description,
                purpose=data.description,
                icon=data.icon,
                hue=data.hue,
                enabled=data.enabled,
                provider=data.provider,
                approval_policy=data.approval_policy,
                task_prefix=task_prefix_of(data.name),
                sort_order=await self.agents.next_sort_order(self.company_id),
            )
        )
        await self.agents.set_tools(agent, data.tools)
        await self.agents.set_skills(agent, data.skills)
        await self.agents.set_servers(agent, data.servers)
        await self.session.refresh(agent, ["files"])
        await self._set_files(agent, data.files)
        workflow = await self._save_workflow(agent, data.workflow) if data.workflow else None
        await self.journal.record(
            ActivityType.AGENT,
            f"{agent.name} added to the workspace",
            topic="agent.created",
            entity_id=agent.id,
            agent_id=agent.id,
        )
        return AgentChange(await self._fresh(agent), workflow)

    async def draw(self, agent: Agent, graph: WorkflowGraph) -> Workflow:
        """Save the first workflow of an agent that was created without one, because the workflow names
        agents that did not exist yet (a team that is created together)."""
        return await self._save_workflow(agent, graph)

    async def update(self, agent_id: UUID, data: AgentUpdate) -> AgentChange:
        agent = await self.agents.lock(self.company_id, agent_id)
        if agent is None:
            raise NotFoundError("This agent does not exist.")
        check_version(agent, data.version, "This agent")
        sent, who = data.model_fields_set, self.journal.who
        messages: list[str] = []
        could_work = agent.enabled and not agent.paused
        before = agent_facts(agent)

        if data.name is not None and data.name != agent.name:
            await self._check_name(data.name, except_id=agent.id)
            agent.name = data.name
        if data.department_id is not None and data.department_id != agent.department_id:
            await self._check_department(data.department_id)
            agent.department_id = data.department_id
        if data.provider is not None and data.provider is not agent.provider:
            await self._check_provider(data.provider)
            agent.provider = data.provider
        if data.enabled is not None and data.enabled != agent.enabled:
            agent.enabled = data.enabled
            messages.append(f"{agent.name} switched {'on' if data.enabled else 'off'} by {who}")
        if data.paused is not None and data.paused != agent.paused:
            agent.paused = data.paused
            messages.append(f"{agent.name} {'paused' if data.paused else 'resumed'} by {who}")
        if data.description is not None and data.purpose is None and agent.purpose == agent.description:
            # What the agent is for was written once, as its description, so it changes with it.
            agent.purpose = data.description
        for name in ("description", "purpose", "approval_policy", "icon", "hue"):
            value = getattr(data, name)
            if value is not None:
                setattr(agent, name, value)
        if data.tools is not None:
            await self._check_tools(data.tools)
            await self.agents.set_tools(agent, data.tools)
        if data.skills is not None:
            await self._check_skills(data.skills)
            await self.agents.set_skills(agent, data.skills)
        if data.servers is not None:
            await self._check_servers(data.servers)
            await self.agents.set_servers(agent, data.servers)
        if data.files is not None:
            await self._set_files(agent, data.files)

        workflow = None
        if data.workflow is not None:
            workflow = await self._save_workflow(agent, data.workflow)
            messages.append(f"{who} saved version {workflow.version} of {agent.name}'s workflow")
        after = agent_facts(agent)
        changes = {
            name: {"before": before[name], "after": value} for name, value in after.items() if before[name] != value
        }
        # A change of how much the agent may do by itself is always said in words, whatever else was saved.
        if (not messages or "approvalPolicy" in changes) and sent - {"version", "enabled", "paused", "workflow"}:
            messages.append(f"{who} changed {agent.name}'s settings")

        for number, message in enumerate(messages):
            await self.journal.record(
                ActivityType.AGENT,
                message,
                topic="agent.updated",
                entity_id=agent.id,
                agent_id=agent.id,
                # For the audit log: what the agent's settings were and are. With the last line of this save.
                data=(changes or None) if number == len(messages) - 1 else None,
            )
        if agent.enabled and not agent.paused and not could_work:
            # Tasks that were queued while the agent could not work start now.
            await wake_queued_tasks(self.session, self.company_id, agent.id)
        await self.session.flush()
        workflow = workflow or await self.agents.get_active_workflow(self.company_id, agent.id)
        return AgentChange(await self._fresh(agent), workflow)

    async def reorder(self, agent_ids: Sequence[UUID]) -> None:
        """Put the board's columns in this order. The list must name every agent once."""
        agents = {agent.id: agent for agent in await self.agents.lock_all(self.company_id)}
        if len(agent_ids) != len(agents) or set(agent_ids) != set(agents):
            raise AgentsChangedError
        if list(agents) == list(agent_ids):
            return
        for position, agent_id in enumerate(agent_ids):
            agents[agent_id].sort_order = position
        await self.journal.record(
            ActivityType.AGENT, f"{self.journal.who} changed the order of the agents", topic="agents.reordered"
        )

    async def _fresh(self, agent: Agent) -> Agent:
        """The agent as the database has it now: the journal stamps its last activity with SQL."""
        fresh = await self.agents.lock(self.company_id, agent.id)
        assert fresh is not None
        return fresh
