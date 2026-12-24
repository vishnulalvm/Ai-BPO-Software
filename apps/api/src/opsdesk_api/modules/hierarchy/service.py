"""The agent hierarchy: who reports to whom. A person arranges it and saves it whole.

What it does is in the runtime: while it is on, an agent that others report to may split a step's work into
parts for them (``runtime/leading.py``), and the engine makes the parts and waits for the reports
(``RunService.delegate``). Approvals are not part of it: they stay with people, whatever an agent's level.
"""

from collections.abc import Sequence
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from opsdesk_api.core.db import check_version
from opsdesk_api.core.errors import InvalidError
from opsdesk_api.modules.activity.enums import ActivityType
from opsdesk_api.modules.activity.service import Journal
from opsdesk_api.modules.agents.enums import AgentLevel, ApprovalPolicy
from opsdesk_api.modules.agents.models import Agent
from opsdesk_api.modules.agents.repository import AgentRepository
from opsdesk_api.modules.agents.schemas import AgentCreate
from opsdesk_api.modules.agents.service import AgentsChangedError, AgentService
from opsdesk_api.modules.companies.repository import CompanyRepository
from opsdesk_api.modules.identity.context import CompanyContext
from opsdesk_api.modules.teams.schemas import ProposedAgent, ProposedStep
from opsdesk_api.modules.teams.service import HUES, graph_of

from .chart import Spot
from .schemas import PlaceIn
from .suggest import Known, Place, suggest

LEVEL_NAME = {AgentLevel.MANAGER: "a manager", AgentLevel.LEAD: "a lead", AgentLevel.AGENT: "an agent"}


def check_places(places: Sequence[PlaceIn], names: dict[str, str]) -> None:
    """Refuse a chart that cannot work, with a sentence that names the agent. ``names``: by key."""
    by_key = {place.key: place for place in places}
    if len(by_key) != len(places):
        raise InvalidError("An agent is in the chart twice. Take one of them out.", field="places")
    for place in places:
        if place.manager_key is None:
            continue
        name, above = names[place.key], by_key.get(place.manager_key)
        if above is None:
            raise InvalidError(f"{name} reports to an agent that is not in the chart.", field="places")
        if above.level.rank <= place.level.rank:
            raise InvalidError(
                f"{name} is {LEVEL_NAME[place.level]} and cannot report to {names[above.key]}, "
                f"{LEVEL_NAME[above.level]}. An agent reports to a lead or a manager, and a lead to a manager.",
                field="places",
            )
    if not any(place.manager_key for place in places):
        raise InvalidError("Nobody reports to anybody yet. Put at least one agent under a lead or a manager.")


class HierarchyService:
    """Callers have checked ``agents.edit``."""

    def __init__(self, session: AsyncSession, context: CompanyContext) -> None:
        self.session = session
        self.context = context
        self.company_id = context.company_id
        self.agents = AgentRepository(session)
        self.companies = CompanyRepository(session)

    async def suggestion(self) -> list[Place]:
        agents = await self.agents.list(self.company_id)
        departments = await self.companies.list_departments(self.company_id)
        return suggest(
            [Known(agent.id, agent.name, agent.department_id) for agent in agents],
            [(department.id, department.name) for department in departments],
        )

    async def place(self, spots: Sequence[Spot]) -> None:
        """Save a chart of agents that all exist, as ``chart.arrange`` gives it, and switch the hierarchy on."""
        have = {str(agent.id): agent for agent in await self.agents.list(self.company_id)}
        await self.save(
            True,
            [
                PlaceIn(
                    key=spot.key,
                    level=spot.level,
                    manager_key=spot.boss,
                    version=have[spot.key].version if spot.key in have else None,
                )
                for spot in spots
            ],
        )

    async def save(self, on: bool, places: Sequence[PlaceIn] | None) -> list[Agent]:
        """Store the chart as it was drawn, create its new agents, and switch it on or off: all or nothing.
        Returns the agents that were created."""
        if on and places is None:
            raise InvalidError("Send the chart to switch the hierarchy on.", field="places")
        settings = await self.companies.lock_settings(self.company_id)
        assert settings is not None  # created together with the company
        was_on = settings.hierarchy
        created = await self._arrange(places) if places is not None else []
        if on is not was_on:
            settings.hierarchy = on
        journal = Journal(self.session, self.context)
        agents = {agent.id: agent for agent in await self.agents.list(self.company_id)}
        if on:
            did = "changed the agent hierarchy" if was_on else "switched on the agent hierarchy"
        else:
            did = "switched off the agent hierarchy"
        await journal.record(
            ActivityType.AGENT,
            f"{journal.who} {did}",
            topic="hierarchy.saved",
            data={
                "on": on,
                "places": [
                    {
                        "name": agent.name,
                        "level": agent.level.value,
                        "reportsTo": agents[agent.manager_id].name if agent.manager_id else None,
                    }
                    for agent in agents.values()
                ],
            },
        )
        await self.session.flush()
        return created

    async def _arrange(self, places: Sequence[PlaceIn]) -> list[Agent]:
        have = {str(agent.id): agent for agent in await self.agents.lock_all(self.company_id)}
        if {place.key for place in places if place.new_agent is None} != set(have):
            raise AgentsChangedError
        names = {
            place.key: place.new_agent.name if place.new_agent is not None else have[place.key].name for place in places
        }
        check_places(places, names)

        new: dict[str, Agent] = {}
        for place in places:
            if place.new_agent is not None:
                new[place.key] = await self._create(place, len(have) + len(new))
        ids: dict[str, UUID] = {key: agent.id for key, agent in (have | new).items()}
        for place in places:
            manager_id = ids[place.manager_key] if place.manager_key else None
            agent = have.get(place.key) or new[place.key]
            if (agent.level, agent.manager_id) == (place.level, manager_id):
                continue
            if place.new_agent is None:
                check_version(agent, place.version or 0, agent.name)
            agent.level, agent.manager_id = place.level, manager_id
        await self.session.flush()
        return list(new.values())

    async def _create(self, place: PlaceIn, number: int) -> Agent:
        """A new lead or manager (or agent): it is like one a person adds in the builder. Started by hand,
        and it asks before it changes anything outside."""
        wanted = place.new_agent
        assert wanted is not None
        settings = await self.companies.get_settings(self.company_id)
        assert settings is not None
        agents = AgentService(self.session, self.context)
        leads = place.level is not AgentLevel.AGENT
        change = await agents.create(
            AgentCreate(
                name=wanted.name,
                description=wanted.description,
                department_id=wanted.department_id,
                provider=settings.default_provider,
                approval_policy=ApprovalPolicy.ALWAYS,
                icon="users" if leads else "file",
                hue=HUES[number % len(HUES)],
            )
        )
        step = (
            ProposedStep(
                title="Lead the work",
                instruction="Give the parts of the task to the agents who report to you, check their reports, and "
                "write one result. Do a small task yourself.",
            )
            if leads
            else ProposedStep(title="Do the work", instruction="Do what the task asks for and write the result.")
        )
        drawn = ProposedAgent(
            name=wanted.name,
            department="Any",
            job=wanted.description or wanted.name,
            approval=ApprovalPolicy.ALWAYS,
            steps=[step],
        )
        await agents.draw(change.agent, graph_of(drawn, None))
        return change.agent
