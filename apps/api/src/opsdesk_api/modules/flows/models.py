from datetime import datetime
from typing import Any
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from opsdesk_api.core.db import Base, IdMixin, TenantMixin, TimestampMixin, VersionMixin


class Flow(IdMixin, TenantMixin, TimestampMixin, VersionMixin, Base):
    """A named order of stages, each done by an agent. A person gives a task to the flow instead of to one
    agent, and the task gets a copy of the stages (``TaskStage``): what is changed here later changes no task
    that is under way."""

    __tablename__ = "flows"
    __table_args__ = (
        # What arrives for an agent becomes a task of one flow, not of two.
        sa.Index("uq_flows_arrivals_for", "arrivals_for", unique=True, postgresql_where=sa.text("removed_at IS NULL")),
    )

    company_id: Mapped[UUID] = mapped_column(sa.ForeignKey("companies.id", ondelete="CASCADE"), index=True)
    name: Mapped[str]
    # One sentence about what it is for.
    purpose: Mapped[str] = mapped_column(default="")
    # In order. Each is a ``StageIn`` as JSON (``schemas.py``), checked when it is saved.
    stages: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    # The flow starts by itself: an email, a row or a file that arrives for this agent becomes its task. It is
    # the agent of the first stage. None: only people give it tasks, by hand or with a repeating task.
    arrivals_for: Mapped[UUID | None] = mapped_column(sa.ForeignKey("agents.id", ondelete="SET NULL"))
    created_by_id: Mapped[UUID | None] = mapped_column(sa.ForeignKey("users.id", ondelete="SET NULL"))
    # Taken away by a person. The row stays, because its tasks still say which flow they went through.
    removed_at: Mapped[datetime | None]

    @property
    def first_agent_id(self) -> UUID:
        """Who does its first stage. While that agent is switched off, the flow takes no new tasks."""
        return UUID(str(self.stages[0]["agentId"]))
