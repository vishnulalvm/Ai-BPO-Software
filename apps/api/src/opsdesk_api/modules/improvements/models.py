from datetime import datetime
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column

from opsdesk_api.core.db import Base, IdMixin, TenantMixin, TimestampMixin, enum_column

from .enums import ImprovementKind, ImprovementStatus


class Improvement(IdMixin, TenantMixin, TimestampMixin, Base):
    """Something an agent says should change so that an obstacle does not come back: a report in an agent's
    words, for a person to accept or reject.

    It is a suggestion and nothing else. Nothing changes before a person with ``agents.edit`` accepts it, and
    then only one thing can change by itself: the agent's own instructions, to the text the suggestion came
    with (``instructions``), which the person read next to the ones it replaces.
    """

    __tablename__ = "improvements"
    __table_args__ = (sa.Index("ix_improvements_company_id_status", "company_id", "status"),)

    # The agent that suggested it, and the task it was working on (none: in a chat).
    agent_id: Mapped[UUID | None] = mapped_column(sa.ForeignKey("agents.id", ondelete="SET NULL"))
    task_id: Mapped[UUID | None] = mapped_column(sa.ForeignKey("tasks.id", ondelete="SET NULL"))
    kind: Mapped[ImprovementKind] = mapped_column(enum_column(ImprovementKind, "kind"))
    status: Mapped[ImprovementStatus] = mapped_column(enum_column(ImprovementStatus, "status"))
    title: Mapped[str]
    # What it ran into, and what it would change.
    problem: Mapped[str]
    suggestion: Mapped[str]
    # Kind ``instructions``: the agent's whole instructions as it would have them.
    instructions: Mapped[str | None]
    # The agent's instructions before, once the suggested ones took their place.
    replaced: Mapped[str | None]
    # What the person who decided had to say.
    comment: Mapped[str] = mapped_column(default="", server_default="")
    decided_by_id: Mapped[UUID | None] = mapped_column(sa.ForeignKey("users.id", ondelete="SET NULL"))
    decided_at: Mapped[datetime | None]
