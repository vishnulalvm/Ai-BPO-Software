"""The agent hierarchy: agents report to a lead or a manager, who splits a task into parts for them.

- ``agents.level`` and ``agents.manager_id``: an agent's place. ``company_settings.hierarchy``: whether the
  places count. Switched off, the places are kept and nothing is delegated.
- ``tasks.parent_id`` and ``tasks.parent_step``: a part of another task, and the step that waits for its
  report. ``parent_step`` is a row of ``task_steps`` and no foreign key: a task that starts over gets new
  steps, and its old parts then belong to no step any more.
- ``tasks.difficulty``: what the lead said about the part, which chooses the model. ``tasks.sent_back``:
  whether the lead sent the report back once.

Revision ID: 0025
Revises: 0024
Create Date: 2026-12-23 12:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0025"
down_revision: str | Sequence[str] | None = "0024"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _enum(name: str, *values: str) -> sa.Enum:
    return sa.Enum(*values, name=name, native_enum=False, create_constraint=True, length=32)


def upgrade() -> None:
    op.add_column(
        "agents",
        sa.Column("level", _enum("level", "manager", "lead", "agent"), server_default="agent", nullable=False),
    )
    op.add_column("agents", sa.Column("manager_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        op.f("fk_agents_manager_id_agents"), "agents", "agents", ["manager_id"], ["id"], ondelete="SET NULL"
    )
    op.create_index(op.f("ix_agents_manager_id"), "agents", ["manager_id"])
    op.add_column("company_settings", sa.Column("hierarchy", sa.Boolean(), server_default=sa.false(), nullable=False))

    op.add_column("tasks", sa.Column("parent_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        op.f("fk_tasks_parent_id_tasks"), "tasks", "tasks", ["parent_id"], ["id"], ondelete="SET NULL"
    )
    op.create_index(op.f("ix_tasks_parent_id"), "tasks", ["parent_id"])
    op.add_column("tasks", sa.Column("parent_step", sa.Uuid(), nullable=True))
    op.create_index(op.f("ix_tasks_parent_step"), "tasks", ["parent_step"])
    op.add_column("tasks", sa.Column("difficulty", _enum("difficulty", "simple", "difficult"), nullable=True))
    op.add_column("tasks", sa.Column("sent_back", sa.Boolean(), server_default=sa.false(), nullable=False))


def downgrade() -> None:
    for column in ("sent_back", "difficulty", "parent_step", "parent_id"):
        op.drop_column("tasks", column)
    op.drop_column("company_settings", "hierarchy")
    op.drop_column("agents", "manager_id")
    op.drop_column("agents", "level")
