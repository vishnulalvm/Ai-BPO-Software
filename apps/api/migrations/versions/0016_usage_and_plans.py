"""Usage that says which model, whose key and which connections, and a plan per company (Phase 15).

A usage record gets a ``key`` that names one doing of a step: when the engine does the step again after a
crash, the second try adds to the same row and no second action is counted. The plan a company is on is
three columns of its settings, written by Opsdesk only. ``usage_notices`` remembers that a company was told
it had used a share of its month, so it is told once.

Revision ID: 0016
Revises: 0015
Create Date: 2026-12-10 15:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0016"
down_revision: str | Sequence[str] | None = "0015"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def choice(name: str, *values: str) -> sa.Enum:
    return sa.Enum(*values, name=name, native_enum=False, create_constraint=True, length=32)


def upgrade() -> None:
    op.create_table(
        "usage_notices",
        sa.Column("period_start", sa.Date(), nullable=False),
        sa.Column("percent", sa.Integer(), nullable=False),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["company_id"], ["companies.id"], name=op.f("fk_usage_notices_company_id_companies"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_usage_notices")),
        sa.UniqueConstraint(
            "company_id", "period_start", "percent", name=op.f("uq_usage_notices_company_id_period_start_percent")
        ),
    )
    op.execute("ALTER TABLE usage_notices ENABLE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY tenant_isolation ON usage_notices
        USING (company_id = (SELECT app_company_id()))
        WITH CHECK (company_id = (SELECT app_company_id()))
        """
    )

    op.add_column(
        "company_settings", sa.Column("plan_name", sa.String(length=60), server_default="Pilot", nullable=False)
    )
    op.add_column(
        "company_settings",
        sa.Column("at_limit", choice("at_limit", "stop", "continue"), server_default="continue", nullable=False),
    )

    op.add_column(
        "usage_records",
        sa.Column("kind", choice("kind", "step", "chat", "summary"), server_default="step", nullable=False),
    )
    op.add_column("usage_records", sa.Column("key", sa.Text(), nullable=True))
    op.add_column(
        "usage_records", sa.Column("provider", choice("provider", "claude", "openai", "gemini"), nullable=True)
    )
    op.add_column("usage_records", sa.Column("model", sa.Text(), nullable=True))
    op.add_column("usage_records", sa.Column("key_source", choice("key_source", "company", "platform"), nullable=True))
    op.add_column("usage_records", sa.Column("calls", sa.Integer(), server_default="0", nullable=False))
    op.add_column(
        "usage_records",
        sa.Column("tool_calls", postgresql.JSONB(astext_type=sa.Text()), server_default="{}", nullable=False),
    )
    op.create_index(
        "uq_usage_records_company_id_key",
        "usage_records",
        ["company_id", "key"],
        unique=True,
        postgresql_where=sa.text("key IS NOT NULL"),
    )
    # What the rows written so far are: a chat answer has no task and says so; sample data has neither a
    # task nor a step.
    op.execute("UPDATE usage_records SET kind = 'chat' WHERE task_id IS NULL AND step = 'Chat answer'")
    op.execute("UPDATE usage_records SET kind = 'summary' WHERE task_id IS NULL AND step IS NULL")

    op.drop_constraint(op.f("ck_usage_records_amounts_not_negative"), "usage_records", type_="check")
    op.create_check_constraint(
        op.f("ck_usage_records_amounts_not_negative"),
        "usage_records",
        "actions >= 0 AND tokens_in >= 0 AND tokens_out >= 0 AND cost_minor >= 0 AND calls >= 0",
    )


def downgrade() -> None:
    op.drop_constraint(op.f("ck_usage_records_amounts_not_negative"), "usage_records", type_="check")
    op.create_check_constraint(
        op.f("ck_usage_records_amounts_not_negative"),
        "usage_records",
        "actions >= 0 AND tokens_in >= 0 AND tokens_out >= 0 AND cost_minor >= 0",
    )
    op.drop_index(
        "uq_usage_records_company_id_key", table_name="usage_records", postgresql_where=sa.text("key IS NOT NULL")
    )
    for column in ("tool_calls", "calls", "key_source", "model", "provider", "key", "kind"):
        op.drop_column("usage_records", column)
    op.drop_column("company_settings", "at_limit")
    op.drop_column("company_settings", "plan_name")
    op.drop_table("usage_notices")
