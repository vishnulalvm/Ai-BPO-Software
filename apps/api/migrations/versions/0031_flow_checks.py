"""A stage of a flow can check the work of the stages before it and send it back.

- ``task_stages.back_to`` and ``after_fix``: where its check sends work that is not right, and which way the
  work comes back. Empty: the stage checks nothing.
- ``task_stages.sent_back`` counts how often it did, and ``wrong`` holds what must change, until it is put right.

A flow keeps the same in its ``stages`` (JSON), which needs no change here.

Revision ID: 0031
Revises: 0030
Create Date: 2026-12-27 23:30:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0031"
down_revision: str | Sequence[str] | None = "0030"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

AFTER_FIX = sa.Enum("again", "straight", name="after_fix", native_enum=False, create_constraint=True, length=32)


def upgrade() -> None:
    op.add_column("task_stages", sa.Column("back_to", sa.SmallInteger(), nullable=True))
    op.add_column("task_stages", sa.Column("after_fix", AFTER_FIX, nullable=True))
    op.add_column("task_stages", sa.Column("sent_back", sa.SmallInteger(), server_default="0", nullable=False))
    op.add_column("task_stages", sa.Column("wrong", sa.Text(), nullable=True))
    op.create_check_constraint(op.f("ck_task_stages_back_to_before"), "task_stages", "back_to < position")
    op.create_check_constraint(
        op.f("ck_task_stages_check_is_whole"), "task_stages", "(back_to IS NULL) = (after_fix IS NULL)"
    )


def downgrade() -> None:
    op.drop_constraint(op.f("ck_task_stages_check_is_whole"), "task_stages", type_="check")
    op.drop_constraint(op.f("ck_task_stages_back_to_before"), "task_stages", type_="check")
    for column in ("wrong", "sent_back", "after_fix", "back_to"):
        op.drop_column("task_stages", column)
