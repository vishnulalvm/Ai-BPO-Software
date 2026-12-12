"""Keeping what the Opsdesk assistant proposes, and doing it when the person confirms.

The assistant's tools call ``propose``: a row and nothing else. The person reads the card under the answer and
confirms or dismisses it. ``confirm`` does the change as that person, in one transaction with the row's new
status, so a change is done once however often the button is pressed.
"""

from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from opsdesk_api.core.db import utcnow
from opsdesk_api.core.errors import ConflictError, ForbiddenError, NotFoundError
from opsdesk_api.modules.chats.repository import ChatRepository
from opsdesk_api.modules.identity.context import CompanyContext
from opsdesk_api.modules.integrations.service import Connections
from opsdesk_api.modules.system.outbox import emit

from .changes import NEEDS, Draft, apply
from .enums import ChangeStatus
from .models import ChatChange

# How many changes one answer may propose. More than a person reads before they confirm is too many.
MAX_PER_ANSWER = 6


class TooManyChangesError(Exception):
    """The answer has proposed as many changes as one answer may."""


class ChangeService:
    def __init__(self, session: AsyncSession, context: CompanyContext) -> None:
        self.session = session
        self.context = context
        self.company_id = context.company_id

    def _tell(self, chat_id: UUID) -> None:
        """For the person's other windows: the chat's messages carry their changes."""
        emit(self.session, self.company_id, "chat.message", only_user=self.context.user.id, id=str(chat_id))

    async def propose(self, chat_id: UUID, message_id: UUID, draft: Draft) -> ChatChange:
        """Keep a change the assistant proposes with the answer it is writing. Nothing is changed.

        Proposing the same change twice with one answer keeps one. Raises ``TooManyChangesError`` when the
        answer already has ``MAX_PER_ANSWER``.
        """
        query = sa.select(ChatChange).where(
            ChatChange.company_id == self.company_id, ChatChange.message_id == message_id
        )
        proposed = (await self.session.scalars(query.order_by(ChatChange.created_at, ChatChange.id))).all()
        same = next((row for row in proposed if (row.kind, row.payload) == (draft.kind, draft.payload)), None)
        if same is not None:
            return same
        if len(proposed) >= MAX_PER_ANSWER:
            raise TooManyChangesError
        change = ChatChange(
            company_id=self.company_id,
            chat_id=chat_id,
            message_id=message_id,
            user_id=self.context.user.id,
            kind=draft.kind,
            title=draft.title,
            lines=draft.lines,
            payload=draft.payload,
            target_kind=draft.target[0] if draft.target else None,
            target_id=draft.target[1] if draft.target else None,
            created_at=utcnow(),
        )
        self.session.add(change)
        await self.session.flush()
        return change

    async def _locked(self, chat_id: UUID, change_id: UUID) -> ChatChange:
        # A chat is its owner's: nobody else finds it, so nobody else confirms what was proposed in it.
        chat = await ChatRepository(self.session).lock(self.company_id, self.context.user.id, chat_id)
        if chat is None:
            raise NotFoundError("This chat does not exist.")
        query = sa.select(ChatChange).where(
            ChatChange.company_id == self.company_id, ChatChange.chat_id == chat.id, ChatChange.id == change_id
        )
        change = await self.session.scalar(query.with_for_update())
        if change is None:
            raise NotFoundError("This proposed change does not exist.")
        return change

    async def confirm(self, chat_id: UUID, change_id: UUID, connections: Connections) -> ChatChange:
        """Do the change, as the person who confirms. Confirming one that is done changes nothing more."""
        change = await self._locked(chat_id, change_id)
        if change.status is ChangeStatus.DONE:
            return change
        if change.status is ChangeStatus.DISMISSED:
            raise ConflictError("You dismissed this change. Ask the assistant again to have it proposed anew.")
        needed = NEEDS[change.kind]
        if not self.context.can(needed):
            raise ForbiddenError("Your role does not allow this change.", permission=needed.value)
        done = await apply(self.session, self.context, change.kind, change.payload, connections)
        change.status, change.result, change.decided_at = ChangeStatus.DONE, done.result, utcnow()
        if done.target is not None:
            change.target_kind, change.target_id = done.target
        self._tell(chat_id)
        await self.session.flush()
        return change

    async def dismiss(self, chat_id: UUID, change_id: UUID) -> ChatChange:
        """Say no to a proposed change. One that is done stays done."""
        change = await self._locked(chat_id, change_id)
        if change.status is ChangeStatus.PROPOSED:
            change.status, change.decided_at = ChangeStatus.DISMISSED, utcnow()
            self._tell(chat_id)
            await self.session.flush()
        return change
