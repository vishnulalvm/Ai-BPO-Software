from datetime import datetime
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column

from opsdesk_api.core.db import Base, IdMixin, TenantMixin, enum_column, utcnow

from .enums import FileKind, FileStatus


class File(IdMixin, TenantMixin, Base):
    """A file somebody gave to Opsdesk. The bytes are in storage (``storage_key``); this row is what is
    known about them."""

    __tablename__ = "files"
    __table_args__ = (
        sa.CheckConstraint("size > 0", name="size_positive"),
        sa.Index("ix_files_company_id_created_at", "company_id", "created_at"),
    )

    # As the person named it, without folders.
    name: Mapped[str]
    size: Mapped[int] = mapped_column(sa.BigInteger)
    status: Mapped[FileStatus] = mapped_column(enum_column(FileStatus, "status"), default=FileStatus.UPLOADING)
    # What the check found it to be. None until then.
    kind: Mapped[FileKind | None] = mapped_column(enum_column(FileKind, "kind"))
    media_type: Mapped[str | None]
    # Pages of a PDF, sheets of a workbook, 1 for an image.
    pages: Mapped[int | None]
    # Why it was refused: a sentence for the person, that begins with the file's name.
    problem: Mapped[str | None]
    storage_key: Mapped[str]
    # An image has a JPEG next to it that every model can take (``storage.view_key``).
    has_view: Mapped[bool] = mapped_column(default=False, server_default=sa.false())
    sha256: Mapped[str | None] = mapped_column(sa.String(64))
    # Whether a virus scanner looked at it. False where none is set up.
    scanned: Mapped[bool] = mapped_column(default=False, server_default=sa.false())
    # What agents read: the file's text. Long, so it is loaded only where it is asked for.
    text: Mapped[str | None] = mapped_column(deferred=True, deferred_raiseload=True)
    # Whether an agent (or the Opsdesk assistant, then without ``agent_id``) created it, as work it hands over.
    # Only such a file can be replaced by an agent, or go out with an email.
    made: Mapped[bool] = mapped_column(default=False, server_default=sa.false())
    agent_id: Mapped[UUID | None] = mapped_column(sa.ForeignKey("agents.id", ondelete="SET NULL"))
    # The person whose upload it is. For a file created in a chat: the person the answer is for.
    uploaded_by: Mapped[UUID | None] = mapped_column(sa.ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(default=utcnow, server_default=sa.func.now())
    checking_since: Mapped[datetime | None]
    checked_at: Mapped[datetime | None]
    # When its bytes were taken out of storage (``janitor``). The row of a file that is still attached
    # somewhere stays, so its name can still be shown.
    purged_at: Mapped[datetime | None]


class Attachment(IdMixin, TenantMixin, Base):
    """A file on a task, with a chat message, or with an agent, which then has it in every task and chat. One
    file can be on several: a message's file goes onto the task the agent creates for it."""

    __tablename__ = "attachments"
    __table_args__ = (
        sa.CheckConstraint("num_nonnulls(task_id, message_id, agent_id) = 1", name="one_owner"),
        sa.UniqueConstraint("file_id", "task_id"),
        sa.UniqueConstraint("file_id", "message_id"),
        sa.UniqueConstraint("file_id", "agent_id"),
    )

    file_id: Mapped[UUID] = mapped_column(sa.ForeignKey("files.id", ondelete="CASCADE"), index=True)
    task_id: Mapped[UUID | None] = mapped_column(sa.ForeignKey("tasks.id", ondelete="CASCADE"), index=True)
    message_id: Mapped[UUID | None] = mapped_column(sa.ForeignKey("chat_messages.id", ondelete="CASCADE"), index=True)
    agent_id: Mapped[UUID | None] = mapped_column(sa.ForeignKey("agents.id", ondelete="CASCADE"), index=True)
    at: Mapped[datetime] = mapped_column(default=utcnow, server_default=sa.func.now())
