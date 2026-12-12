"""The Opsdesk assistant: a chat with no agent chosen, and the changes it proposes.

- ``chat_messages.assistant``: a message written to no agent, or the assistant's answer to it.
- ``chat_changes``: a change the assistant proposed with an answer, as the person is shown it and as it is
  done when they confirm. Nothing in Opsdesk changes while a row is ``proposed``.

Revision ID: 0024
Revises: 0023
Create Date: 2026-12-12 12:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0024"
down_revision: str | Sequence[str] | None = "0023"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP_ROLE = "opsdesk_app"

KINDS = (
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


def upgrade() -> None:
    op.add_column("chat_messages", sa.Column("assistant", sa.Boolean(), server_default=sa.false(), nullable=False))
    op.create_table(
        "chat_changes",
        sa.Column("chat_id", sa.Uuid(), nullable=False),
        sa.Column("message_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column(
            "kind",
            sa.Enum(*KINDS, name="kind", native_enum=False, create_constraint=True, length=32),
            nullable=False,
        ),
        sa.Column(
            "status",
            sa.Enum(
                "proposed", "done", "dismissed", name="status", native_enum=False, create_constraint=True, length=32
            ),
            server_default="proposed",
            nullable=False,
        ),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column(
            "lines", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False
        ),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("target_kind", sa.String(length=32), nullable=True),
        sa.Column("target_id", sa.Uuid(), nullable=True),
        sa.Column("result", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["chat_id"], ["chats.id"], name=op.f("fk_chat_changes_chat_id_chats"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["company_id"], ["companies.id"], name=op.f("fk_chat_changes_company_id_companies"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["message_id"],
            ["chat_messages.id"],
            name=op.f("fk_chat_changes_message_id_chat_messages"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_chat_changes_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_chat_changes")),
    )
    op.create_index("ix_chat_changes_message_id", "chat_changes", ["message_id"], unique=False)

    op.execute("ALTER TABLE chat_changes ENABLE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY tenant_isolation ON chat_changes
        USING (company_id = (SELECT app_company_id()))
        WITH CHECK (company_id = (SELECT app_company_id()))
        """
    )
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON chat_changes TO {APP_ROLE}")


def downgrade() -> None:
    op.drop_table("chat_changes")
    op.drop_column("chat_messages", "assistant")
