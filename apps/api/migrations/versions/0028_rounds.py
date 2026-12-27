"""What people approved and what agents wrote belong to one round of a task.

A task that was run again looked for its approval requests and its messages by task and step only, and found
those of the time before: it went on with the old yes, and showed the old message. ``Task.round`` counts the
handoffs, so the rows that exist get the round they were made in: one more than the handoffs before them.

Revision ID: 0028
Revises: 0027
Create Date: 2026-12-27 15:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0028"
down_revision: str | Sequence[str] | None = "0027"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Each table, and when its row was made.
MADE_AT = {"approvals": "requested_at", "message_drafts": "created_at"}
OLD_KEY, NEW_KEY = "uq_message_drafts_task_id_node_id", "uq_message_drafts_task_id_node_id_round"


def upgrade() -> None:
    for table, made_at in MADE_AT.items():
        op.add_column(table, sa.Column("round", sa.Integer(), server_default="1", nullable=False))
        op.execute(
            f"UPDATE {table} SET round = 1 + (SELECT count(*) FROM task_handoffs h "
            f"WHERE h.task_id = {table}.task_id AND h.at <= {table}.{made_at}) "
            f"WHERE EXISTS (SELECT 1 FROM task_handoffs h WHERE h.task_id = {table}.task_id)"
        )
    op.drop_constraint(op.f(OLD_KEY), "message_drafts", type_="unique")
    op.create_unique_constraint(op.f(NEW_KEY), "message_drafts", ["task_id", "node_id", "round"])


def downgrade() -> None:
    op.drop_constraint(op.f(NEW_KEY), "message_drafts", type_="unique")
    # One message for each step again: the newest stays.
    op.execute(
        "DELETE FROM message_drafts d USING message_drafts newer "
        "WHERE newer.task_id = d.task_id AND newer.node_id = d.node_id AND newer.round > d.round"
    )
    op.create_unique_constraint(op.f(OLD_KEY), "message_drafts", ["task_id", "node_id"])
    for table in reversed(MADE_AT):
        op.drop_column(table, "round")
