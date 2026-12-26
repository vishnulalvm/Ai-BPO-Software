"""Skills and MCP servers for agents.

- ``skills`` and ``agent_skills``: guides the company wrote for kinds of work, and which agents have which.
- ``mcp_servers`` and ``agent_servers``: other systems' tools at a web address, and which agents use which.
- ``mcp_sign_ins``: what is kept, encrypted, about signing in at such a server.
- ``approvals.call``: the call at an MCP server that a person is asked about, with everything it would send.

Revision ID: 0028
Revises: 0027
Create Date: 2026-12-26 22:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0028"
down_revision: str | Sequence[str] | None = "0027"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP_ROLE = "opsdesk_app"
# In the order they are made: each may point to the ones before it.
TABLES = ("skills", "mcp_servers", "agent_skills", "agent_servers", "mcp_sign_ins")


def _company(table: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        ["company_id"], ["companies.id"], name=op.f(f"fk_{table}_company_id_companies"), ondelete="CASCADE"
    )


def _writer(table: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        ["created_by_id"], ["users.id"], name=op.f(f"fk_{table}_created_by_id_users"), ondelete="SET NULL"
    )


def _dates() -> tuple[sa.Column[sa.DateTime], sa.Column[sa.DateTime]]:
    return (
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
    )


def upgrade() -> None:
    op.create_table(
        "skills",
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("created_by_id", sa.Uuid(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("company_id", sa.Uuid(), nullable=False),
        *_dates(),
        sa.Column("version", sa.Integer(), server_default="1", nullable=False),
        _company("skills"),
        _writer("skills"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_skills")),
        sa.UniqueConstraint("company_id", "name", name=op.f("uq_skills_company_id_name")),
    )
    op.create_table(
        "mcp_servers",
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("prefix", sa.String(length=24), nullable=False),
        sa.Column("host", sa.Text(), nullable=False),
        sa.Column("address", sa.Text(), nullable=False),
        sa.Column(
            "access",
            sa.Enum("none", "key", "sign-in", name="access", native_enum=False, create_constraint=True, length=32),
            nullable=False,
        ),
        sa.Column("header", sa.Text(), nullable=True),
        sa.Column("secret", sa.Text(), nullable=True),
        sa.Column(
            "status",
            sa.Enum(
                "connected", "sign-in", "attention", name="status", native_enum=False, create_constraint=True, length=32
            ),
            nullable=False,
        ),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("tools", postgresql.JSONB(astext_type=sa.Text()), server_default="[]", nullable=False),
        sa.Column("checked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by_id", sa.Uuid(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("company_id", sa.Uuid(), nullable=False),
        *_dates(),
        sa.Column("version", sa.Integer(), server_default="1", nullable=False),
        _company("mcp_servers"),
        _writer("mcp_servers"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_mcp_servers")),
        sa.UniqueConstraint("company_id", "name", name=op.f("uq_mcp_servers_company_id_name")),
        sa.UniqueConstraint("company_id", "prefix", name=op.f("uq_mcp_servers_company_id_prefix")),
    )
    for table, column, points_to in (
        ("agent_skills", "skill_id", "skills"),
        ("agent_servers", "server_id", "mcp_servers"),
    ):
        op.create_table(
            table,
            sa.Column("agent_id", sa.Uuid(), nullable=False),
            sa.Column(column, sa.Uuid(), nullable=False),
            sa.Column("company_id", sa.Uuid(), nullable=False),
            sa.ForeignKeyConstraint(
                ["agent_id"], ["agents.id"], name=op.f(f"fk_{table}_agent_id_agents"), ondelete="CASCADE"
            ),
            _company(table),
            sa.ForeignKeyConstraint(
                [column], [f"{points_to}.id"], name=op.f(f"fk_{table}_{column}_{points_to}"), ondelete="CASCADE"
            ),
            sa.PrimaryKeyConstraint("agent_id", column, name=op.f(f"pk_{table}")),
        )
        op.create_index(op.f(f"ix_{table}_{column}"), table, [column], unique=False)
    op.create_table(
        "mcp_sign_ins",
        sa.Column("server_id", sa.Uuid(), nullable=True),
        sa.Column("key", sa.String(length=200), nullable=False),
        sa.Column("value", sa.Text(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("company_id", sa.Uuid(), nullable=False),
        _company("mcp_sign_ins"),
        sa.ForeignKeyConstraint(
            ["server_id"], ["mcp_servers.id"], name=op.f("fk_mcp_sign_ins_server_id_mcp_servers"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_mcp_sign_ins")),
        sa.UniqueConstraint("company_id", "key", name=op.f("uq_mcp_sign_ins_company_id_key")),
    )
    op.create_index(op.f("ix_mcp_sign_ins_server_id"), "mcp_sign_ins", ["server_id"], unique=False)
    op.add_column("approvals", sa.Column("call", postgresql.JSONB(astext_type=sa.Text()), nullable=True))

    for table in TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(
            f"""
            CREATE POLICY tenant_isolation ON {table}
            USING (company_id = (SELECT app_company_id()))
            WITH CHECK (company_id = (SELECT app_company_id()))
            """
        )
        op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {table} TO {APP_ROLE}")


def downgrade() -> None:
    op.drop_column("approvals", "call")
    for table in reversed(TABLES):
        op.drop_table(table)
