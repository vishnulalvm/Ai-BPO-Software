"""Flows: what a person draws up. How a task goes through one is ``TaskService`` and ``RunService``."""

from collections.abc import Sequence
from datetime import timedelta
from typing import Any
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from opsdesk_api.core.db import check_version, utcnow
from opsdesk_api.core.errors import ConflictError, InvalidError, NotFoundError
from opsdesk_api.engine.plan import arrival_of
from opsdesk_api.modules.activity.enums import ActivityType
from opsdesk_api.modules.activity.service import Journal
from opsdesk_api.modules.agents.models import Agent
from opsdesk_api.modules.agents.repository import AgentRepository
from opsdesk_api.modules.identity.context import CompanyContext
from opsdesk_api.modules.tasks.enums import TaskStatus
from opsdesk_api.modules.tasks.models import Schedule, Task

from .models import Flow
from .repository import flow_for_arrivals, is_called, standing_flow
from .schemas import FlowIn, FlowOut, StageOut

# Flows a company may have. They are a list people pick from.
MAX_FLOWS = 50


class FlowService:
    """Callers have checked ``agents.edit`` for a change. Everyone in the company reads."""

    def __init__(self, session: AsyncSession, context: CompanyContext) -> None:
        self.session = session
        self.context = context
        self.company_id = context.company_id
        self.journal = Journal(session, context)

    async def list(self) -> list[FlowOut]:
        """By name."""
        query = sa.select(Flow).where(Flow.company_id == self.company_id, Flow.removed_at.is_(None))
        flows = (await self.session.scalars(query.order_by(sa.func.lower(Flow.name), Flow.id))).all()
        finished = await self._finished([flow.id for flow in flows])
        return [self._out(flow, finished.get(flow.id, 0)) for flow in flows]

    async def _finished(self, flow_ids: Sequence[UUID]) -> dict[UUID, int]:
        query = (
            sa.select(Task.flow_id, sa.func.count())
            .where(
                Task.company_id == self.company_id,
                Task.flow_id.in_(flow_ids),
                Task.status == TaskStatus.COMPLETED,
                Task.finished_at >= utcnow() - timedelta(days=7),
            )
            .group_by(Task.flow_id)
        )
        return {flow_id: count for flow_id, count in (await self.session.execute(query)).tuples() if flow_id}

    @staticmethod
    def _out(flow: Flow, finished: int) -> FlowOut:
        return FlowOut(
            id=flow.id,
            name=flow.name,
            purpose=flow.purpose,
            stages=[StageOut.model_validate(stage) for stage in flow.stages],
            takes_arrivals=flow.arrivals_for is not None,
            version=flow.version,
            created_at=flow.created_at,
            updated_at=flow.updated_at,
            finished_this_week=finished,
        )

    async def create(self, data: FlowIn) -> FlowOut:
        count = await self.session.scalar(
            sa.select(sa.func.count()).where(Flow.company_id == self.company_id, Flow.removed_at.is_(None))
        )
        if (count or 0) >= MAX_FLOWS:
            raise ConflictError(f"A company has at most {MAX_FLOWS} flows. Remove one that is not used any more.")
        await self._check(data)
        flow = Flow(
            company_id=self.company_id,
            name=data.name,
            purpose=data.purpose,
            stages=stored(data),
            arrivals_for=await self._arrivals_for(data),
            created_by_id=self.context.user.id,
        )
        self.session.add(flow)
        await self.session.flush()
        await self._note(flow, "drew up", "flow.created", {"after": await self._facts(flow)})
        return self._out(flow, 0)

    async def update(self, flow_id: UUID, data: FlowIn, version: int) -> FlowOut:
        """Change it. Tasks that are under way keep the stages they started with."""
        flow = await self._locked(flow_id)
        check_version(flow, version, "This flow")
        await self._check(data, but=flow.id)
        before = await self._facts(flow)
        flow.arrivals_for = await self._arrivals_for(data, but=flow.id)
        flow.name, flow.purpose, flow.stages = data.name, data.purpose, stored(data)
        await self.session.flush()
        after = await self._facts(flow)
        await self._note(flow, "changed", "flow.updated", {"before": before, "after": after})
        return self._out(flow, (await self._finished([flow.id])).get(flow.id, 0))

    async def remove(self, flow_id: UUID) -> None:
        """Take it away. Tasks that are under way go on to their end: they have stages of their own. The tasks
        that were set to repeat for it stop with it, and what arrives for its first agent is that agent's again."""
        # Its repeating tasks are locked before it, as the clock does that hands them out. The other way round
        # the two would wait for each other.
        await self._repeating(flow_id)
        flow = await self._locked(flow_id)
        flow.removed_at = utcnow()
        repeating = await self._repeating(flow_id)
        for schedule in repeating:
            self.journal.also("schedule.deleted", schedule.id)
            await self.session.delete(schedule)
        facts = {"before": await self._facts(flow), "stopped": [schedule.title for schedule in repeating]}
        await self._note(flow, "removed", "flow.removed", facts)

    async def _repeating(self, flow_id: UUID) -> Sequence[Schedule]:
        query = sa.select(Schedule).where(Schedule.company_id == self.company_id, Schedule.flow_id == flow_id)
        return (await self.session.scalars(query.order_by(Schedule.created_at).with_for_update())).all()

    async def _locked(self, flow_id: UUID) -> Flow:
        flow = await standing_flow(self.session, self.company_id, flow_id, lock=True)
        if flow is None:
            raise NotFoundError("This flow does not exist.")
        return flow

    async def _check(self, data: FlowIn, but: UUID | None = None) -> None:
        if await is_called(self.session, self.company_id, data.name, but):
            raise InvalidError(f"Another flow is already called {data.name}. Choose a different name.", field="name")
        agents = {agent.id for agent in await AgentRepository(self.session).list(self.company_id)}
        for stage in data.stages:
            if stage.agent_id not in agents:
                raise InvalidError(f"Choose an agent of this company for “{stage.name}”.", field="stages")

    async def _arrivals_for(self, data: FlowIn, but: UUID | None = None) -> UUID | None:
        """The agent whose arrivals start the flow. Refused when nothing could start it: a flow that says it
        starts by itself must do so."""
        if not data.takes_arrivals:
            return None
        agents = AgentRepository(self.session)
        agent = await agents.get(self.company_id, data.stages[0].agent_id)
        assert agent is not None  # checked before
        workflow = await agents.get_active_workflow(self.company_id, agent.id)
        if arrival_of(workflow.graph if workflow else None) is None:
            raise InvalidError(
                f"{agent.name} does not start when something arrives. Open the agent and choose what starts it, "
                "or let the flow start only when it is given a task.",
                field="takesArrivals",
            )
        # One at a time for each agent, so that two people who save at once are not both told yes.
        await self.session.execute(sa.select(Agent.id).where(Agent.id == agent.id).with_for_update(key_share=True))
        other = await flow_for_arrivals(self.session, self.company_id, agent.id)
        if other is not None and other.id != but:
            raise InvalidError(
                f"What arrives for {agent.name} already starts the flow “{other.name}”. It can start only one.",
                field="takesArrivals",
            )
        return agent.id

    async def _facts(self, flow: Flow) -> dict[str, Any]:
        """The flow as the audit log keeps it: with the agents' names."""
        names = {str(agent.id): agent.name for agent in await AgentRepository(self.session).list(self.company_id)}
        return {
            "name": flow.name,
            "purpose": flow.purpose,
            "takesArrivals": flow.arrivals_for is not None,
            "stages": [
                {
                    "name": stage["name"],
                    "agent": names.get(stage["agentId"]),
                    "leaves": stage["leaves"],
                    "looks": stage["looks"],
                    **self._check_facts(flow, stage.get("checks")),
                }
                for stage in flow.stages
            ],
        }

    @staticmethod
    def _check_facts(flow: Flow, checks: dict[str, Any] | None) -> dict[str, Any]:
        """Where the stage sends work back to, by name. Nothing for a stage that checks nothing."""
        return {"sendsBackTo": flow.stages[checks["backTo"]]["name"], "after": checks["after"]} if checks else {}

    async def _note(self, flow: Flow, did: str, topic: str, data: dict[str, Any]) -> None:
        await self.journal.record(
            ActivityType.AGENT,
            f"{self.journal.who} {did} the flow “{flow.name}”",
            topic=topic,
            entity_id=flow.id,
            data=data,
        )


def stored(data: FlowIn) -> list[dict[str, Any]]:
    return [stage.model_dump(mode="json", by_alias=True) for stage in data.stages]
