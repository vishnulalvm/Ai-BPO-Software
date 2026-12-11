from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends

from opsdesk_api.deps import CompanyContextDep, SessionDep, require
from opsdesk_api.modules.identity.context import CompanyContext
from opsdesk_api.modules.identity.permissions import Permission

from .schemas import ImprovementDecision, ImprovementList, ImprovementOut
from .service import ImprovementService

router = APIRouter(prefix="/improvements", tags=["improvements"])

# Accepting may change an agent, and the others are about how agents are set up: the same people decide.
Decides = Annotated[CompanyContext, Depends(require(Permission.AGENTS_EDIT))]


@router.get("")
async def list_improvements(context: CompanyContextDep, session: SessionDep) -> ImprovementList:
    """What the company's agents said should change: what waits for a decision, and the newest decided."""
    return ImprovementList(items=await ImprovementService(session, context).list())


@router.post("/{improvement_id}/decision")
async def decide_improvement(
    improvement_id: UUID, body: ImprovementDecision, context: Decides, session: SessionDep
) -> ImprovementOut:
    """Accept or reject a suggestion. Accepting one that comes with new instructions for its agent puts
    them in place: name the agent's version you read (409 when the agent changed since). 409 when the
    suggestion was decided already."""
    return await ImprovementService(session, context).decide(
        improvement_id, accept=body.accept, comment=body.comment, agent_version=body.agent_version
    )
