"""The assistant can propose an agent hierarchy: one more kind of change in ``chat_changes``.

Revision ID: 0026
Revises: 0025
Create Date: 2026-12-23 18:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0026"
down_revision: str | Sequence[str] | None = "0025"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

BEFORE = (
    "agent.create",
    "agent.update",
    "agent.workflow",
    "company.update",
    "connection.connect",
    "connection.disconnect",
    "task.create",
    "task.act",
    "task.again",
    "note.create",
    "note.update",
    "note.decide",
)
NEW = "hierarchy.save"


def _allow(*kinds: str) -> None:
    op.drop_constraint(op.f("ck_chat_changes_kind"), "chat_changes", type_="check")
    op.create_check_constraint(op.f("ck_chat_changes_kind"), "chat_changes", sa.column("kind").in_(kinds))


def upgrade() -> None:
    _allow(*BEFORE, NEW)


def downgrade() -> None:
    op.execute(f"DELETE FROM chat_changes WHERE kind = '{NEW}'")
    _allow(*BEFORE)
