"""Knowledge: what a company's agents are told beyond the task (Phase 20).

- ``knowledge_notes``: a note for every agent of the company or for one. A person writes it, or an agent
  suggests it and a person approves it; only approved notes reach a model.
- ``usage_records.note_ids``: the notes an agent was given for a step or a chat answer.

Revision ID: 0018
Revises: 0017
Create Date: 2026-12-11 15:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0018"
down_revision: str | Sequence[str] | None = "0017"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP_ROLE = "opsdesk_app"


def upgrade() -> None:
    op.create_table(
        "knowledge_notes",
        sa.Column("agent_id", sa.Uuid(), nullable=True),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "suggested", "approved", "rejected", name="status", native_enum=False, create_constraint=True, length=32
            ),
            nullable=False,
        ),
        sa.Column("created_by_id", sa.Uuid(), nullable=True),
        sa.Column("suggested_by_id", sa.Uuid(), nullable=True),
        sa.Column("task_id", sa.Uuid(), nullable=True),
        sa.Column("decided_by_id", sa.Uuid(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["agent_id"], ["agents.id"], name=op.f("fk_knowledge_notes_agent_id_agents"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["company_id"], ["companies.id"], name=op.f("fk_knowledge_notes_company_id_companies"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["created_by_id"], ["users.id"], name=op.f("fk_knowledge_notes_created_by_id_users"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["decided_by_id"], ["users.id"], name=op.f("fk_knowledge_notes_decided_by_id_users"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["suggested_by_id"],
            ["agents.id"],
            name=op.f("fk_knowledge_notes_suggested_by_id_agents"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["task_id"], ["tasks.id"], name=op.f("fk_knowledge_notes_task_id_tasks"), ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_knowledge_notes")),
    )
    op.create_index("ix_knowledge_notes_company_id_status", "knowledge_notes", ["company_id", "status"], unique=False)
    op.add_column(
        "usage_records",
        sa.Column("note_ids", postgresql.JSONB(astext_type=sa.Text()), server_default="[]", nullable=False),
    )

    op.execute("ALTER TABLE knowledge_notes ENABLE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY tenant_isolation ON knowledge_notes
        USING (company_id = (SELECT app_company_id()))
        WITH CHECK (company_id = (SELECT app_company_id()))
        """
    )
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON knowledge_notes TO {APP_ROLE}")


def downgrade() -> None:
    op.drop_column("usage_records", "note_ids")
    op.drop_table("knowledge_notes")
