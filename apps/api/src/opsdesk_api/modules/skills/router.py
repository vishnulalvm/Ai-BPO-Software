from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Response, status

from opsdesk_api.deps import CompanyContextDep, SessionDep, require
from opsdesk_api.modules.identity.context import CompanyContext
from opsdesk_api.modules.identity.permissions import Permission

from .schemas import SkillCreate, SkillDetail, SkillList, SkillUpdate
from .service import MAX_SKILLS, SkillService

router = APIRouter(prefix="/skills", tags=["skills"])

# A skill tells agents what to do, like their settings: the same people may change it.
EditsSkills = Annotated[CompanyContext, Depends(require(Permission.AGENTS_EDIT))]


@router.get("")
async def list_skills(context: CompanyContextDep, session: SessionDep) -> SkillList:
    """The company's skills, by name. An agent has the ones it is given (``skills`` of the agent)."""
    return SkillList(items=await SkillService(session, context).list(), limit=MAX_SKILLS)


@router.get("/{skill_id}")
async def get_skill(skill_id: UUID, context: CompanyContextDep, session: SessionDep) -> SkillDetail:
    """One skill, with its guide."""
    return await SkillService(session, context).get(skill_id)


@router.post("", status_code=status.HTTP_201_CREATED)
async def add_skill(body: SkillCreate, context: EditsSkills, session: SessionDep) -> SkillDetail:
    """Write a skill. No agent has it until it is given to one (PATCH /agents/{id})."""
    return await SkillService(session, context).create(body)


@router.patch("/{skill_id}")
async def change_skill(skill_id: UUID, body: SkillUpdate, context: EditsSkills, session: SessionDep) -> SkillDetail:
    """Agents that have it read the new words from their next step on."""
    return await SkillService(session, context).update(skill_id, body)


@router.delete("/{skill_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_skill(skill_id: UUID, context: EditsSkills, session: SessionDep) -> Response:
    await SkillService(session, context).delete(skill_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
