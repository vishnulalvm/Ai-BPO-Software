"""Sending a message to agents. Until agents converse (Phase 10), a message becomes a task for each agent it
names, and each agent answers with one line that says so. All of it is one transaction."""

from collections.abc import Sequence
from dataclasses import dataclass, field
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from opsdesk_api.core.errors import InvalidError, NotFoundError
from opsdesk_api.modules.agents.models import Agent
from opsdesk_api.modules.identity.context import CompanyContext
from opsdesk_api.modules.system.outbox import emit
from opsdesk_api.modules.tasks.models import Task
from opsdesk_api.modules.tasks.service import NewTask, TaskService

from .enums import ChatRole
from .models import Chat, ChatMessage
from .repository import ChatRepository

TASK_TITLE_MAX = 80
CHAT_TITLE_MAX = 48


def shorten(text: str, limit: int) -> str:
    return text if len(text) <= limit else f"{text[: limit - 3]}…"


def title_of(text: str, attachments: Sequence[str]) -> str:
    """The first line of the message, or the first file's name when there are no words."""
    lines = text.strip().splitlines()
    return shorten(lines[0].strip() if lines else "", TASK_TITLE_MAX) or (attachments[0] if attachments else "New task")


def listed(names: Sequence[str]) -> str:
    return f"{', '.join(names[:-1])} and then {names[-1]}" if len(names) > 1 else names[0]


@dataclass
class ChatSent:
    chat: Chat
    # The person's message and the agents' replies, oldest first.
    messages: list[ChatMessage] = field(default_factory=list)
    tasks: list[Task] = field(default_factory=list)


class ChatService:
    def __init__(self, session: AsyncSession, context: CompanyContext) -> None:
        self.session = session
        self.context = context
        self.chats = ChatRepository(session)
        self.tasks = TaskService(session, context)

    async def send(
        self,
        chat_id: UUID | None,
        *,
        text: str,
        agent_ids: Sequence[UUID],
        attachments: Sequence[str] = (),
        relay: bool = False,
    ) -> ChatSent:
        """Add the message to the chat (a new one when ``chat_id`` is None) and queue the work it asks for.

        ``relay``: one task that the agents work on in turn. Otherwise each agent gets its own task.
        """
        company_id, user_id = self.context.company_id, self.context.user.id
        enabled = await self.tasks.enabled_agents()
        agents: list[Agent] = []
        for agent_id in dict.fromkeys(agent_ids):
            if agent_id not in enabled:
                raise InvalidError("Every agent you message must exist and be switched on.", field="agentIds")
            agents.append(enabled[agent_id])
        title = title_of(text, attachments)

        if chat_id is None:
            chat = await self.chats.add(
                Chat(company_id=company_id, user_id=user_id, title=shorten(title, CHAT_TITLE_MAX))
            )
        else:
            found = await self.chats.lock(company_id, user_id, chat_id)
            if found is None:
                raise NotFoundError("This chat does not exist.")
            chat = found

        sent = ChatSent(chat)

        def say(role: ChatRole, text: str, **values: object) -> None:
            message = ChatMessage(
                company_id=company_id, chat_id=chat.id, at=self.tasks.now(), role=role, text=text, **values
            )
            self.session.add(message)
            sent.messages.append(message)

        async def queue(agent: Agent, route: Sequence[UUID] = ()) -> Task:
            task = await self.tasks.create(
                NewTask(
                    title=title,
                    description=text.strip(),
                    agent_id=agent.id,
                    route=route,
                    documents=attachments,
                    channel="Chat",
                )
            )
            sent.tasks.append(task)
            return task

        say(ChatRole.USER, text.strip(), agent_ids=[agent.id for agent in agents])
        if relay and len(agents) > 1:
            first, rest = agents[0], agents[1:]
            task = await queue(first, [agent.id for agent in rest])
            reply = f"Got it. I'll do my part first, then hand it to {listed([agent.name for agent in rest])}."
            say(ChatRole.AGENT, reply, agent_id=first.id, task_id=task.id)
        else:
            files = ""
            if attachments:
                which = "the attached file" if len(attachments) == 1 else f"the {len(attachments)} attached files"
                files = f" I'll work from {which}."
            for agent in agents:
                task = await queue(agent)
                reply = (
                    f"I'm paused right now, so I've queued this and will start when I'm resumed.{files}"
                    if agent.paused
                    else f"Got it. I've added this to my queue.{files}"
                )
                say(ChatRole.AGENT, reply, agent_id=agent.id, task_id=task.id)

        chat.updated_at = sent.messages[-1].at
        # For the person's other windows. Nobody else can read the chat, so nobody else is told.
        self.tasks.journal.also("chat.message", chat.id, only_user=user_id)
        await self.session.flush()
        return sent

    async def delete(self, chat_id: UUID) -> None:
        """Delete the chat and its messages. The tasks it created stay."""
        chat = await self.chats.lock(self.context.company_id, self.context.user.id, chat_id)
        if chat is None:
            raise NotFoundError("This chat does not exist.")
        # No line in the company's activity feed: a chat is private to its owner.
        user_id = self.context.user.id
        emit(self.session, chat.company_id, "chat.deleted", only_user=user_id, id=str(chat.id), actor=str(user_id))
        await self.chats.remove(chat)
