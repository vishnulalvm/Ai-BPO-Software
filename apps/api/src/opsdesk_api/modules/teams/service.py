"""A proposed team of agents: kept, changed by a person, and made real when a person approves it.

The team designer (``runtime/designer.py``) only proposes: it calls ``propose``, which keeps words. A person
with ``agents.edit`` reads the plan, changes it and approves the version they read (``create``). Only then
are agents made, by ``AgentService`` like any agent a person adds in the builder, with every check it makes.
"""

from dataclasses import replace
from itertools import pairwise
from typing import Any
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from opsdesk_api.core.db import check_version, utcnow
from opsdesk_api.core.errors import ConflictError, InvalidError, NotFoundError
from opsdesk_api.core.ids import uuid7
from opsdesk_api.modules.activity.enums import ActivityType
from opsdesk_api.modules.activity.service import Journal
from opsdesk_api.modules.agents.models import Agent
from opsdesk_api.modules.agents.schemas import AgentCreate, WorkflowGraph
from opsdesk_api.modules.agents.service import AgentService
from opsdesk_api.modules.companies.repository import CompanyRepository
from opsdesk_api.modules.companies.service import WorkspaceService
from opsdesk_api.modules.flows.repository import is_called
from opsdesk_api.modules.flows.schemas import FlowIn, StageIn
from opsdesk_api.modules.flows.service import FlowService
from opsdesk_api.modules.hierarchy.chart import Spot, UnworkableChartError, arrange, spots_of
from opsdesk_api.modules.identity.context import CompanyContext
from opsdesk_api.modules.integrations.repository import IntegrationRepository
from opsdesk_api.modules.system.outbox import emit

from .enums import PlanStatus
from .models import TeamPlan
from .schemas import CreatedAgent, Proposal, ProposedAgent, TeamPlanOut

# How a new agent looks on the board. The web app owns the lists (``AGENT_ICONS``, ``HUES``): these are
# tokens from them.
HUES = ("indigo", "teal", "amber", "green", "plum", "rose", "blue", "slate")
ICON_FOR = (
    (("account", "invoice", "payment", "finance", "billing", "tax"), "calculator"),
    (("sales", "lead", "revenue"), "trending"),
    (("purchas", "procure", "vendor", "order"), "cart"),
    (("inventory", "stock", "warehouse"), "package"),
    (("people", "hiring", "recruit", "payroll", " hr"), "users"),
    (("support", "customer", "helpdesk", "service"), "headset"),
    (("deliver", "logistic", "dispatch", "shipping"), "truck"),
    (("marketing", "campaign", "content"), "megaphone"),
    (("engineer", "develop", "test", "release", "quality", "design", "product"), "wrench"),
)


def icon_for(agent: ProposedAgent) -> str:
    words = f" {agent.name} {agent.department}".casefold()
    return next((icon for keys, icon in ICON_FOR if any(key in words for key in keys)), "file")


def graph_of(agent: ProposedAgent, hand_to: UUID | None) -> WorkflowGraph:
    """The agent's workflow: started by hand, its steps in a line, then on to the next agent or a report.

    Started by hand, whatever the plan says about when the work begins: every other trigger needs a
    connection that a person sets up, and an agent nobody has tried should not start by itself.
    """
    nodes: list[dict[str, Any]] = [
        {
            "id": "start",
            "kind": "trigger",
            "title": "Started by hand",
            "config": {"source": "Started by hand", "detail": ""},
        }
    ]
    nodes += [
        {
            "id": f"step-{number}",
            "kind": "action",
            "title": step.title,
            "config": {"tool": "", "instruction": step.instruction},
        }
        for number, step in enumerate(agent.steps, start=1)
    ]
    if hand_to is not None:
        note = f"{agent.name} has finished its part."
        nodes.append(
            {"id": "pass", "kind": "handoff", "title": "Hand off", "config": {"agent": str(hand_to), "note": note}}
        )
    # Reached when the work ends here, or when the next agent could not take the task.
    nodes.append(
        {
            "id": "report",
            "kind": "notification",
            "title": "Report back",
            "config": {"to": "Whoever started the task", "via": "In-app"},
        }
    )
    for place, node in enumerate(nodes):
        node |= {"x": place * 320, "y": 120, "description": ""}
    edges = [
        {"id": f"{before['id']}-{after['id']}", "source": before["id"], "target": after["id"]}
        for before, after in pairwise(nodes)
    ]
    return WorkflowGraph.model_validate({"nodes": nodes, "edges": edges})


def plan_out(plan: TeamPlan) -> TeamPlanOut:
    return TeamPlanOut(
        id=plan.id,
        status=plan.status,
        proposal=Proposal.model_validate(plan.proposal),
        version=plan.version,
        chat_id=plan.chat_id,
        created_at=plan.created_at,
        updated_at=plan.updated_at,
        created=[CreatedAgent.model_validate(row) for row in plan.created],
        flow_id=plan.flow_id,
    )


