"""The parts a lead gives out can wait for each other: a build for its design, a test for what it tests.

- ``task_waits``: a part (``task_id``) builds on another part of the same lead (``on_id``). It starts when that
  one has reported, gets its report and its files, and is done again when that one is corrected.

Revision ID: 0034
Revises: 0033
Create Date: 2026-12-28 00:30:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0034"
down_revision: str | Sequence[str] | None = "0033"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP_ROLE = "opsdesk_app"


def upgrade() -> None:
    op.create_table(
        "task_waits",
        sa.Column("task_id", sa.Uuid(), nullable=False),
        sa.Column("on_id", sa.Uuid(), nullable=False),
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint("task_id <> on_id", name=op.f("ck_task_waits_not_for_itself")),
        sa.ForeignKeyConstraint(
            ["company_id"], ["companies.id"], name=op.f("fk_task_waits_company_id_companies"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["on_id"], ["tasks.id"], name=op.f("fk_task_waits_on_id_tasks"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["task_id"], ["tasks.id"], name=op.f("fk_task_waits_task_id_tasks"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("task_id", "on_id", name=op.f("pk_task_waits")),
    )
    op.create_index(op.f("ix_task_waits_on_id"), "task_waits", ["on_id"], unique=False)
    op.execute("ALTER TABLE task_waits ENABLE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY tenant_isolation ON task_waits
        USING (company_id = (SELECT app_company_id()))
        WITH CHECK (company_id = (SELECT app_company_id()))
        """
    )
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON task_waits TO {APP_ROLE}")


def downgrade() -> None:
    op.drop_table("task_waits")
