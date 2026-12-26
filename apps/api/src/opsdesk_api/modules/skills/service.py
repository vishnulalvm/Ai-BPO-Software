"""A company's skills: guides for a kind of work, which its agents open when they need one.

People with ``agents.edit`` write, change and remove skills (``SkillService``), and give them to agents in
the builder (``AgentService``). An agent writes none and changes none. The runtime reads which skills an
agent has with ``skills_of`` and one guide with ``guide`` (``runtime/skills.py``).
"""

import builtins
from collections.abc import Sequence
from typing import Any
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import undefer

from opsdesk_api.core.db import check_version
from opsdesk_api.core.errors import ConflictError, InvalidError, NotFoundError
from opsdesk_api.core.ids import uuid7
from opsdesk_api.modules.activity.enums import ActivityType
from opsdesk_api.modules.activity.service import Journal
from opsdesk_api.modules.agents.models import AgentSkill
from opsdesk_api.modules.identity.context import CompanyContext

from .models import Skill
from .schemas import SkillCreate, SkillDetail, SkillOut, SkillUpdate

MAX_SKILLS = 100


async def skills_of(session: AsyncSession, company_id: UUID, agent_id: UUID) -> Sequence[Skill]:
    """The skills an agent has, without their guides, always in the same order: a prompt that begins the
    same way is cheaper to read again."""
    query = (
        sa.select(Skill)
        .join(AgentSkill, AgentSkill.skill_id == Skill.id)
        .where(Skill.company_id == company_id, AgentSkill.agent_id == agent_id)
        .order_by(Skill.name, Skill.id)
    )
    return (await session.scalars(query)).all()


async def guide(session: AsyncSession, company_id: UUID, agent_id: UUID, name: str) -> tuple[str, str] | None:
    """One of the agent's skills by its name, as (name, guide). None: it has no such skill (any more)."""
    query = (
        sa.select(Skill.name, Skill.body)
        .join(AgentSkill, AgentSkill.skill_id == Skill.id)
        .where(
            Skill.company_id == company_id,
            AgentSkill.agent_id == agent_id,
            sa.func.lower(Skill.name) == " ".join(name.split()).lower(),
        )
    )
    found = (await session.execute(query)).first()
    return (found.name, found.body) if found else None


class SkillService:
    """Reading and changing the skills as a person. Callers have checked ``agents.edit`` for a change."""

    def __init__(self, session: AsyncSession, context: CompanyContext) -> None:
        self.session = session
        self.company_id = context.company_id
        self.user_id = context.user.id
        self.journal = Journal(session, context)

    async def list(self) -> list[SkillOut]:
        query = (
            sa.select(Skill, sa.func.length(Skill.body))
            .where(Skill.company_id == self.company_id)
            .order_by(sa.func.lower(Skill.name), Skill.id)
        )
        rows = (await self.session.execute(query)).all()
        given = await self._given()
        return [self._out(skill, length, given.get(skill.id, [])) for skill, length in rows]

    async def get(self, skill_id: UUID) -> SkillDetail:
        return await self._detail(await self._skill(skill_id))

    async def _given(self) -> dict[UUID, builtins.list[UUID]]:
        """Which agents have which skill."""
        query = sa.select(AgentSkill.skill_id, AgentSkill.agent_id).where(AgentSkill.company_id == self.company_id)
        given: dict[UUID, builtins.list[UUID]] = {}
        for skill_id, agent_id in (await self.session.execute(query.order_by(AgentSkill.agent_id))).all():
            given.setdefault(skill_id, []).append(agent_id)
        return given

    @staticmethod
    def _out(skill: Skill, length: int, agent_ids: Sequence[UUID]) -> SkillOut:
        return SkillOut(
            id=skill.id,
            name=skill.name,
            description=skill.description,
            length=length,
            agent_ids=list(agent_ids),
            updated_at=skill.updated_at,
            version=skill.version,
        )

    async def _detail(self, skill: Skill) -> SkillDetail:
        given = await self._given()
        out = self._out(skill, len(skill.body), given.get(skill.id, []))
        return SkillDetail(**out.model_dump(), body=skill.body)

    async def _skill(self, skill_id: UUID, *, lock: bool = False) -> Skill:
        query = sa.select(Skill).where(Skill.company_id == self.company_id, Skill.id == skill_id)
        skill = await self.session.scalar(
            (query.with_for_update() if lock else query).options(undefer(Skill.body)),
            execution_options={"populate_existing": True},
        )
        if skill is None:
            raise NotFoundError("This skill does not exist.")
        return skill

    async def _check_name(self, name: str, *, except_id: UUID | None = None) -> None:
        query = sa.select(Skill.id).where(
            Skill.company_id == self.company_id, sa.func.lower(Skill.name) == name.lower()
        )
        if except_id is not None:
            query = query.where(Skill.id != except_id)
        if await self.session.scalar(query.limit(1)) is not None:
            raise InvalidError(f"Another skill is already called {name}. Choose a different name.", field="name")

    async def _record(self, did: str, topic: str, skill: Skill, data: dict[str, Any]) -> None:
        await self.journal.record(
            ActivityType.AGENT, f"{self.journal.who} {did} “{skill.name}”", topic=topic, entity_id=skill.id, data=data
        )

    async def create(self, data: SkillCreate) -> SkillDetail:
        count = sa.select(sa.func.count()).select_from(Skill).where(Skill.company_id == self.company_id)
        if (await self.session.scalar(count) or 0) >= MAX_SKILLS:
            raise ConflictError(f"A company has {MAX_SKILLS} skills at most. Remove one first.")
        name = " ".join(data.name.split())
        await self._check_name(name)
        skill = Skill(
            id=uuid7(),
            company_id=self.company_id,
            name=name,
            description=data.description,
            body=data.body,
            created_by_id=self.user_id,
        )
        self.session.add(skill)
        await self.session.flush()
        await self._record("added the skill", "skill.created", skill, _facts(skill))
        return await self._detail(skill)

    async def update(self, skill_id: UUID, data: SkillUpdate) -> SkillDetail:
        skill = await self._skill(skill_id, lock=True)
        check_version(skill, data.version, "This skill")
        before = _facts(skill)
        if data.name is not None:
            name = " ".join(data.name.split())
            await self._check_name(name, except_id=skill.id)
            skill.name = name
        if data.description is not None:
            skill.description = data.description
        if data.body is not None:
            skill.body = data.body
        await self.session.flush()
        await self._record("changed the skill", "skill.updated", skill, {"before": before, "after": _facts(skill)})
        return await self._detail(skill)

    async def delete(self, skill_id: UUID) -> None:
        """Remove a skill. The agents that had it go on without it, from their next step."""
        skill = await self._skill(skill_id, lock=True)
        await self._record("removed the skill", "skill.deleted", skill, _facts(skill))
        await self.session.delete(skill)
        await self.session.flush()


# How much of a guide an audit entry keeps. The log says what changed; it is not where guides are stored.
KEPT_CHARS = 2000


def _facts(skill: Skill) -> dict[str, Any]:
    return {
        "name": skill.name,
        "description": skill.description,
        "guide": skill.body[:KEPT_CHARS],
        "guideLength": len(skill.body),
    }
