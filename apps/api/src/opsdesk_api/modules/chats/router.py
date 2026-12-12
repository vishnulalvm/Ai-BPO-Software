from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response, status

from opsdesk_api.core.errors import NotFoundError
from opsdesk_api.deps import CompanyContextDep, SessionDep, require
from opsdesk_api.modules.identity.context import CompanyContext
from opsdesk_api.modules.identity.permissions import Permission
from opsdesk_api.modules.system.idempotency import IdempotencyDep, Reply

from .replies import Replies
from .repository import ChatRepository
from .schemas import ChatDetail, ChatMessageOut, ChatOut, ChatRename, ChatSend, ChatSentOut
from .service import ChatService

router = APIRouter(tags=["chats"])

UsesChat = Annotated[CompanyContext, Depends(require(Permission.CHAT_USE))]


def write(request: Request, context: CompanyContext, *answers: UUID) -> None:
    """Have this process write the answers once the request is over. An answer that is already being
    written (the same request sent twice) is left alone."""
    replies: Replies = request.app.state.replies
    for answer in answers:
        replies.start(context.company_id, context.user.id, answer)


async def _send(
    request: Request,
    chat_id: UUID | None,
    body: ChatSend,
    context: CompanyContext,
    session: SessionDep,
    idempotency: IdempotencyDep,
) -> Reply:
    answers: list[UUID] = []

    async def work() -> ChatSentOut:
        sent = await ChatService(session, context, at_once=request.app.state.settings.chat_answers_at_once).send(
            chat_id,
            text=body.text,
            agent_ids=body.agent_ids,
            files=body.files,
            relay=body.mode == "relay",
            designer=body.designer,
            assistant=body.assistant,
            about_task=body.task_id,
        )
        answers.extend(answer.id for answer in sent.answers)
        return ChatSentOut(
            chat=ChatOut.model_validate(sent.chat),
            messages=[ChatMessageOut.model_validate(message) for message in sent.messages],
        )

    reply = await idempotency.run(work, status_code=status.HTTP_201_CREATED)
    write(request, context, *answers)
    return reply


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
async def start_chat(
    request: Request, body: ChatSend, context: UsesChat, session: SessionDep, idempotency: IdempotencyDep
) -> Reply:
    """Start a chat with a first message. The reply holds the message and an empty answer for each agent
    that will write one; the answers follow over the event stream."""
    return await _send(request, None, body, context, session, idempotency)


@router.post("/chats/{chat_id}/messages", status_code=status.HTTP_201_CREATED, response_model=ChatSentOut)
async def send_message(
    request: Request,
    chat_id: UUID,
    body: ChatSend,
    context: UsesChat,
    session: SessionDep,
    idempotency: IdempotencyDep,
) -> Reply:
    """Add a message to one of your chats. The reply holds only what this request added."""
    return await _send(request, chat_id, body, context, session, idempotency)


@router.post("/chats/{chat_id}/messages/{message_id}/stop")
async def stop_answer(chat_id: UUID, message_id: UUID, context: UsesChat, session: SessionDep) -> ChatMessageOut:
    """Stop an answer that is being written. What was written stays, and so does a task the agent has
    already created. Stopping an answer that is not being written changes nothing."""
    message = await ChatService(session, context).stop(chat_id, message_id)
    return ChatMessageOut.model_validate(message)


@router.post("/chats/{chat_id}/messages/{message_id}/retry")
async def retry_answer(
    request: Request, chat_id: UUID, message_id: UUID, context: UsesChat, session: SessionDep
) -> ChatMessageOut:
    """Ask again for an answer that failed or was stopped. 409 when it is finished, is being written, or
    has already created a task."""
    at_once = request.app.state.settings.chat_answers_at_once
    message = await ChatService(session, context, at_once=at_once).retry(chat_id, message_id)
    out = ChatMessageOut.model_validate(message)
    write(request, context, message.id)
    return out


@router.patch("/chats/{chat_id}")
async def rename_chat(chat_id: UUID, body: ChatRename, context: UsesChat, session: SessionDep) -> ChatOut:
    """Give one of your chats another title."""
    return ChatOut.model_validate(await ChatService(session, context).rename(chat_id, body.title))


@router.delete("/chats/{chat_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_chat(chat_id: UUID, context: UsesChat, session: SessionDep) -> Response:
    """Delete one of your chats. The tasks it created stay."""
    await ChatService(session, context).delete(chat_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
