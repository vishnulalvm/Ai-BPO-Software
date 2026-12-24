"""A person's side of a chat: sending a message, stopping an answer, asking for it again, renaming, deleting.

Sending saves the message and, for each agent that will answer, an answer that is still empty and
"writing". All of it is one transaction. The answers themselves are written after the request has ended
(``replies.Replies``), because a model takes seconds and a request must not.
"""

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import timedelta
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from sqlalchemy.orm.attributes import set_committed_value

from opsdesk_api.core.db import utcnow
from opsdesk_api.core.errors import ConflictError, ForbiddenError, InvalidError, NotFoundError, TooManyError
from opsdesk_api.modules.agents.models import Agent
from opsdesk_api.modules.agents.repository import AgentRepository
from opsdesk_api.modules.assistant.enums import ChangeStatus
from opsdesk_api.modules.assistant.models import ChatChange
from opsdesk_api.modules.files.models import Attachment, File
from opsdesk_api.modules.files.service import attach, claim_files, take_off
from opsdesk_api.modules.identity.context import CompanyContext
from opsdesk_api.modules.identity.permissions import Permission
from opsdesk_api.modules.system.outbox import emit
from opsdesk_api.modules.tasks.repository import TaskRepository

from .enums import ChatRole, ChatState
from .models import LOST_AFTER, Chat, ChatMessage
from .repository import ChatRepository

TASK_TITLE_MAX = 80
CHAT_TITLE_MAX = 48


def shorten(text: str, limit: int) -> str:
    return text if len(text) <= limit else f"{text[: limit - 3]}…"


def title_of(text: str, files: Sequence[str]) -> str:
    """The first line of the message, or the first file's name when there are no words."""
    lines = text.strip().splitlines()
    return shorten(lines[0].strip() if lines else "", TASK_TITLE_MAX) or (files[0] if files else "New chat")


@dataclass
class ChatSent:
    chat: Chat
    # The person's message and the agents' answers (still empty), oldest first.
    messages: list[ChatMessage] = field(default_factory=list)

    @property
    def answers(self) -> list[ChatMessage]:
        return [message for message in self.messages if message.role is ChatRole.AGENT]


