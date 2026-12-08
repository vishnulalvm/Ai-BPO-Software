"""Agents answer in chat (Phase 10).

``chat_messages`` learns what an answer needs that takes time to write:

- ``state``: done, writing, stopped or failed. Every message so far is done.
- ``reply_to``: the person's message an agent's answer belongs to.
- ``writing_since`` and ``claimed``: since when the answer has been asked for, and whether an API process has
  taken it on, so that only one writes it.
- ``documents`` and ``relay``: what the person's message came with (file names; whether the agents were asked
  to work one after another). The answer is written after the request that saved the message has ended, and
  reads them from here.

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-08 23:40:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0008"
down_revision: str | Sequence[str] | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

STATES = ("done", "writing", "stopped", "failed")


def upgrade() -> None:
    op.add_column(
        "chat_messages",
        sa.Column("documents", postgresql.ARRAY(sa.Text()), server_default="{}", nullable=False),
    )
    op.add_column("chat_messages", sa.Column("relay", sa.Boolean(), server_default=sa.false(), nullable=False))
    op.add_column("chat_messages", sa.Column("reply_to", sa.Uuid(), nullable=True))
    op.add_column(
        "chat_messages",
        sa.Column("state", sa.String(length=32), server_default="done", nullable=False),
    )
    op.add_column("chat_messages", sa.Column("writing_since", sa.DateTime(timezone=True), nullable=True))
    op.add_column("chat_messages", sa.Column("claimed", sa.Boolean(), server_default=sa.false(), nullable=False))
    op.create_foreign_key(
        op.f("fk_chat_messages_reply_to_chat_messages"),
        "chat_messages",
        "chat_messages",
        ["reply_to"],
        ["id"],
        ondelete="CASCADE",
    )
    # Written by hand: autogenerate does not see CHECK constraints (see ``enum_column``).
    op.create_check_constraint(op.f("ck_chat_messages_state"), "chat_messages", sa.column("state").in_(STATES))


def downgrade() -> None:
    op.drop_constraint(op.f("ck_chat_messages_state"), "chat_messages", type_="check")
    op.drop_constraint(op.f("fk_chat_messages_reply_to_chat_messages"), "chat_messages", type_="foreignkey")
    for column in ("claimed", "writing_since", "state", "reply_to", "relay", "documents"):
        op.drop_column("chat_messages", column)
