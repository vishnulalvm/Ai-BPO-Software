from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends

from opsdesk_api.deps import SessionDep, require
from opsdesk_api.modules.identity.context import CompanyContext
from opsdesk_api.modules.identity.permissions import Permission
from opsdesk_api.modules.system.idempotency import IdempotencyDep, Reply

from .schemas import TeamPlanApprove, TeamPlanOut, TeamPlanUpdate
from .service import TeamService, plan_out

router = APIRouter(prefix="/team-plans", tags=["team plans"])

# A plan becomes agents: the people who may add agents read, change and approve it.
EditsAgents = Annotated[CompanyContext, Depends(require(Permission.AGENTS_EDIT))]


@router.get("/{plan_id}")
async def get_plan(plan_id: UUID, context: EditsAgents, session: SessionDep) -> TeamPlanOut:
    """A team the team designer proposed in a chat: how it understood the company, and the agents it proposes."""
    return plan_out(await TeamService(session, context).get(plan_id))


@router.patch("/{plan_id}")
async def change_plan(plan_id: UUID, body: TeamPlanUpdate, context: EditsAgents, session: SessionDep) -> TeamPlanOut:
    """Change a proposed team before its agents are created. 409 ``stale-version`` when it changed since
    you read it (the designer proposed again, or someone else edited it)."""
    return plan_out(await TeamService(session, context).update(plan_id, body.version, body.proposal))


@router.post("/{plan_id}/create", response_model=TeamPlanOut)
async def create_team(
    plan_id: UUID, body: TeamPlanApprove, context: EditsAgents, session: SessionDep, idempotency: IdempotencyDep
) -> Reply:
    """Approve the plan and create the agents it includes: all of them, or none when one cannot be created
    (a name that is taken). Only the version you read is approved: 409 when the plan changed since."""

    async def work() -> TeamPlanOut:
        return plan_out(await TeamService(session, context).create(plan_id, body.version))

    return await idempotency.run(work)
