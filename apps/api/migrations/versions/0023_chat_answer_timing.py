"""Chat: how long an answer took, and each of its steps.

``chat_messages.done_at`` is when an answer ended (done, stopped or failed); with ``at`` it says how long the
person waited. ``chat_messages.steps`` lists what the agent did while answering, in order, each with how long
it took: ``{"kind": "thinking" | "writing" | "tool", "name": <tool name or "">, "ms": <int>}``. Answers written
before this migration have neither, and the screen shows no time for them.

Revision ID: 0023
Revises: 0022
Create Date: 2026-12-11 21:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0023"
down_revision: str | Sequence[str] | None = "0022"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("chat_messages", sa.Column("done_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("chat_messages", sa.Column("steps", JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")))


def downgrade() -> None:
    op.drop_column("chat_messages", "steps")
    op.drop_column("chat_messages", "done_at")
