"""Deleting a company: the tasks whose workflows the worker still has to end.

``gone_tasks`` holds the id of every unfinished task of a company that was deleted, written in the deleting
transaction. A workflow that waits for a person would otherwise stay open in Temporal for ever: nothing wakes
it once its task is gone. The worker's dispatcher wakes each one, it finds its task gone and ends, and the
row is deleted.

The table belongs to no company (the company is gone) and holds nothing but ids, so it has no row-level
security: the worker reads it across companies.

Revision ID: 0022
Revises: 0021
Create Date: 2026-12-11 23:30:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0022"
down_revision: str | Sequence[str] | None = "0021"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP_ROLE = "opsdesk_app"


def upgrade() -> None:
    op.create_table(
        "gone_tasks",
        sa.Column("task_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("task_id", name=op.f("pk_gone_tasks")),
    )
    op.execute(f"GRANT SELECT, INSERT, DELETE ON gone_tasks TO {APP_ROLE}")


def downgrade() -> None:
    op.drop_table("gone_tasks")
