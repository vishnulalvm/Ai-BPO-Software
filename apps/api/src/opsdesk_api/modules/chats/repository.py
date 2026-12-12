from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.orm import selectinload

from opsdesk_api.core.repository import Repository

from .models import Chat, ChatMessage


class ChatRepository(Repository):
    async def list_for_user(self, company_id: UUID, user_id: UUID) -> Sequence[Chat]:
        """The user's chats without messages, most recently updated first."""
        query = select(Chat).where(Chat.company_id == company_id, Chat.user_id == user_id)
        return (await self.session.scalars(query.order_by(Chat.updated_at.desc(), Chat.id))).all()

    async def get(self, company_id: UUID, user_id: UUID, chat_id: UUID) -> Chat | None:
        """One chat with its messages. A chat is private to its user."""
        query = select(Chat).where(Chat.company_id == company_id, Chat.user_id == user_id, Chat.id == chat_id)
        messages = selectinload(Chat.messages)
        return await self.session.scalar(
            query.options(messages.selectinload(ChatMessage.files), messages.selectinload(ChatMessage.changes))
        )

    async def lock(self, company_id: UUID, user_id: UUID, chat_id: UUID) -> Chat | None:
        """The chat without its messages, locked: two messages sent at once land one after the other."""
        query = select(Chat).where(Chat.company_id == company_id, Chat.user_id == user_id, Chat.id == chat_id)
        return await self.session.scalar(query.with_for_update().execution_options(populate_existing=True))

    async def remove(self, chat: Chat) -> None:
        """Delete the chat with one statement: the database removes its messages (ON DELETE CASCADE)."""
        await self.session.execute(delete(Chat).where(Chat.company_id == chat.company_id, Chat.id == chat.id))
        self.session.expunge(chat)
