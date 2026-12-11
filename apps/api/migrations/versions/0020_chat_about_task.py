"""The task a chat message is about (Phase 22).

``chat_messages.about_task_id``: the task a person was looking at and chose to write about, from the chat
beside the work. The agents are told which task it is.

Revision ID: 0020
Revises: 0019
Create Date: 2026-12-11 20:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0020"
down_revision: str | Sequence[str] | None = "0019"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("chat_messages", sa.Column("about_task_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        op.f("fk_chat_messages_about_task_id_tasks"),
        "chat_messages",
        "tasks",
        ["about_task_id"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    op.drop_constraint(op.f("fk_chat_messages_about_task_id_tasks"), "chat_messages", type_="foreignkey")
    op.drop_column("chat_messages", "about_task_id")
