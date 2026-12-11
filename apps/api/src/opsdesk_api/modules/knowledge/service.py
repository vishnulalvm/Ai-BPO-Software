"""A company's knowledge: the notes its agents are given with their work.

People with ``agents.edit`` write, change, approve and remove notes (``KnowledgeService``). An agent only
suggests one (``suggest``), and what it suggests reaches no model before a person has approved it. The
runtime reads what an agent is given with ``approved_for``; which of them fit is ``selection.choose``.
"""

from datetime import datetime
from typing import Any
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from opsdesk_api.core.db import utcnow
from opsdesk_api.core.errors import ConflictError, InvalidError, NotFoundError
from opsdesk_api.core.ids import uuid7
from opsdesk_api.modules.activity.enums import ActivityType
from opsdesk_api.modules.activity.service import Journal
from opsdesk_api.modules.agents.models import Agent
from opsdesk_api.modules.identity.context import CompanyContext, EngineContext
from opsdesk_api.modules.identity.models import User
from opsdesk_api.modules.tasks.models import Task

from .enums import NoteStatus
from .models import KnowledgeNote
from .schemas import NoteCreate, NoteOut, NoteUpdate
from .selection import Note

# Approved notes a company may have. More would not fit a prompt anyway, and a short list stays read.
MAX_NOTES = 200
# Suggestions that may wait for a person at one time. An agent that goes on suggesting is told to stop.
MAX_WAITING = 30

_USES = sa.text(
    """
    SELECT note.id AS id, count(*) AS used, max(record.at) AS last
    FROM usage_records AS record
    CROSS JOIN LATERAL jsonb_array_elements_text(record.note_ids) AS note(id)
    WHERE record.company_id = :company AND record.actions > 0
    GROUP BY note.id
    """
)


def _same(text: str) -> str:
    return " ".join(text.split()).casefold()


async def approved_for(session: AsyncSession, company_id: UUID, agent_id: UUID) -> list[Note]:
    """The approved notes that are for this agent: the company's and its own."""
    query = sa.select(KnowledgeNote).where(
        KnowledgeNote.company_id == company_id,
        KnowledgeNote.status == NoteStatus.APPROVED,
        sa.or_(KnowledgeNote.agent_id.is_(None), KnowledgeNote.agent_id == agent_id),
    )
    rows = (await session.scalars(query.order_by(KnowledgeNote.created_at, KnowledgeNote.id))).all()
    return [Note(row.id, row.title, row.text, row.agent_id, row.created_at) for row in rows]


async def suggest(
    session: AsyncSession, agent: Agent, *, title: str, text: str, task_id: UUID | None, for_agent: bool
) -> str:
    """An agent writes down something it learned. Answers with a sentence for the model: whether the
    suggestion was kept for a person to decide, or why not."""
    company_id = agent.company_id
    query = sa.select(KnowledgeNote.status, KnowledgeNote.text).where(KnowledgeNote.company_id == company_id)
    known = (await session.execute(query)).all()
    if any(_same(row.text) == _same(text) for row in known):
        # Also one a person rejected: the same suggestion is not put to them twice.
        return "Not kept: the company already has this note, or a person decided against it."
    if sum(1 for row in known if row.status is NoteStatus.SUGGESTED) >= MAX_WAITING:
        return "Not kept: too many suggestions already wait for a person. Do not suggest more for now."
    note = KnowledgeNote(
        id=uuid7(),
        company_id=company_id,
        agent_id=agent.id if for_agent else None,
        title=title,
        text=text,
        status=NoteStatus.SUGGESTED,
        suggested_by_id=agent.id,
        task_id=task_id,
    )
    session.add(note)
    await session.flush()
    await Journal(session, EngineContext(company_id, agent.name)).record(
        ActivityType.AGENT,
        f"{agent.name} suggested a note for the company's knowledge: “{title}”",
        topic="knowledge.suggested",
        entity_id=note.id,
        agent_id=agent.id,
        task_id=task_id,
        data={"title": title, "text": text},
    )
    return "Kept as a suggestion. A person at the company decides whether it becomes knowledge."


