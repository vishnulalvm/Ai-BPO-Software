"""Writing the agents' answers, after the request that asked for them has ended.

::

    POST /chats/{id}/messages   saves the message and an empty answer per agent ("writing")  ── commit
    Replies.start(answer)       a task of this process: take the answer on (only one process does),
                                read the chat, ask the agent's model
      every pulse               save the text so far + event chat.delta {message, at, text}  (only the owner)
      at the end                save the answer: done, or failed with the reason     + event chat.message

- The text travels as events of the company's stream, like every other change, so it reaches every window
  of the person through any API process, in order, and is caught up on after a lost connection. A delta
  says where it starts (``at``, counted in characters): a window that missed some asks for the chat again
  and gets the text that is saved.
- Stopping is a change to the row (``ChatService.stop``). The process that writes the answer sees it at its
  next pulse, stops the model and keeps what was written. Deleting the chat stops the answer the same way.
- An answer whose process died stays "writing". Nothing sweeps: after five minutes every reader is told that
  it failed (``ChatMessage.lost``) and the person can ask again.
"""

import asyncio
import contextlib
from dataclasses import dataclass
from uuid import UUID

import sqlalchemy as sa
import structlog
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from opsdesk_api.core.config import Settings
from opsdesk_api.core.db import Database, utcnow
from opsdesk_api.modules.agents.models import Agent
from opsdesk_api.modules.agents.repository import AgentRepository
from opsdesk_api.modules.assistant.enums import ChangeStatus
from opsdesk_api.modules.assistant.models import ChatChange
from opsdesk_api.modules.files.storage import Storage
from opsdesk_api.modules.identity.context import CompanyContext
from opsdesk_api.modules.identity.models import User
from opsdesk_api.modules.identity.repository import UserRepository
from opsdesk_api.modules.system.outbox import emit
from opsdesk_api.modules.tasks.models import Task
from opsdesk_api.runtime.connectors import Hands
from opsdesk_api.runtime.conversation import Asked, Conversation, Line, NoAnswerError, Pad
from opsdesk_api.runtime.files import listed

from .enums import ChatRole, ChatState
from .models import Chat, ChatMessage

log = structlog.get_logger("opsdesk.chat")

# How often the text so far is saved and sent on while an answer is written.
PULSE_SECONDS = 0.12
# How often an answer that says nothing for the moment (the model thinks, a tool runs) looks whether it was stopped.
LOOK_SECONDS = 1.0
# The request that saved the answer may still be committing when its process starts to write it.
CLAIM_WAITS = (0.0, 0.05, 0.1, 0.2, 0.4, 0.8, 1.5)

BROKE = "Something went wrong while answering. Try again."
INTERRUPTED = "The answer was interrupted before it was finished. Try again."
AGENT_GONE = "This agent no longer exists or is switched off."
NO_LONGER_A_MEMBER = "You are no longer a member of this company."
# What an agent is told another answer in the chat came from, when the designer wrote it.
DESIGNER_NAME = "the team designer"
ASSISTANT_NAME = "the Opsdesk assistant"


def standing(change: ChatChange) -> str:
    """A change the assistant proposed earlier in the chat, and what became of it, as the assistant is told."""
    if change.status is ChangeStatus.DONE:
        return f"“{change.title}”: the person confirmed it and it was done. {change.result or ''}".strip()
    if change.status is ChangeStatus.DISMISSED:
        return f"“{change.title}”: the person dismissed it. Nothing was changed."
    return f"“{change.title}”: the person has not confirmed it yet. Nothing was changed."


@dataclass(frozen=True)
class Claimed:
    """An answer this process has taken on, and what the agent needs to write it."""

    company_id: UUID
    user_id: UUID
    chat_id: UUID
    message_id: UUID
    asked: Asked


def shared_start(before: str, now: str) -> int:
    """How many characters the two texts begin with in common."""
    limit = min(len(before), len(now))
    for index in range(limit):
        if before[index] != now[index]:
            return index
    return limit