class ChatService:
    def __init__(self, session: AsyncSession, context: CompanyContext, *, at_once: int | None = None) -> None:
        self.session = session
        self.context = context
        self.chats = ChatRepository(session)
        # How many answers may be written for the company at the same time. None: as many as are asked for.
        self.at_once = at_once

    async def _room_for(self, more: int) -> None:
        """Refuse when the company's agents are already writing as many answers as it may have at once.
        Each answer is a model call that somebody pays for; a person who waits a moment loses nothing."""
        if self.at_once is None:
            return
        writing = await self.session.scalar(
            sa.select(sa.func.count())
            .select_from(ChatMessage)
            .where(
                ChatMessage.company_id == self.context.company_id,
                ChatMessage.state == ChatState.WRITING,
                # One that was lost with its process is not being written.
                sa.func.coalesce(ChatMessage.writing_since, ChatMessage.at) > utcnow() - LOST_AFTER,
            )
        )
        if (writing or 0) + more > self.at_once:
            raise TooManyError(
                f"Your agents are writing {writing} answers right now. Wait until one is finished, then send again."
            )

    def _tell(self, chat: Chat) -> None:
        """For the person's other windows. Nobody else can read the chat, so nobody else is told."""
        emit(self.session, chat.company_id, "chat.message", only_user=self.context.user.id, id=str(chat.id))

    async def _locked(self, chat_id: UUID) -> Chat:
        chat = await self.chats.lock(self.context.company_id, self.context.user.id, chat_id)
        if chat is None:
            raise NotFoundError("This chat does not exist.")
        return chat

    async def send(
        self,
        chat_id: UUID | None,
        *,
        text: str,
        agent_ids: Sequence[UUID],
        files: Sequence[UUID] = (),
        relay: bool = False,
        designer: bool = False,
        assistant: bool = False,
        about_task: UUID | None = None,
    ) -> ChatSent:
        """Add the message to the chat (a new one when ``chat_id`` is None), with an empty answer for every
        agent that will write one.

        ``relay``: the agents work one after another. Only the first answers; a task it creates goes on to
        the others. Otherwise each agent answers for itself.

        ``designer``: the message is for the team designer, which answers alone. What it proposes becomes
        agents, so only people who may add agents write to it.

        ``assistant``: the message names no agent, so the Opsdesk assistant answers, alone. Everyone who may
        chat may write to it: what it reads every member may read, and what it proposes is done only when
        the person confirms it and their role allows it.

        ``about_task``: the task the person chose to write about. Everyone in a company may read its tasks.
        """
        company_id, user_id = self.context.company_id, self.context.user.id
        if designer and not self.context.can(Permission.AGENTS_EDIT):
            raise ForbiddenError(
                "Only admins and owners can ask the team designer for a team.", permission=Permission.AGENTS_EDIT.value
            )
        enabled = {agent.id: agent for agent in await AgentRepository(self.session).list(company_id) if agent.enabled}
        agents: list[Agent] = []
        for agent_id in dict.fromkeys(agent_ids):
            if agent_id not in enabled:
                raise InvalidError("Every agent you message must exist and be switched on.", field="agentIds")
            agents.append(enabled[agent_id])
        relay = relay and len(agents) > 1
        await self._room_for(1 if relay or designer or assistant else len(agents))
        if about_task is not None and await TaskRepository(self.session).get(company_id, about_task) is None:
            raise InvalidError("That task no longer exists. Send your message without it.", field="taskId")
        attached = await claim_files(self.session, company_id, user_id, files)

        if chat_id is None:
            title = shorten(title_of(text, [file.name for file in attached]), CHAT_TITLE_MAX)
            chat = await self.chats.add(Chat(company_id=company_id, user_id=user_id, title=title))
        else:
            chat = await self._locked(chat_id)

        now = utcnow()
        asked = ChatMessage(
            company_id=company_id,
            chat_id=chat.id,
            at=now,
            role=ChatRole.USER,
            text=text.strip(),
            agent_ids=[agent.id for agent in agents],
            relay=relay,
            designer=designer,
            assistant=assistant,
            about_task_id=about_task,
        )
        self.session.add(asked)
        await self.session.flush()
        attach(self.session, attached, message_id=asked.id)
        set_committed_value(asked, "files", attached)
        set_committed_value(asked, "changes", [])
        sent = ChatSent(chat, [asked])
        # The designer and the assistant are no agents: their answer names none.
        writers: Sequence[Agent | None] = [None] if designer or assistant else agents[:1] if relay else agents
        for place, agent in enumerate(writers, start=1):
            answer = ChatMessage(
                company_id=company_id,
                chat_id=chat.id,
                # In the order the agents were named, after the message they answer.
                at=now + timedelta(microseconds=place),
                role=ChatRole.AGENT,
                text="",
                agent_id=agent.id if agent else None,
                designer=designer and agent is None,
                assistant=assistant and agent is None,
                reply_to=asked.id,
                state=ChatState.WRITING,
                writing_since=now,
            )
            self.session.add(answer)
            set_committed_value(answer, "files", [])
            set_committed_value(answer, "changes", [])
            sent.messages.append(answer)

        chat.updated_at = now
        self._tell(chat)
        await self.session.flush()
        return sent

    async def _answer(self, chat: Chat, message_id: UUID) -> ChatMessage:
        message = await self.session.scalar(
            sa.select(ChatMessage)
            .where(
                ChatMessage.company_id == chat.company_id,
                ChatMessage.chat_id == chat.id,
                ChatMessage.id == message_id,
                ChatMessage.role == ChatRole.AGENT,
            )
            .options(selectinload(ChatMessage.files), selectinload(ChatMessage.changes))
            .execution_options(populate_existing=True)
        )
        if message is None:
            raise NotFoundError("This answer does not exist.")
        return message

    async def stop(self, chat_id: UUID, message_id: UUID) -> ChatMessage:
        """Stop an answer that is being written. What was written so far stays; a task the agent has
        already created stays too. The process that writes it notices within a second."""
        chat = await self._locked(chat_id)
        message = await self._answer(chat, message_id)
        if message.state is ChatState.WRITING and not message.lost:
            message.state, message.done_at = ChatState.STOPPED, utcnow()
            self._tell(chat)
            await self.session.flush()
        return message

    async def retry(self, chat_id: UUID, message_id: UUID) -> ChatMessage:
        """Ask again for an answer that failed or was stopped. It is written anew, in the same place."""
        chat = await self._locked(chat_id)
        message = await self._answer(chat, message_id)
        if message.state is ChatState.DONE:
            raise ConflictError("This answer is finished. Send a new message to ask again.")
        if message.state is ChatState.WRITING and not message.lost:
            raise ConflictError("This answer is being written right now.")
        if message.task_id is not None:
            # Written again, the answer could create the same task a second time.
            raise ConflictError("This answer already created a task. Send a new message to ask for more.")
        agent = await AgentRepository(self.session).get(chat.company_id, message.agent_id) if message.agent_id else None
        if not (message.designer or message.assistant) and (agent is None or not agent.enabled):
            raise InvalidError("This agent no longer exists or is switched off. Send your message to another agent.")
        await self._room_for(1)
        # Written again, the assistant proposes anew: what it proposed before and nobody answered goes.
        await self.session.execute(
            sa.delete(ChatChange).where(
                ChatChange.company_id == chat.company_id,
                ChatChange.message_id == message.id,
                ChatChange.status == ChangeStatus.PROPOSED,
            )
        )
        # So do the files it created: it creates them again if they are still wanted.
        made = (
            sa.select(File).join(Attachment, Attachment.file_id == File.id).where(Attachment.message_id == message.id)
        )
        for file in (await self.session.scalars(made)).all():
            await take_off(self.session, file, message_id=message.id)
        now = utcnow()
        message.state, message.text = ChatState.WRITING, ""
        message.writing_since, message.claimed = now, False
        message.done_at, message.steps = None, []
        chat.updated_at = now
        self._tell(chat)
        await self.session.flush()
        return await self._answer(chat, message.id)

    async def rename(self, chat_id: UUID, title: str) -> Chat:
        chat = await self._locked(chat_id)
        if chat.title != title:
            chat.title = title
            self._tell(chat)
            await self.session.flush()
        return chat

    async def delete(self, chat_id: UUID) -> None:
        """Delete the chat and its messages. The tasks it created stay. An answer that is being written
        stops: its message is gone."""
        chat = await self._locked(chat_id)
        # No line in the company's activity feed: a chat is private to its owner.
        user_id = self.context.user.id
        emit(self.session, chat.company_id, "chat.deleted", only_user=user_id, id=str(chat.id), actor=str(user_id))
        await self.chats.remove(chat)
