"""Invitations, the restricted application role, and row-level security on every tenant table (Phase 04).

How tenant isolation works:

- The API connects as a member of ``opsdesk_app``. That role does not own the tables, so row-level security
  applies to it. Migrations and the seed connect as the owner, which is not restricted.
- At the start of each request the API sets three transaction-local values: ``app.user_id``,
  ``app.user_email`` and ``app.company_id`` (see ``core/db.py``). With none set, no tenant row is visible.
- Policy ``tenant_isolation`` on every tenant table: a row can be read or written only when its company is
  the one in ``app.company_id``.
- Three more read-only policies let a signed-in user find their own companies, memberships and invitations
  before a company is chosen.

Policies are plain SQL: Alembic's autogenerate does not see them. A new tenant table needs its policy written
by hand in its migration; ``tests/test_rls.py`` fails until it has one.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-07 18:26:00.595827
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002"
down_revision: str | Sequence[str] | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


APP_ROLE = "opsdesk_app"

# Every table with a company_id column. Frozen here on purpose: a migration must not change when models change.
TENANT_TABLES = (
    "activity_events",
    "agent_tools",
    "agents",
    "approval_rules",
    "approvals",
    "chat_messages",
    "chats",
    "company_settings",
    "departments",
    "integrations",
    "invitations",
    "memberships",
    "schedules",
    "task_events",
    "task_handoffs",
    "task_steps",
    "tasks",
    "usage_records",
    "workflows",
)
# Logs and meters: the application may add rows but never change or remove them.
APPEND_ONLY_TABLES = ("activity_events", "task_events", "usage_records")


def upgrade() -> None:
    op.create_table(
        "invitations",
        sa.Column("email", sa.Text(), nullable=False),
        sa.Column(
            "role",
            sa.Enum(
                "owner",
                "admin",
                "manager",
                "operator",
                "viewer",
                name="role",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("invited_by", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("accepted_by", sa.Uuid(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint("email = lower(email)", name=op.f("ck_invitations_email_lower_case")),
        sa.ForeignKeyConstraint(
            ["accepted_by"], ["users.id"], name=op.f("fk_invitations_accepted_by_users"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["company_id"], ["companies.id"], name=op.f("fk_invitations_company_id_companies"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["invited_by"], ["users.id"], name=op.f("fk_invitations_invited_by_users"), ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_invitations")),
    )
    op.create_index(op.f("ix_invitations_email"), "invitations", ["email"], unique=False)
    op.create_index(
        "uq_invitations_company_id_email_pending",
        "invitations",
        ["company_id", "email"],
        unique=True,
        postgresql_where=sa.text("accepted_at IS NULL"),
    )

    # The role holds privileges only. Each environment creates its own login that is a member of it
    # (locally: `just db-create` lets this role log in). Roles belong to the whole server, so it may exist already.
    op.execute(
        f"""
        DO $$
        BEGIN
            IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = '{APP_ROLE}') THEN
                CREATE ROLE {APP_ROLE} NOLOGIN;
            END IF;
        END
        $$
        """
    )
    op.execute(f"GRANT USAGE ON SCHEMA public TO {APP_ROLE}")
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {APP_ROLE}")
    op.execute(f"REVOKE ALL ON alembic_version FROM {APP_ROLE}")
    for table in APPEND_ONLY_TABLES:
        op.execute(f"REVOKE UPDATE, DELETE ON {table} FROM {APP_ROLE}")
    # Tables added by later migrations get the same privileges without anyone remembering to grant them.
    op.execute(
        f"ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO {APP_ROLE}"
    )

    # The request context. NULL when not set (or cleared to ''), and NULL matches no row.
    for name, returns, cast in (
        ("app_company_id", "uuid", "::uuid"),
        ("app_user_id", "uuid", "::uuid"),
        ("app_user_email", "text", ""),
    ):
        setting = name.replace("app_", "app.", 1)
        op.execute(
            f"""
            CREATE FUNCTION {name}() RETURNS {returns}
            LANGUAGE sql STABLE
            RETURN NULLIF(current_setting('{setting}', true), ''){cast}
            """
        )

    # (SELECT f()) makes Postgres evaluate the function once per statement, not once per row.
    op.execute("ALTER TABLE companies ENABLE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY tenant_isolation ON companies
        USING (id = (SELECT app_company_id()))
        WITH CHECK (id = (SELECT app_company_id()))
        """
    )
    for table in TENANT_TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(
            f"""
            CREATE POLICY tenant_isolation ON {table}
            USING (company_id = (SELECT app_company_id()))
            WITH CHECK (company_id = (SELECT app_company_id()))
            """
        )

    # Before a company is chosen, a signed-in user may read (never write) what is theirs.
    op.execute("CREATE POLICY own_memberships ON memberships FOR SELECT USING (user_id = (SELECT app_user_id()))")
    op.execute(
        """
        CREATE POLICY member_companies ON companies FOR SELECT
        USING (id IN (SELECT company_id FROM memberships WHERE user_id = (SELECT app_user_id())))
        """
    )
    op.execute("CREATE POLICY own_invitations ON invitations FOR SELECT USING (email = (SELECT app_user_email()))")


def downgrade() -> None:
    op.execute("DROP POLICY own_invitations ON invitations")
    op.execute("DROP POLICY member_companies ON companies")
    op.execute("DROP POLICY own_memberships ON memberships")
    for table in ("companies", *TENANT_TABLES):
        op.execute(f"DROP POLICY tenant_isolation ON {table}")
        op.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY")
    for name in ("app_company_id", "app_user_id", "app_user_email"):
        op.execute(f"DROP FUNCTION {name}()")

    op.execute(
        f"ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE SELECT, INSERT, UPDATE, DELETE ON TABLES FROM {APP_ROLE}"
    )
    op.execute(f"REVOKE ALL ON ALL TABLES IN SCHEMA public FROM {APP_ROLE}")
    op.execute(f"REVOKE USAGE ON SCHEMA public FROM {APP_ROLE}")
    # The role itself stays: it is shared by every database on the server.

    op.drop_index(
        "uq_invitations_company_id_email_pending",
        table_name="invitations",
        postgresql_where=sa.text("accepted_at IS NULL"),
    )
    op.drop_index(op.f("ix_invitations_email"), table_name="invitations")
    op.drop_table("invitations")
