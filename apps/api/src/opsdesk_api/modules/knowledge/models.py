from datetime import datetime
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column

from opsdesk_api.core.db import Base, IdMixin, TenantMixin, TimestampMixin, enum_column

from .enums import NoteStatus


class KnowledgeNote(IdMixin, TenantMixin, TimestampMixin, Base):
    """Something agents should know about the company, beyond one task: how it works, what it wants.

    A person writes a note, or an agent suggests one and a person approves it. Only approved notes reach a
    model. A note is for every agent of the company, or for one (``agent_id``). Where it came from stays
    with it: who wrote it, or which agent suggested it while working on which task.
    """

    __tablename__ = "knowledge_notes"
    __table_args__ = (sa.Index("ix_knowledge_notes_company_id_status", "company_id", "status"),)

    # NULL: every agent of the company.
    agent_id: Mapped[UUID | None] = mapped_column(sa.ForeignKey("agents.id", ondelete="CASCADE"))
    title: Mapped[str]
    text: Mapped[str]
    status: Mapped[NoteStatus] = mapped_column(enum_column(NoteStatus, "status"))
    created_by_id: Mapped[UUID | None] = mapped_column(sa.ForeignKey("users.id", ondelete="SET NULL"))
    suggested_by_id: Mapped[UUID | None] = mapped_column(sa.ForeignKey("agents.id", ondelete="SET NULL"))
    task_id: Mapped[UUID | None] = mapped_column(sa.ForeignKey("tasks.id", ondelete="SET NULL"))
    decided_by_id: Mapped[UUID | None] = mapped_column(sa.ForeignKey("users.id", ondelete="SET NULL"))
    decided_at: Mapped[datetime | None]
