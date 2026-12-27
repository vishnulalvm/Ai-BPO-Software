from datetime import datetime
from typing import Any
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from opsdesk_api.core.db import Base, IdMixin, TenantMixin, TimestampMixin, VersionMixin, enum_column

from .enums import PlanStatus


class TeamPlan(IdMixin, TenantMixin, TimestampMixin, VersionMixin, Base):
    """A team of agents that the team designer proposed in a chat.

    A plan is words until a person approves it: its agents are created only by ``TeamService.create``, from
    the version the person read. ``proposal`` is a ``schemas.Proposal``.
    """

    __tablename__ = "team_plans"
    __table_args__ = (sa.Index("ix_team_plans_company_id_chat_id", "company_id", "chat_id"),)

    # The chat it was proposed in. The chat's owner may delete the chat; the plan stays.
    chat_id: Mapped[UUID | None] = mapped_column(sa.ForeignKey("chats.id", ondelete="SET NULL"))
    created_by_id: Mapped[UUID | None] = mapped_column(sa.ForeignKey("users.id", ondelete="SET NULL"))
    status: Mapped[PlanStatus] = mapped_column(enum_column(PlanStatus, "status"), default=PlanStatus.DRAFT)
    proposal: Mapped[dict[str, Any]] = mapped_column(JSONB)
    # Once created: the agents that were made of it, [{"name": …, "agentId": …}].
    created: Mapped[list[dict[str, str]]] = mapped_column(JSONB, default=list, server_default="[]")
    # The flow that was made with them, when the plan had one.
    flow_id: Mapped[UUID | None] = mapped_column(sa.ForeignKey("flows.id", ondelete="SET NULL"))
    decided_by_id: Mapped[UUID | None] = mapped_column(sa.ForeignKey("users.id", ondelete="SET NULL"))
    decided_at: Mapped[datetime | None]
