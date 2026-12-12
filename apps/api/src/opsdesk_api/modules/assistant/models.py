from datetime import datetime
from typing import Any
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from opsdesk_api.core.db import Base, IdMixin, TenantMixin, enum_column, utcnow

from .enums import ChangeKind, ChangeStatus


class ChatChange(IdMixin, TenantMixin, Base):
    """A change the Opsdesk assistant proposed with one of its answers, for the person to confirm.

    It is words until the person confirms it: ``ChangeService.confirm`` then does it as that person, through
    the same service a screen would use, with every check that service makes. ``payload`` is what to do, in
    the shape its kind reads (``changes.py``); ``title`` and ``lines`` are what the person is shown.
    """

    __tablename__ = "chat_changes"
    __table_args__ = (sa.Index("ix_chat_changes_message_id", "message_id"),)

    chat_id: Mapped[UUID] = mapped_column(sa.ForeignKey("chats.id", ondelete="CASCADE"))
    # The assistant's answer it was proposed with.
    message_id: Mapped[UUID] = mapped_column(sa.ForeignKey("chat_messages.id", ondelete="CASCADE"))
    # Whose chat it is: the only person who can confirm it.
    user_id: Mapped[UUID] = mapped_column(sa.ForeignKey("users.id", ondelete="CASCADE"))
    kind: Mapped[ChangeKind] = mapped_column(enum_column(ChangeKind, "kind"))
    status: Mapped[ChangeStatus] = mapped_column(
        enum_column(ChangeStatus, "status"), default=ChangeStatus.PROPOSED, server_default=ChangeStatus.PROPOSED.value
    )
    # One line that says what would change: "Change Accounts Agent".
    title: Mapped[str]
    # What exactly, for the card: [{"label", "before", "after"}].
    lines: Mapped[list[dict[str, str]]] = mapped_column(JSONB, default=list, server_default=sa.text("'[]'::jsonb"))
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    # What it is about, for the card's link: "agent", "task", "integration", "note" or "company", and its id.
    # A change that creates something names it once it is done.
    target_kind: Mapped[str | None] = mapped_column(sa.String(32))
    target_id: Mapped[UUID | None]
    # Once done: what was done, in a sentence.
    result: Mapped[str | None]
    created_at: Mapped[datetime] = mapped_column(default=utcnow, server_default=sa.func.now())
    decided_at: Mapped[datetime | None]
