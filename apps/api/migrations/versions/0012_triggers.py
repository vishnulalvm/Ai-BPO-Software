"""Workflows that start when something arrives in a connected account (Phase 12).

- ``trigger_states``: how far the engine has looked for one agent's trigger.
- ``trigger_items``: what arrived and was looked at for an agent, so one email becomes one task.
- ``watching_companies()``: the companies that have a connected account the engine looks into. Like the
  other functions of the engine it runs as its owner, because the engine asks before it knows which
  company it will act for.

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-09 16:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0012"
down_revision: str | Sequence[str] | None = "0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP_ROLE = "opsdesk_app"
TABLES = ("trigger_states", "trigger_items")


def upgrade() -> None:
    op.create_table(
        "trigger_states",
        sa.Column("agent_id", sa.Uuid(), nullable=False),
        sa.Column("integration_id", sa.Uuid(), nullable=False),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("cursor", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("checked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("problem", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["agent_id"], ["agents.id"], name=op.f("fk_trigger_states_agent_id_agents"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["company_id"], ["companies.id"], name=op.f("fk_trigger_states_company_id_companies"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["integration_id"],
            ["integrations.id"],
            name=op.f("fk_trigger_states_integration_id_integrations"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_trigger_states")),
        sa.UniqueConstraint("agent_id", name=op.f("uq_trigger_states_agent_id")),
    )
    op.create_table(
        "trigger_items",
        sa.Column("agent_id", sa.Uuid(), nullable=False),
        sa.Column("external_id", sa.Text(), nullable=False),
        sa.Column("task_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["agent_id"], ["agents.id"], name=op.f("fk_trigger_items_agent_id_agents"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["company_id"], ["companies.id"], name=op.f("fk_trigger_items_company_id_companies"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["task_id"], ["tasks.id"], name=op.f("fk_trigger_items_task_id_tasks"), ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_trigger_items")),
        sa.UniqueConstraint("agent_id", "external_id", name=op.f("uq_trigger_items_agent_id_external_id")),
    )
    for table in TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(
            f"""
            CREATE POLICY tenant_isolation ON {table}
            USING (company_id = (SELECT app_company_id()))
            WITH CHECK (company_id = (SELECT app_company_id()))
            """
        )
    op.execute(
        """
        CREATE FUNCTION watching_companies() RETURNS SETOF uuid
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
            SELECT DISTINCT company_id FROM integrations
            WHERE status = 'connected' AND kind IN ('gmail', 'sheets')
        $$
        """
    )
    op.execute("REVOKE ALL ON FUNCTION watching_companies() FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION watching_companies() TO {APP_ROLE}")


def downgrade() -> None:
    op.execute("DROP FUNCTION watching_companies()")
    for table in reversed(TABLES):
        op.drop_table(table)
