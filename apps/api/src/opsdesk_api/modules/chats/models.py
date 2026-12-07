from datetime import datetime
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column, relationship

from opsdesk_api.core.db import Base, IdMixin, TenantMixin, TimestampMixin, enum_column

from .enums import ChatRole


class Chat(IdMixin, TenantMixin, TimestampMixin, Base):
    """A conversation between one user and the company's agents."""

    __tablename__ = "chats"
    __table_args__ = (sa.Index("ix_chats_company_id_user_id_updated_at", "company_id", "user_id", "updated_at"),)

    user_id: Mapped[UUID] = mapped_column(sa.ForeignKey("users.id", ondelete="CASCADE"))
    title: Mapped[str]

    messages: Mapped[list["ChatMessage"]] = relationship(lazy="raise", order_by="ChatMessage.at")


class ChatMessage(IdMixin, TenantMixin, Base):
    __tablename__ = "chat_messages"
    __table_args__ = (sa.Index("ix_chat_messages_chat_id_at", "chat_id", "at"),)

    chat_id: Mapped[UUID] = mapped_column(sa.ForeignKey("chats.id", ondelete="CASCADE"))
    at: Mapped[datetime]
    role: Mapped[ChatRole] = mapped_column(enum_column(ChatRole, "role"))
    text: Mapped[str]
    # Agent replies: who replied, and the task created from the request.
    agent_id: Mapped[UUID | None] = mapped_column(sa.ForeignKey("agents.id", ondelete="SET NULL"))
    task_id: Mapped[UUID | None] = mapped_column(sa.ForeignKey("tasks.id", ondelete="SET NULL"))
    # User messages: the agents it was sent to.
    agent_ids: Mapped[list[UUID]] = mapped_column(ARRAY(sa.Uuid), default=list)
