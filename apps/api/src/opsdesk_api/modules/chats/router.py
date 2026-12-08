from uuid import UUID

from fastapi import APIRouter

from opsdesk_api.core.errors import NotFoundError
from opsdesk_api.deps import CompanyContextDep, SessionDep

from .repository import ChatRepository
from .schemas import ChatDetail, ChatOut

router = APIRouter(tags=["chats"])


@router.get("/chats")
async def list_chats(context: CompanyContextDep, session: SessionDep) -> list[ChatOut]:
    """The signed-in person's chats in this company, most recent first. A chat is private to its owner."""
    chats = await ChatRepository(session).list_for_user(context.company_id, context.user.id)
    return [ChatOut.model_validate(chat) for chat in chats]


@router.get("/chats/{chat_id}")
async def get_chat(chat_id: UUID, context: CompanyContextDep, session: SessionDep) -> ChatDetail:
    chat = await ChatRepository(session).get(context.company_id, context.user.id, chat_id)
    if chat is None:
        raise NotFoundError("This chat does not exist.")
    return ChatDetail.model_validate(chat)
