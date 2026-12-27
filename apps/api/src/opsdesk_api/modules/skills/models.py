from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column

from opsdesk_api.core.db import Base, IdMixin, TenantMixin, TimestampMixin, VersionMixin


class Skill(IdMixin, TenantMixin, TimestampMixin, VersionMixin, Base):
    """How the company wants one kind of work done, step by step: a guide its agents open when they need it.

    An agent is given skills in the builder (``agent_skills``). Its prompt then says what each is called and
    when it is for; the guide itself (``body``) is read with a tool, only when the work asks for it. So a
    guide can be long without every step paying for it. What an agent should always know, in a sentence or
    two, is a note (``knowledge``) and not a skill.
    """

    __tablename__ = "skills"
    __table_args__ = (sa.UniqueConstraint("company_id", "name"),)

    name: Mapped[str]
    # When to use it, for the agent to choose by.
    description: Mapped[str]
    # Not loaded with the row: lists of agents and skills do not need the long text.
    body: Mapped[str] = mapped_column(deferred=True, deferred_raiseload=True)
    created_by_id: Mapped[UUID | None] = mapped_column(sa.ForeignKey("users.id", ondelete="SET NULL"))