class Replies:
    def __init__(
        self,
        db: Database,
        settings: Settings,
        *,
        conversation: Conversation | None = None,
        storage: Storage | None = None,
        hands: Hands | None = None,
        pulse_seconds: float = PULSE_SECONDS,
        look_seconds: float = LOOK_SECONDS,
    ) -> None:
        self.db = db
        self.conversation = conversation or Conversation(db, settings, storage=storage, hands=hands)
        self.pulse_seconds = pulse_seconds
        self.look_seconds = look_seconds
        self._running: dict[UUID, asyncio.Task[None]] = {}
        self._closing = False

    def start(self, company_id: UUID, user_id: UUID, message_id: UUID) -> None:
        """Write this answer, in the background. Asking twice, here or in another process, writes it once."""
        if self._closing or message_id in self._running:
            return
        task = asyncio.create_task(self._run(company_id, user_id, message_id), name=f"chat-answer-{message_id}")
        self._running[message_id] = task
        task.add_done_callback(lambda _: self._running.pop(message_id, None))

    @property
    def writing(self) -> int:
        return len(self._running)

    async def settled(self) -> None:
        """Wait until no answer is being written."""
        while self._running:
            await asyncio.gather(*list(self._running.values()), return_exceptions=True)
            await asyncio.sleep(0)  # the callbacks that take finished answers off the list run next

    async def close(self) -> None:
        """The process stops. Answers that are being written end as failed, and say that they were interrupted."""
        self._closing = True
        for task in list(self._running.values()):
            task.cancel()
        await self.settled()
        await self.conversation.close()

    # One answer

    async def _run(self, company_id: UUID, user_id: UUID, message_id: UUID) -> None:
        structlog.contextvars.bind_contextvars(company_id=str(company_id), chat_answer=str(message_id))
        try:
            claimed = await self._claim(company_id, user_id, message_id)
            if claimed is not None:
                await self._write(claimed)
        except Exception:
            log.exception("chat_answer_failed")
            with contextlib.suppress(Exception):
                await self._end(company_id, user_id, message_id, ChatState.FAILED, BROKE)

    async def _write(self, claimed: Claimed) -> None:
        pad = Pad()
        writing = asyncio.create_task(self.conversation.answer(claimed.asked, pad))
        ids = (claimed.company_id, claimed.user_id, claimed.message_id)
        saved, looked = "", asyncio.get_running_loop().time()
        try:
            while True:
                done, _ = await asyncio.wait({writing}, timeout=self.pulse_seconds)
                text, now = pad.text, asyncio.get_running_loop().time()
                if text != saved or now - looked >= self.look_seconds:
                    still = await self._save(claimed, saved, text)
                    saved, looked = text, now
                    if not still:
                        # Stopped by the person, or the chat was deleted.
                        await self._halt(writing)
                        await self._end(
                            *ids,
                            ChatState.STOPPED,
                            pad.text,
                            pad.task_id,
                            pad.plan_id,
                            steps=pad.steps,
                            only_from=ChatState.STOPPED,
                        )
                        return
                if done:
                    break
        except asyncio.CancelledError:
            # This process is stopping.
            await self._halt(writing)
            await asyncio.shield(
                self._end(*ids, ChatState.FAILED, INTERRUPTED, pad.task_id, pad.plan_id, steps=pad.steps)
            )
            raise

        try:
            writing.result()
        except NoAnswerError as error:
            await self._end(*ids, ChatState.FAILED, str(error), pad.task_id, pad.plan_id, steps=pad.steps)
            return
        if not await self._end(*ids, ChatState.DONE, pad.text, pad.task_id, pad.plan_id, steps=pad.steps):
            # Stopped in the moment the answer was complete: it stays stopped, with all of its text.
            await self._end(
                *ids,
                ChatState.STOPPED,
                pad.text,
                pad.task_id,
                pad.plan_id,
                steps=pad.steps,
                only_from=ChatState.STOPPED,
            )

    @staticmethod
    async def _halt(writing: asyncio.Task[None]) -> None:
        writing.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await writing

    async def _save(self, claimed: Claimed, before: str, text: str) -> bool:
        """Save the text so far and send on what is new. False when the answer is no longer being written."""
        async with self.db.acting_for(claimed.company_id) as session:
            row = await session.execute(
                sa.update(ChatMessage)
                .where(
                    ChatMessage.company_id == claimed.company_id,
                    ChatMessage.id == claimed.message_id,
                    ChatMessage.state == ChatState.WRITING,
                )
                .values(text=text)
                .returning(ChatMessage.id)
            )
            if row.first() is None:
                return False
            if text != before:
                at = shared_start(before, text)
                emit(
                    session,
                    claimed.company_id,
                    "chat.delta",
                    only_user=claimed.user_id,
                    id=str(claimed.chat_id),
                    message=str(claimed.message_id),
                    at=at,
                    text=text[at:],
                )
        return True

    async def _end(
        self,
        company_id: UUID,
        user_id: UUID,
        message_id: UUID,
        state: ChatState,
        text: str,
        task_id: UUID | None = None,
        plan_id: UUID | None = None,
        *,
        steps: list[dict[str, str | int]] | None = None,
        only_from: ChatState = ChatState.WRITING,
    ) -> bool:
        """The answer's last write. False when the answer is not where it was thought to be (stopped, or gone)."""
        async with self.db.acting_for(company_id) as session:
            message = await session.scalar(
                sa.select(ChatMessage)
                .where(ChatMessage.company_id == company_id, ChatMessage.id == message_id)
                .with_for_update()
            )
            if message is None or message.state is not only_from:
                return False
            message.state, message.text = state, text
            message.task_id = task_id or message.task_id
            message.plan_id = plan_id or message.plan_id
            now = utcnow()
            # A person who stopped the answer stopped the clock then (``ChatService.stop``).
            message.done_at = message.done_at or now
            message.steps = list(steps or [])
            await session.execute(sa.update(Chat).where(Chat.id == message.chat_id).values(updated_at=now))
            emit(session, company_id, "chat.message", only_user=user_id, id=str(message.chat_id))
        return True

    # Taking an answer on

    async def _claim(self, company_id: UUID, user_id: UUID, message_id: UUID) -> Claimed | None:
        for wait in CLAIM_WAITS:
            await asyncio.sleep(wait)
            async with self.db.acting_for(company_id) as session:
                message = await session.scalar(
                    sa.select(ChatMessage)
                    .where(ChatMessage.company_id == company_id, ChatMessage.id == message_id)
                    .with_for_update()
                )
                if message is None:
                    continue  # not committed yet (or deleted: then the waits run out)
                if message.state is not ChatState.WRITING or message.claimed or message.reply_to is None:
                    return None
                message.claimed = True
                asked = await self._asked(session, user_id, message)
                if isinstance(asked, str):
                    message.state, message.text, message.done_at = ChatState.FAILED, asked, utcnow()
                    emit(session, company_id, "chat.message", only_user=user_id, id=str(message.chat_id))
                    return None
                return Claimed(company_id, user_id, message.chat_id, message.id, asked)
        return None

    async def _asked(self, session: AsyncSession, user_id: UUID, answer: ChatMessage) -> Asked | str:
        """What the agent needs to write this answer, or the reason it cannot be written."""
        company_id = answer.company_id
        agents = {agent.id: agent for agent in await AgentRepository(session).list(company_id)}
        # None: the team designer or the Opsdesk assistant writes this answer.
        agent = await AgentRepository(session).get(company_id, answer.agent_id) if answer.agent_id else None
        if not (answer.designer or answer.assistant) and (agent is None or not agent.enabled):
            return AGENT_GONE
        me = agent.id if agent else None

        def to_me(message: ChatMessage) -> bool:
            """Whether a person's message was written to whoever writes this answer."""
            if answer.designer:
                return message.designer
            return message.assistant if answer.assistant else me in message.agent_ids

        def by_me(message: ChatMessage) -> bool:
            """Whether an answer is one of whoever writes this answer."""
            if answer.designer:
                return message.designer
            return message.assistant if answer.assistant else message.agent_id == me and me is not None

        user = await session.get(User, user_id)
        membership = await UserRepository(session).get_membership(user_id, company_id)
        if user is None or membership is None:
            return NO_LONGER_A_MEMBER

        messages = (
            await session.scalars(
                sa.select(ChatMessage)
                .where(ChatMessage.company_id == company_id, ChatMessage.chat_id == answer.chat_id)
                .options(selectinload(ChatMessage.files), selectinload(ChatMessage.changes))
                .order_by(ChatMessage.at, ChatMessage.id)
            )
        ).all()
        named = {task for message in messages for task in (message.task_id, message.about_task_id) if task}
        refs: dict[UUID, str] = {}
        titles: dict[UUID, str] = {}
        if named:
            rows = await session.execute(sa.select(Task.id, Task.ref, Task.title).where(Task.id.in_(named)))
            for row in rows:
                refs[row.id], titles[row.id] = row.ref, row.title

        def about(message: ChatMessage) -> tuple[str, str] | None:
            task = message.about_task_id
            return (refs[task], titles[task]) if task in refs else None

        def name(agent_id: UUID) -> str:
            return agents[agent_id].name if agent_id in agents else "an agent that was removed"

        history: list[Line] = []
        question: Line | None = None
        asking: ChatMessage | None = None
        for message in messages:
            if message.role is ChatRole.USER:
                line = Line(
                    "person",
                    message.text,
                    for_me=to_me(message),
                    others=[
                        *(name(other) for other in message.agent_ids if other != me),
                        *([DESIGNER_NAME] if message.designer and not answer.designer else []),
                        *([ASSISTANT_NAME] if message.assistant and not answer.assistant else []),
                    ],
                    files=listed(message.files),
                    about=about(message),
                )
                if message.id == answer.reply_to:
                    question, asking = line, message
                    break  # what came after the message is not part of its answer
                history.append(line)
            elif message.state in (ChatState.DONE, ChatState.STOPPED) and message.text.strip():
                # Not the answers that failed (their text is the reason), nor those still being written.
                mine = by_me(message)
                theirs = (
                    DESIGNER_NAME
                    if message.designer
                    else ASSISTANT_NAME
                    if message.assistant
                    else name(message.agent_id)
                    if message.agent_id
                    else ""
                )
                history.append(
                    Line(
                        "me" if mine else "other",
                        message.text,
                        name="" if mine else theirs,
                        files=listed(message.files),
                        task_ref=refs.get(message.task_id) if message.task_id else None,
                        stopped=message.state is ChatState.STOPPED,
                        proposed=mine and message.plan_id is not None,
                        changes=[standing(change) for change in message.changes] if mine else [],
                    )
                )
        if question is None or asking is None:
            return BROKE  # the message it answers is gone
        then: list[Agent] = []
        if asking.relay and me in asking.agent_ids:
            after = asking.agent_ids[asking.agent_ids.index(me) + 1 :]
            then = [agents[other] for other in after if other in agents and agents[other].enabled]
        context = CompanyContext(user=user, company_id=company_id, role=membership.role)
        return Asked(
            context=context,
            agent=agent,
            history=history,
            message=question,
            then=then,
            chat_id=answer.chat_id,
            assistant=answer.assistant,
            answer_id=answer.id,
        )
