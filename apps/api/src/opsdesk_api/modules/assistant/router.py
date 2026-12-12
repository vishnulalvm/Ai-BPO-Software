from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request

from opsdesk_api.deps import SessionDep, require
from opsdesk_api.modules.identity.context import CompanyContext
from opsdesk_api.modules.identity.permissions import Permission

from .schemas import ChatChangeOut
from .service import ChangeService

router = APIRouter(tags=["chats"])

# The chat's owner. What the change itself needs is checked against their role when they confirm.
UsesChat = Annotated[CompanyContext, Depends(require(Permission.CHAT_USE))]


@router.post("/chats/{chat_id}/changes/{change_id}/confirm")
async def confirm_change(
    request: Request, chat_id: UUID, change_id: UUID, context: UsesChat, session: SessionDep
) -> ChatChangeOut:
    """Do a change the Opsdesk assistant proposed in one of your chats, as you. 403 when your role does not
    allow the change, 409 ``stale-change`` when what it is about changed since it was proposed, and whatever
    the change itself is refused with. Confirming a change that is done answers with it and does nothing."""
    change = await ChangeService(session, context).confirm(chat_id, change_id, request.app.state.connections)
    return ChatChangeOut.model_validate(change)


@router.post("/chats/{chat_id}/changes/{change_id}/dismiss")
async def dismiss_change(chat_id: UUID, change_id: UUID, context: UsesChat, session: SessionDep) -> ChatChangeOut:
    """Say no to a proposed change. It can no longer be confirmed. A change that is done stays done."""
    return ChatChangeOut.model_validate(await ChangeService(session, context).dismiss(chat_id, change_id))
