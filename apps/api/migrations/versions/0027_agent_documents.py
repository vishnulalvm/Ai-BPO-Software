"""Files that agents create: who made a file, and the files that go out with a message.

Revision ID: 0027
Revises: 0026
Create Date: 2026-12-24 11:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0027"
down_revision: str | Sequence[str] | None = "0026"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("files", sa.Column("made", sa.Boolean(), server_default=sa.false(), nullable=False))
    op.add_column("files", sa.Column("agent_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        op.f("fk_files_agent_id_agents"), "files", "agents", ["agent_id"], ["id"], ondelete="SET NULL"
    )
    op.add_column(
        "message_drafts",
        sa.Column("file_ids", postgresql.ARRAY(sa.Uuid()), server_default="{}", nullable=False),
    )


def downgrade() -> None:
    op.drop_column("message_drafts", "file_ids")
    op.drop_constraint(op.f("fk_files_agent_id_agents"), "files", type_="foreignkey")
    op.drop_column("files", "agent_id")
    op.drop_column("files", "made")