class TeamService:
    """Callers have checked ``agents.edit``: a plan becomes agents."""

    def __init__(self, session: AsyncSession, context: CompanyContext) -> None:
        self.session = session
        self.context = context
        self.company_id = context.company_id

    def _tell(self, plan: TeamPlan, topic: str) -> None:
        emit(self.session, self.company_id, topic, id=str(plan.id))

    async def _plan(self, plan_id: UUID, *, lock: bool = False) -> TeamPlan:
        query = sa.select(TeamPlan).where(TeamPlan.company_id == self.company_id, TeamPlan.id == plan_id)
        plan = await self.session.scalar(query.with_for_update() if lock else query)
        if plan is None:
            raise NotFoundError("This proposed team does not exist.")
        return plan

    async def get(self, plan_id: UUID) -> TeamPlan:
        return await self._plan(plan_id)

    async def of_chat(self, chat_id: UUID) -> TeamPlan | None:
        """The newest plan that was proposed in this chat."""
        query = sa.select(TeamPlan).where(TeamPlan.company_id == self.company_id, TeamPlan.chat_id == chat_id)
        return await self.session.scalar(query.order_by(TeamPlan.created_at.desc(), TeamPlan.id.desc()).limit(1))

    async def _chart(self, proposal: Proposal) -> list[Spot] | None:
        """The company's chart with the agents this plan includes, under their names in small letters. None:
        nobody in the plan reports to anybody. Raises ``InvalidError`` for a chart that cannot be."""
        wanted = {agent.name.casefold(): agent for agent in proposal.agents if agent.include}
        planned = {agent.name.casefold() for agent in proposal.agents}
        have = (
            await self.session.scalars(
                sa.select(Agent).where(Agent.company_id == self.company_id).order_by(Agent.sort_order, Agent.name)
            )
        ).all()
        by_name = {agent.name.casefold(): str(agent.id) for agent in have}
        bosses: dict[str, str | None] = {}
        for key, agent in wanted.items():
            if not agent.reports_to:
                continue
            to = agent.reports_to.strip().casefold()
            if to in wanted:
                bosses[key] = to
            elif to in planned:
                continue  # the person left that agent out: this one works alone
            elif to in by_name:
                bosses[key] = by_name[to]
            else:
                raise InvalidError(
                    f"{agent.name} reports to {agent.reports_to}, which is neither in this team nor an agent of "
                    "the company."
                )
        if not bosses:
            return None
        spots = [*spots_of(have), *(Spot(key, agent.name, agent.level, new=True) for key, agent in wanted.items())]
        try:
            return arrange(spots, bosses)
        except UnworkableChartError as error:
            raise InvalidError(str(error)) from None

    async def _check(self, proposal: Proposal) -> list[Spot] | None:
        """What only the company can tell about a plan: whether its chart can be, which is given back, and
        whether the name of its flow is free. Raises ``InvalidError``."""
        flow = proposal.flow
        if flow is not None and proposal.stages() and await is_called(self.session, self.company_id, flow.name):
            raise InvalidError(f"Another flow is already called {flow.name}. Give this one a different name.")
        return await self._chart(proposal)

    async def propose(self, proposal: Proposal, chat_id: UUID | None) -> TeamPlan:
        """Keep what the designer proposes. A chat has one draft: proposing again replaces it, so a person
        reads the newest. A plan whose agents were created is left as it is, and a new draft begins."""
        await self._check(proposal)
        stored = proposal.model_dump(mode="json", by_alias=True)
        plan = await self.of_chat(chat_id) if chat_id else None
        if plan is not None and plan.status is PlanStatus.DRAFT:
            plan = await self._plan(plan.id, lock=True)
            plan.proposal, plan.version = stored, plan.version + 1
            self._tell(plan, "team.updated")
        else:
            plan = TeamPlan(
                id=uuid7(),
                company_id=self.company_id,
                chat_id=chat_id,
                created_by_id=self.context.user.id,
                status=PlanStatus.DRAFT,
                proposal=stored,
                created=[],
            )
            self.session.add(plan)
            self._tell(plan, "team.proposed")
        await self.session.flush()
        return plan

    async def _draft(self, plan_id: UUID, version: int) -> TeamPlan:
        plan = await self._plan(plan_id, lock=True)
        if plan.status is not PlanStatus.DRAFT:
            raise ConflictError("The agents of this team were already created. It can no longer be changed.")
        check_version(plan, version, "This proposed team")
        return plan

    async def update(self, plan_id: UUID, version: int, proposal: Proposal) -> TeamPlan:
        """A person changes the plan. Refused with 409 when it changed since they read it."""
        plan = await self._draft(plan_id, version)
        await self._check(proposal)
        plan.proposal = proposal.model_dump(mode="json", by_alias=True)
        self._tell(plan, "team.updated")
        await self.session.flush()
        return plan

    async def create(self, plan_id: UUID, version: int) -> TeamPlan:
        """Approve the plan as it was read, and create its agents. All of them or none.

        An agent is created like one a person adds in the builder: the same checks, switched on, started by
        hand. It asks before it changes anything outside unless the plan says otherwise. When agents of the
        plan report to each other, the chart is saved with them and the hierarchy is switched on. The plan's
        flow is made last, when its agents exist. It starts when it is given a task, like the agents.
        """
        plan = await self._draft(plan_id, version)
        proposal = Proposal.model_validate(plan.proposal)
        wanted = [agent for agent in proposal.agents if agent.include]
        if not wanted:
            raise InvalidError("Choose at least one agent to create.")

        chart = await self._check(proposal)

        companies = CompanyRepository(self.session)
        settings = await companies.get_settings(self.company_id)
        assert settings is not None  # created together with the company
        departments = {d.name.casefold(): d.id for d in await companies.list_departments(self.company_id)}
        for name in dict.fromkeys(agent.department for agent in wanted):
            if name.casefold() not in departments:
                added = await WorkspaceService(self.session, self.context).add_department(name)
                departments[name.casefold()] = added.id
        by_kind: dict[str, UUID] = {}
        for integration in await IntegrationRepository(self.session).list(self.company_id):
            by_kind.setdefault(integration.kind.value, integration.id)

        agents = AgentService(self.session, self.context)
        taken = await self.session.scalar(
            sa.select(sa.func.count()).select_from(Agent).where(Agent.company_id == self.company_id)
        )
        made: dict[str, Agent] = {}
        for place, proposed in enumerate(wanted):
            change = await agents.create(
                AgentCreate(
                    name=proposed.name,
                    description=proposed.job,
                    department_id=departments[proposed.department.casefold()],
                    provider=settings.default_provider,
                    approval_policy=proposed.approval,
                    tools=[
                        by_kind[kind.value] for kind in dict.fromkeys(proposed.connections) if kind.value in by_kind
                    ],
                    icon=icon_for(proposed),
                    hue=HUES[((taken or 0) + place) % len(HUES)],
                )
            )
            made[proposed.name.casefold()] = change.agent
        # The workflows come second: a step that passes the task on names an agent that now exists. One that
        # would pass to an agent the person left out ends with its own report instead, and so does an agent of
        # the flow, which says itself who is next.
        stages = proposal.stages()
        in_flow = {stage.agent.casefold() for stage in stages}
        for proposed in wanted:
            name = proposed.name.casefold()
            to = made.get(proposed.passes_to.casefold()) if proposed.passes_to and name not in in_flow else None
            await agents.draw(made[name], graph_of(proposed, to.id if to else None))

        if chart is not None:
            # Here, because the hierarchy makes its own new agents with this module's ``graph_of``.
            from opsdesk_api.modules.hierarchy.service import HierarchyService

            ids: dict[str | None, str] = {name: str(agent.id) for name, agent in made.items()}
            await self.session.flush()
            await HierarchyService(self.session, self.context).place(
                [
                    replace(spot, key=ids.get(spot.key, spot.key), boss=ids.get(spot.boss or "", spot.boss))
                    for spot in chart
                ]
            )

        if stages and proposal.flow is not None:
            await self.session.flush()
            flow = await FlowService(self.session, self.context).create(
                FlowIn(
                    name=proposal.flow.name,
                    purpose=proposal.flow.purpose,
                    stages=[
                        StageIn(
                            name=stage.name,
                            agent_id=made[stage.agent.casefold()].id,
                            leaves=stage.leaves,
                            looks=stage.looks,
                        )
                        for stage in stages
                    ],
                )
            )
            plan.flow_id = flow.id

        plan.status = PlanStatus.CREATED
        plan.created = [{"name": agent.name, "agentId": str(agent.id)} for agent in made.values()]
        plan.decided_by_id, plan.decided_at = self.context.user.id, utcnow()
        names = ", ".join(agent.name for agent in made.values())
        journal = Journal(self.session, self.context)
        await journal.record(
            ActivityType.AGENT,
            f"{journal.who} approved a proposed team and created {len(made)} "
            f"{'agent' if len(made) == 1 else 'agents'}: {names}",
            topic="team.created",
            entity_id=plan.id,
            data={"version": version, "agents": [agent.name for agent in made.values()]},
        )
        await self.session.flush()
        return plan
