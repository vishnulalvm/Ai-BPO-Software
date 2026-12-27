"""A step must be done, a report is sent back three times at most, and what an agent put outside is corrected.

- ``tasks.stopped``: a failed task that waits for a person because something is missing, or because work was
  sent back as often as an agent may send it, and not because of an error.
- ``task_steps``: a step can be left out (``skipped``), says what its agent does at the moment (``doing``), keeps
  the answers of a decision that could not be made (``choices``), and what a person chose (``leave``) and said
  (``said``).
- ``tasks.sent_back`` counts.
- ``outside_writes``: enough to find what was written again and to correct it or take it back: the round, the
  doing, what kind of thing it is, its place, and when it was taken back.

Revision ID: 0029
Revises: 0028
Create Date: 2026-12-27 18:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0029"
down_revision: str | Sequence[str] | None = "0028"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_STATES = ("done", "current", "pending", "failed")
STATES = (*OLD_STATES, "skipped")
OLD_KEY, NEW_KEY = "uq_outside_writes_task_id_node_id_key", "uq_outside_writes_standing"


def _states(values: tuple[str, ...]) -> None:
    op.drop_constraint(op.f("ck_task_steps_state"), "task_steps", type_="check")
    op.create_check_constraint(op.f("ck_task_steps_state"), "task_steps", sa.column("state").in_(values))


def upgrade() -> None:
    op.add_column("tasks", sa.Column("stopped", sa.String(32), nullable=True))
    op.create_check_constraint(op.f("ck_tasks_stopped"), "tasks", sa.column("stopped").in_(("missing", "rounds")))
    op.create_check_constraint(
        op.f("ck_tasks_stopped_only_when_failed"), "tasks", "stopped IS NULL OR status = 'failed'"
    )
    op.alter_column("tasks", "sent_back", server_default=None)
    op.alter_column(
        "tasks",
        "sent_back",
        type_=sa.SmallInteger(),
        existing_nullable=False,
        postgresql_using="CASE WHEN sent_back THEN 1 ELSE 0 END",
        server_default="0",
    )

    _states(STATES)
    op.add_column("task_steps", sa.Column("doing", sa.Text(), nullable=True))
    op.add_column("task_steps", sa.Column("choices", postgresql.ARRAY(sa.Text()), nullable=True))
    op.add_column("task_steps", sa.Column("leave", sa.SmallInteger(), nullable=True))
    op.add_column("task_steps", sa.Column("said", sa.Text(), nullable=True))

    op.add_column("outside_writes", sa.Column("round", sa.Integer(), server_default="1", nullable=False))
    op.execute(
        "UPDATE outside_writes SET round = 1 + (SELECT count(*) FROM task_handoffs h "
        "WHERE h.task_id = outside_writes.task_id AND h.at <= outside_writes.created_at) "
        "WHERE EXISTS (SELECT 1 FROM task_handoffs h WHERE h.task_id = outside_writes.task_id)"
    )
    op.add_column("outside_writes", sa.Column("doing", sa.Text(), nullable=True))
    op.add_column("outside_writes", sa.Column("kind", sa.String(32), nullable=True))
    op.create_check_constraint(
        op.f("ck_outside_writes_kind"),
        "outside_writes",
        sa.column("kind").in_(("rows", "cells", "voucher", "file")),
    )
    op.add_column("outside_writes", sa.Column("place", postgresql.JSONB(), nullable=True))
    op.add_column("outside_writes", sa.Column("gone_at", sa.DateTime(timezone=True), nullable=True))
    op.drop_constraint(op.f(OLD_KEY), "outside_writes", type_="unique")
    op.create_index(
        NEW_KEY,
        "outside_writes",
        ["task_id", "node_id", "key"],
        unique=True,
        postgresql_where=sa.text("gone_at IS NULL"),
    )


def downgrade() -> None:
    op.drop_index(NEW_KEY, "outside_writes")
    op.execute("DELETE FROM outside_writes WHERE gone_at IS NOT NULL")
    op.create_unique_constraint(op.f(OLD_KEY), "outside_writes", ["task_id", "node_id", "key"])
    op.drop_column("outside_writes", "gone_at")
    op.drop_column("outside_writes", "place")
    op.drop_constraint(op.f("ck_outside_writes_kind"), "outside_writes", type_="check")
    op.drop_column("outside_writes", "kind")
    op.drop_column("outside_writes", "doing")
    op.drop_column("outside_writes", "round")

    op.drop_column("task_steps", "said")
    op.drop_column("task_steps", "leave")
    op.drop_column("task_steps", "choices")
    op.drop_column("task_steps", "doing")
    # The nearest thing there was: the task went on after it.
    op.execute("UPDATE task_steps SET state = 'done' WHERE state = 'skipped'")
    _states(OLD_STATES)

    op.alter_column("tasks", "sent_back", server_default=None)
    op.alter_column(
        "tasks",
        "sent_back",
        type_=sa.Boolean(),
        existing_nullable=False,
        postgresql_using="sent_back > 0",
        server_default=sa.false(),
    )
    op.drop_constraint(op.f("ck_tasks_stopped_only_when_failed"), "tasks", type_="check")
    op.drop_constraint(op.f("ck_tasks_stopped"), "tasks", type_="check")
    op.drop_column("tasks", "stopped")
