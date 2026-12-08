"""Indexes for paging through tasks and approvals, newest first (Phase 05).

The list endpoints read "the next N rows of this company before this timestamp". Without these indexes
that is a sort of all the company's rows on every page.

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-08 10:58:35.431826
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0003"
down_revision: str | Sequence[str] | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_index("ix_approvals_company_id_requested_at", "approvals", ["company_id", "requested_at"])
    op.create_index("ix_tasks_company_id_created_at", "tasks", ["company_id", "created_at"])
    op.create_index("ix_tasks_company_id_updated_at", "tasks", ["company_id", "updated_at"])


def downgrade() -> None:
    op.drop_index("ix_tasks_company_id_updated_at", table_name="tasks")
    op.drop_index("ix_tasks_company_id_created_at", table_name="tasks")
    op.drop_index("ix_approvals_company_id_requested_at", table_name="approvals")
