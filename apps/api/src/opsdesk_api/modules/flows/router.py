from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Response, status

from opsdesk_api.deps import CompanyContextDep, SessionDep, require
from opsdesk_api.modules.identity.context import CompanyContext
from opsdesk_api.modules.identity.permissions import Permission
from opsdesk_api.modules.system.idempotency import IdempotencyDep, Reply

from .schemas import FlowIn, FlowOut, FlowUpdate
from .service import FlowService

router = APIRouter(prefix="/flows", tags=["flows"])

# A flow says which agent works on what, and where a person looks: the people who set agents up make them.
EditsFlows = Annotated[CompanyContext, Depends(require(Permission.AGENTS_EDIT))]


@router.get("")
async def list_flows(context: CompanyContextDep, session: SessionDep) -> list[FlowOut]:
    """The company's flows, by name."""
    return await FlowService(session, context).list()


@router.post("", status_code=status.HTTP_201_CREATED, response_model=FlowOut)
async def create_flow(body: FlowIn, context: EditsFlows, session: SessionDep, idempotency: IdempotencyDep) -> Reply:
    """Draw up a flow: 2 to 10 stages in a straight line, each done by an agent. Give it work with
    `POST /tasks` and its id."""

    async def work() -> FlowOut:
        return await FlowService(session, context).create(body)

    return await idempotency.run(work, status_code=status.HTTP_201_CREATED)


@router.put("/{flow_id}")
async def change_flow(flow_id: UUID, body: FlowUpdate, context: EditsFlows, session: SessionDep) -> FlowOut:
    """Change a flow. Only tasks that start later follow it: one that is under way keeps the stages it has."""
    return await FlowService(session, context).update(flow_id, body, body.version)


@router.delete("/{flow_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_flow(flow_id: UUID, context: EditsFlows, session: SessionDep) -> Response:
    """Take a flow away. Its tasks stay, and those that are under way go on to their end."""
    await FlowService(session, context).remove(flow_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
