"""Notifications: what each person is told, how they want to be told, and the emails that are owed (Phase 16).

- ``notifications``: one row per person and happening. Private to the person: the API names the user in
  every read. ``key`` makes a happening one row however often the engine does the step.
- ``notification_preferences``: a person's own choice for a kind of news and a way of getting it.
- ``notification_deliveries``: an email that is owed, and how sending it went.
- ``notification_digests``: that a company's summary of a day was made, so it is made once.
- ``tasks.created_by_id``: the person who added a task. They hear when it fails.
- ``due_notification_people(at, batch)`` and ``digest_clocks()``: what the worker asks before it knows
  which company it will act for. Like the engine's other functions they run as their owner.

Revision ID: 0017
Revises: 0016
Create Date: 2026-12-11 10:30:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0017"
down_revision: str | Sequence[str] | None = "0016"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP_ROLE = "opsdesk_app"
TABLES = ("notification_digests", "notification_preferences", "notifications", "notification_deliveries")
FUNCTIONS = ("due_notification_people(timestamptz, integer)", "digest_clocks()")


def upgrade() -> None:
    op.create_table(
        "notification_digests",
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("people", sa.Integer(), server_default="0", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["company_id"],
            ["companies.id"],
            name=op.f("fk_notification_digests_company_id_companies"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_notification_digests")),
        sa.UniqueConstraint("company_id", "day", name=op.f("uq_notification_digests_company_id_day")),
    )
    op.create_table(
        "notification_preferences",
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column(
            "topic",
            sa.Enum(
                "approvals",
                "failures",
                "integration_alerts",
                "usage",
                "daily_digest",
                name="topic",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column(
            "channel",
            sa.Enum("app", "email", name="channel", native_enum=False, create_constraint=True, length=32),
            nullable=False,
        ),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["company_id"],
            ["companies.id"],
            name=op.f("fk_notification_preferences_company_id_companies"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_notification_preferences_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_notification_preferences")),
        sa.UniqueConstraint(
            "company_id",
            "user_id",
            "topic",
            "channel",
            name=op.f("uq_notification_preferences_company_id_user_id_topic_channel"),
        ),
    )
    op.create_index(op.f("ix_notification_preferences_user_id"), "notification_preferences", ["user_id"], unique=False)
    op.create_table(
        "notifications",
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column(
            "kind",
            sa.Enum(
                "approval_requested",
                "approval_reminder",
                "approval_escalated",
                "approval_second",
                "task_failed",
                "integration_attention",
                "usage",
                "step",
                name="kind",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column(
            "tone",
            sa.Enum(
                "info",
                "success",
                "warning",
                "failure",
                name="tone",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("body", sa.Text(), nullable=True),
        sa.Column("task_id", sa.Uuid(), nullable=True),
        sa.Column("approval_id", sa.Uuid(), nullable=True),
        sa.Column("integration_id", sa.Uuid(), nullable=True),
        sa.Column("key", sa.Text(), nullable=True),
        sa.Column("in_app", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["approval_id"], ["approvals.id"], name=op.f("fk_notifications_approval_id_approvals"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["company_id"], ["companies.id"], name=op.f("fk_notifications_company_id_companies"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["integration_id"],
            ["integrations.id"],
            name=op.f("fk_notifications_integration_id_integrations"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["task_id"], ["tasks.id"], name=op.f("fk_notifications_task_id_tasks"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_notifications_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_notifications")),
        sa.UniqueConstraint("company_id", "user_id", "key", name=op.f("uq_notifications_company_id_user_id_key")),
    )
    op.create_index(op.f("ix_notifications_approval_id"), "notifications", ["approval_id"], unique=False)
    op.create_index(
        "ix_notifications_company_id_user_id_created_at",
        "notifications",
        ["company_id", "user_id", "created_at"],
        unique=False,
    )
    op.create_index(op.f("ix_notifications_task_id"), "notifications", ["task_id"], unique=False)
    op.create_index(op.f("ix_notifications_user_id"), "notifications", ["user_id"], unique=False)
    op.create_table(
        "notification_deliveries",
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column(
            "kind",
            sa.Enum("notification", "digest", name="kind", native_enum=False, create_constraint=True, length=32),
            server_default="notification",
            nullable=False,
        ),
        sa.Column("notification_id", sa.Uuid(), nullable=True),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column(
            "channel",
            sa.Enum("app", "email", name="channel", native_enum=False, create_constraint=True, length=32),
            server_default="email",
            nullable=False,
        ),
        sa.Column(
            "status",
            sa.Enum(
                "waiting",
                "sent",
                "failed",
                "dropped",
                name="status",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            server_default="waiting",
            nullable=False,
        ),
        sa.Column("attempts", sa.Integer(), server_default="0", nullable=False),
        sa.Column("due_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("address", sa.Text(), nullable=True),
        sa.Column("problem", sa.Text(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint("attempts >= 0", name=op.f("ck_notification_deliveries_attempts_not_negative")),
        sa.ForeignKeyConstraint(
            ["company_id"],
            ["companies.id"],
            name=op.f("fk_notification_deliveries_company_id_companies"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["notification_id"],
            ["notifications.id"],
            name=op.f("fk_notification_deliveries_notification_id_notifications"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_notification_deliveries_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_notification_deliveries")),
    )
    op.create_index(
        "ix_notification_deliveries_company_id_user_id_sent_at",
        "notification_deliveries",
        ["company_id", "user_id", "sent_at"],
        unique=False,
    )
    op.create_index(
        "ix_notification_deliveries_due_at_waiting",
        "notification_deliveries",
        ["due_at"],
        unique=False,
        postgresql_where=sa.text("status = 'waiting'"),
    )
    op.create_index(
        op.f("ix_notification_deliveries_notification_id"), "notification_deliveries", ["notification_id"], unique=False
    )
    op.create_index(op.f("ix_notification_deliveries_user_id"), "notification_deliveries", ["user_id"], unique=False)
    op.add_column("tasks", sa.Column("created_by_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        op.f("fk_tasks_created_by_id_users"), "tasks", "users", ["created_by_id"], ["id"], ondelete="SET NULL"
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
    # The people who are owed an email now, in any company.
    op.execute(
        """
        CREATE FUNCTION due_notification_people(at timestamptz, batch integer)
        RETURNS TABLE (company_id uuid, user_id uuid)
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
            SELECT DISTINCT delivery.company_id, delivery.user_id
            FROM notification_deliveries AS delivery
            WHERE delivery.status = 'waiting' AND delivery.due_at <= at
            LIMIT batch
        $$
        """
    )
    # Every company's time zone and the last day it has a summary for. The worker works out in Python
    # whose hour has come: a company may hold a zone name that PostgreSQL does not know.
    op.execute(
        """
        CREATE FUNCTION digest_clocks()
        RETURNS TABLE (company_id uuid, timezone text, last_day date)
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
            SELECT company.id, company.timezone::text,
                   (SELECT max(digest.day) FROM notification_digests AS digest WHERE digest.company_id = company.id)
            FROM companies AS company
        $$
        """
    )
    for signature in FUNCTIONS:
        op.execute(f"REVOKE ALL ON FUNCTION {signature} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {signature} TO {APP_ROLE}")


def downgrade() -> None:
    for signature in FUNCTIONS:
        op.execute(f"DROP FUNCTION {signature}")
    op.drop_constraint(op.f("fk_tasks_created_by_id_users"), "tasks", type_="foreignkey")
    op.drop_column("tasks", "created_by_id")
    op.drop_index(op.f("ix_notification_deliveries_user_id"), table_name="notification_deliveries")
    op.drop_index(op.f("ix_notification_deliveries_notification_id"), table_name="notification_deliveries")
    op.drop_index(
        "ix_notification_deliveries_due_at_waiting",
        table_name="notification_deliveries",
        postgresql_where=sa.text("status = 'waiting'"),
    )
    op.drop_index("ix_notification_deliveries_company_id_user_id_sent_at", table_name="notification_deliveries")
    op.drop_table("notification_deliveries")
    op.drop_index(op.f("ix_notifications_user_id"), table_name="notifications")
    op.drop_index(op.f("ix_notifications_task_id"), table_name="notifications")
    op.drop_index("ix_notifications_company_id_user_id_created_at", table_name="notifications")
    op.drop_index(op.f("ix_notifications_approval_id"), table_name="notifications")
    op.drop_table("notifications")
    op.drop_index(op.f("ix_notification_preferences_user_id"), table_name="notification_preferences")
    op.drop_table("notification_preferences")
    op.drop_table("notification_digests")
