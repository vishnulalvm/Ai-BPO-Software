from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from opsdesk_api.core.db import Base, IdMixin, TenantMixin, TimestampMixin, enum_column, utcnow
from opsdesk_api.modules.assistant.models import ChatChange
from opsdesk_api.modules.files.models import Attachment, File

from .enums import ChatRole, ChatState

# An answer takes a few minutes at most. One that is still being written after this long was lost with the
# process that wrote it (a deploy, a crash): nobody will finish it.
LOST_AFTER = timedelta(minutes=5)
LOST = "The answer was interrupted before it was finished. Try again."


class Chat(IdMixin, TenantMixin, TimestampMixin, Base):
    """A conversation between one user and the company's agents."""

    __tablename__ = "chats"
    __table_args__ = (sa.Index("ix_chats_company_id_user_id_updated_at", "company_id", "user_id", "updated_at"),)

    user_id: Mapped[UUID] = mapped_column(sa.ForeignKey("users.id", ondelete="CASCADE"))
    title: Mapped[str]

    messages: Mapped[list["ChatMessage"]] = relationship(lazy="raise", order_by="ChatMessage.at, ChatMessage.id")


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
    # Whether the team designer is in it: a person's message written to the designer, or the designer's
    # answer. The designer is no agent of the company (``agent_id`` is NULL): it proposes agents.
    designer: Mapped[bool] = mapped_column(default=False, server_default=sa.false())
    # Whether the Opsdesk assistant is in it: a person's message written to no agent, or the assistant's
    # answer. It is no agent of the company either (``agent_id`` is NULL): it answers about the whole
    # company, and what it would change it proposes for the person to confirm (``changes``).
    assistant: Mapped[bool] = mapped_column(default=False, server_default=sa.false())
    # The designer's answers: the team it proposed with this answer.
    plan_id: Mapped[UUID | None] = mapped_column(sa.ForeignKey("team_plans.id", ondelete="SET NULL"))
    # User messages: the task the person was looking at and chose to write about. The agents are told which.
    about_task_id: Mapped[UUID | None] = mapped_column(sa.ForeignKey("tasks.id", ondelete="SET NULL"))
    # User messages: whether the agents were asked to work one after another on one task.
    relay: Mapped[bool] = mapped_column(default=False, server_default=sa.false())
    # Agent replies: the message it answers, where the answer is, since when it has been asked for, and
    # whether a process has taken it on (only one writes it). An answer that is still "writing" long after
    # it was asked for was lost with its process (see ``lost``).
    reply_to: Mapped[UUID | None] = mapped_column(sa.ForeignKey("chat_messages.id", ondelete="CASCADE"))
    state: Mapped[ChatState] = mapped_column(
        enum_column(ChatState, "state"), default=ChatState.DONE, server_default=ChatState.DONE.value
    )
    writing_since: Mapped[datetime | None]
    claimed: Mapped[bool] = mapped_column(default=False, server_default=sa.false())
    # Agent replies: when the answer ended (done, stopped or failed), and what the agent did while it wrote
    # it, in order, each with how long it took ({"kind", "name", "ms"}; see ``runtime/conversation.Pad``).
    done_at: Mapped[datetime | None]
    steps: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list, server_default=sa.text("'[]'::jsonb"))

    # User messages: the files it came with, in the order they were attached.
    files: Mapped[list[File]] = relationship(
        secondary=Attachment.__table__, viewonly=True, lazy="raise", order_by=(Attachment.at, Attachment.id)
    )

    # The assistant's answers: the changes it proposed with this answer, in the order it proposed them.
    changes: Mapped[list[ChatChange]] = relationship(
        viewonly=True, lazy="raise", order_by=(ChatChange.created_at, ChatChange.id)
    )

    @property
    def lost(self) -> bool:
        """Whether this is an answer nobody is writing any more."""
        return self.state is ChatState.WRITING and (self.writing_since or self.at) < utcnow() - LOST_AFTER

    @property
    def began_at(self) -> datetime:
        """When the person began to wait for this answer: when it was asked for, or asked for again."""
        return self.writing_since or self.at

    @property
    def shown_state(self) -> ChatState:
        return ChatState.FAILED if self.lost else self.state

    @property
    def shown_text(self) -> str:
        return LOST if self.lost else self.text
