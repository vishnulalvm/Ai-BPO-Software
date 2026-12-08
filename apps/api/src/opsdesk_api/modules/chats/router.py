from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Response, status

from opsdesk_api.core.errors import NotFoundError
from opsdesk_api.deps import CompanyContextDep, SessionDep, require
from opsdesk_api.modules.identity.context import CompanyContext
from opsdesk_api.modules.identity.permissions import Permission
from opsdesk_api.modules.system.idempotency import IdempotencyDep, Reply
from opsdesk_api.modules.tasks.schemas import TaskDetail

from .repository import ChatRepository
from .schemas import ChatDetail, ChatMessageOut, ChatOut, ChatSend, ChatSentOut
from .service import ChatSent, ChatService

router = APIRouter(tags=["chats"])

UsesChat = Annotated[CompanyContext, Depends(require(Permission.CHAT_USE))]


def chat_sent_out(sent: ChatSent) -> ChatSentOut:
    return ChatSentOut(
        chat=ChatOut.model_validate(sent.chat),
        messages=[ChatMessageOut.model_validate(message) for message in sent.messages],
        tasks=[TaskDetail.model_validate(task) for task in sent.tasks],
    )


async def _send(
    chat_id: UUID | None, body: ChatSend, context: CompanyContext, session: SessionDep, idempotency: IdempotencyDep
) -> Reply:
    async def work() -> ChatSentOut:
        sent = await ChatService(session, context).send(
            chat_id,
            text=body.text,
            agent_ids=body.agent_ids,
            attachments=body.attachments,
            relay=body.mode == "relay",
        )
        return chat_sent_out(sent)

    return await idempotency.run(work, status_code=status.HTTP_201_CREATED)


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


@router.post("/chats", status_code=status.HTTP_201_CREATED, response_model=ChatSentOut)
async def start_chat(body: ChatSend, context: UsesChat, session: SessionDep, idempotency: IdempotencyDep) -> Reply:
    """Start a chat with a first message. Each agent named gets a task and answers that it has it."""
    return await _send(None, body, context, session, idempotency)


@router.post("/chats/{chat_id}/messages", status_code=status.HTTP_201_CREATED, response_model=ChatSentOut)
async def send_message(
    chat_id: UUID, body: ChatSend, context: UsesChat, session: SessionDep, idempotency: IdempotencyDep
) -> Reply:
    """Add a message to one of your chats. The reply holds only what this request added."""
    return await _send(chat_id, body, context, session, idempotency)


@router.delete("/chats/{chat_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_chat(chat_id: UUID, context: UsesChat, session: SessionDep) -> Response:
    """Delete one of your chats. The tasks it created stay."""
    await ChatService(session, context).delete(chat_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
