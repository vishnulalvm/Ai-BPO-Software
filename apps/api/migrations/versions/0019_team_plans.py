"""Team plans: a team of agents that the team designer proposes in a chat (Phase 21).

- ``team_plans``: what was proposed, as a person may change it, and the agents that were created of it once
  a person approved.
- ``chat_messages.designer``: a message written to the team designer, or its answer. ``plan_id``: the team
  the designer proposed with an answer.

Revision ID: 0019
Revises: 0018
Create Date: 2026-12-11 18:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0019"
down_revision: str | Sequence[str] | None = "0018"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP_ROLE = "opsdesk_app"


def upgrade() -> None:
    op.create_table(
        "team_plans",
        sa.Column("chat_id", sa.Uuid(), nullable=True),
        sa.Column("created_by_id", sa.Uuid(), nullable=True),
        sa.Column(
            "status",
            sa.Enum("draft", "created", name="status", native_enum=False, create_constraint=True, length=32),
            nullable=False,
        ),
        sa.Column("proposal", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("created", postgresql.JSONB(astext_type=sa.Text()), server_default="[]", nullable=False),
        sa.Column("decided_by_id", sa.Uuid(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("version", sa.Integer(), server_default="1", nullable=False),
        sa.ForeignKeyConstraint(
            ["chat_id"], ["chats.id"], name=op.f("fk_team_plans_chat_id_chats"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["company_id"], ["companies.id"], name=op.f("fk_team_plans_company_id_companies"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["created_by_id"], ["users.id"], name=op.f("fk_team_plans_created_by_id_users"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["decided_by_id"], ["users.id"], name=op.f("fk_team_plans_decided_by_id_users"), ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_team_plans")),
    )
    op.create_index("ix_team_plans_company_id_chat_id", "team_plans", ["company_id", "chat_id"], unique=False)
    op.add_column("chat_messages", sa.Column("designer", sa.Boolean(), server_default=sa.false(), nullable=False))
    op.add_column("chat_messages", sa.Column("plan_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        op.f("fk_chat_messages_plan_id_team_plans"),
        "chat_messages",
        "team_plans",
        ["plan_id"],
        ["id"],
        ondelete="SET NULL",
    )

    op.execute("ALTER TABLE team_plans ENABLE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY tenant_isolation ON team_plans
        USING (company_id = (SELECT app_company_id()))
        WITH CHECK (company_id = (SELECT app_company_id()))
        """
    )
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON team_plans TO {APP_ROLE}")


def downgrade() -> None:
    op.drop_constraint(op.f("fk_chat_messages_plan_id_team_plans"), "chat_messages", type_="foreignkey")
    op.drop_column("chat_messages", "plan_id")
    op.drop_column("chat_messages", "designer")
    op.drop_table("team_plans")