class KnowledgeService:
    """Reading and changing the notes as a person. Callers have checked ``agents.edit`` for a change."""

    def __init__(self, session: AsyncSession, context: CompanyContext) -> None:
        self.session = session
        self.context = context
        self.company_id = context.company_id
        self.journal = Journal(session, context)

    async def list(self) -> list[NoteOut]:
        """Every note but the rejected ones: what waits for a decision first, then the newest."""
        query = (
            sa.select(KnowledgeNote, User.name, Task.ref)
            .outerjoin(User, User.id == KnowledgeNote.created_by_id)
            .outerjoin(Task, Task.id == KnowledgeNote.task_id)
            .where(KnowledgeNote.company_id == self.company_id, KnowledgeNote.status != NoteStatus.REJECTED)
            .order_by(
                sa.case((KnowledgeNote.status == NoteStatus.SUGGESTED, 0), else_=1),
                KnowledgeNote.created_at.desc(),
                KnowledgeNote.id,
            )
        )
        rows = (await self.session.execute(query)).all()
        uses: dict[str, tuple[int, datetime | None]] = {
            row.id: (row.used, row.last) for row in await self.session.execute(_USES, {"company": self.company_id})
        }
        return [self._out(note, author, ref, uses.get(str(note.id), (0, None))) for note, author, ref in rows]

    @staticmethod
    def _out(note: KnowledgeNote, author: str | None, ref: str | None, uses: tuple[int, datetime | None]) -> NoteOut:
        return NoteOut(
            id=note.id,
            title=note.title,
            text=note.text,
            status=note.status,
            agent_id=note.agent_id,
            created_by=author,
            suggested_by_id=note.suggested_by_id,
            task_id=note.task_id,
            task_ref=ref,
            created_at=note.created_at,
            updated_at=note.updated_at,
            used=uses[0],
            last_used_at=uses[1],
        )

    async def _one(self, note_id: UUID) -> NoteOut:
        return next(note for note in await self.list() if note.id == note_id)

    async def _note(self, note_id: UUID) -> KnowledgeNote:
        query = sa.select(KnowledgeNote).where(KnowledgeNote.company_id == self.company_id, KnowledgeNote.id == note_id)
        note = await self.session.scalar(query.with_for_update())
        if note is None or note.status is NoteStatus.REJECTED:
            raise NotFoundError("This note does not exist.")
        return note

    async def _check_agent(self, agent_id: UUID | None) -> None:
        if agent_id is None:
            return
        query = sa.select(Agent.id).where(Agent.company_id == self.company_id, Agent.id == agent_id)
        if await self.session.scalar(query) is None:
            raise InvalidError("Choose an agent that exists in this company.", field="agentId")

    async def _check_room(self) -> None:
        count = sa.select(sa.func.count()).select_from(KnowledgeNote)
        approved = await self.session.scalar(
            count.where(KnowledgeNote.company_id == self.company_id, KnowledgeNote.status == NoteStatus.APPROVED)
        )
        if (approved or 0) >= MAX_NOTES:
            raise ConflictError(f"A company has {MAX_NOTES} notes at most. Remove one that is no longer needed first.")

    async def _record(self, did: str, topic: str, note: KnowledgeNote, data: dict[str, Any] | None = None) -> None:
        await self.journal.record(
            ActivityType.SYSTEM,
            f"{self.journal.who} {did} “{note.title}”",
            topic=topic,
            entity_id=note.id,
            data=data or {"title": note.title, "text": note.text},
        )

    async def create(self, data: NoteCreate) -> NoteOut:
        """A note a person writes is approved by being written."""
        await self._check_agent(data.agent_id)
        await self._check_room()
        note = KnowledgeNote(
            id=uuid7(),
            company_id=self.company_id,
            agent_id=data.agent_id,
            title=data.title,
            text=data.text,
            status=NoteStatus.APPROVED,
            created_by_id=self.context.user.id,
            decided_by_id=self.context.user.id,
            decided_at=utcnow(),
        )
        self.session.add(note)
        await self.session.flush()
        await self._record("added the note", "knowledge.created", note)
        return await self._one(note.id)

    async def update(self, note_id: UUID, data: NoteUpdate) -> NoteOut:
        note = await self._note(note_id)
        sent = data.model_fields_set
        before = {"title": note.title, "text": note.text}
        if "agent_id" in sent:
            await self._check_agent(data.agent_id)
            note.agent_id = data.agent_id
        if data.title is not None:
            note.title = data.title
        if data.text is not None:
            note.text = data.text
        await self.session.flush()
        await self._record(
            "changed the note",
            "knowledge.updated",
            note,
            {"before": before, "after": {"title": note.title, "text": note.text}},
        )
        return await self._one(note.id)

    async def decide(self, note_id: UUID, *, approve: bool) -> NoteOut | None:
        """A person's answer to an agent's suggestion. None: rejected, so it is no longer listed."""
        note = await self._note(note_id)
        if note.status is not NoteStatus.SUGGESTED:
            raise ConflictError("This note is already approved.")
        if approve:
            await self._check_room()
        note.status = NoteStatus.APPROVED if approve else NoteStatus.REJECTED
        note.decided_by_id = self.context.user.id
        note.decided_at = utcnow()
        await self.session.flush()
        await self._record(
            "approved the suggested note" if approve else "rejected the suggested note", "knowledge.decided", note
        )
        return await self._one(note.id) if approve else None

    async def delete(self, note_id: UUID) -> None:
        note = await self._note(note_id)
        await self._record("removed the note", "knowledge.deleted", note)
        await self.session.delete(note)
        await self.session.flush()
