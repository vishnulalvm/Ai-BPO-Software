"""The office computer: Opsdesk Connector next to Tally and the shared folders (Phase 13).

- ``devices``: the company's office computer, with the digest of the token it proves itself with.
- ``pairing_codes``: the one-time code a person types into the computer to pair it.
- ``device_commands``: what the computer is asked to do, and what it answered.

The computer's requests carry no person and no company: only its token, or a pairing code. Three
functions run as their owner so that such a request can find its company before row-level security has
one to filter by:

- ``device_of_token(digest)``: whose computer this is.
- ``take_pairing_code(digest)``: uses a code up, and says whose it was. Atomic: a code works once.
- ``device_companies()``: the companies that have a computer, for the worker's look at which ones have
  gone quiet.

Revision ID: 0014
Revises: 0013
Create Date: 2026-12-09 21:00:00
"""

import json
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0014"
down_revision: str | Sequence[str] | None = "0013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP_ROLE = "opsdesk_app"
TABLES = ("devices", "pairing_codes", "device_commands")
FUNCTIONS = ("device_of_token(text)", "take_pairing_code(text)", "device_companies()")
# What reaches a company through its office computer, as the connectors describe it today.
BY_COMPUTER = (
    (
        "tally",
        "Tally",
        "Look up ledgers, vouchers and stock in the company's books, and post vouchers after approval.",
        [
            "Read ledgers, vouchers and stock items of the company that is open in Tally",
            "Post purchase, sales, payment, receipt and journal vouchers",
            "Nothing in Tally is changed or deleted, and no other company's books are opened",
        ],
    ),
    (
        "folders",
        "Local folders",
        "Take in files that are put in the office's shared folders, and save files there.",
        [
            "Read the files in the folders that were shared at the office computer",
            "Save new files in those folders",
            "No other folder is opened, and no file is changed or deleted",
        ],
    ),
)


def upgrade() -> None:
    op.create_table(
        "devices",
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("token_hash", sa.Text(), nullable=False),
        sa.Column("paired_by", sa.Uuid(), nullable=True),
        sa.Column("paired_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("version", sa.Text(), nullable=True),
        sa.Column("platform", sa.Text(), nullable=True),
        sa.Column("health", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("silent", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["company_id"], ["companies.id"], name=op.f("fk_devices_company_id_companies"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["paired_by"], ["users.id"], name=op.f("fk_devices_paired_by_users"), ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_devices")),
        sa.UniqueConstraint("company_id", name=op.f("uq_devices_company_id")),
        sa.UniqueConstraint("token_hash", name=op.f("uq_devices_token_hash")),
    )
    op.create_table(
        "pairing_codes",
        sa.Column("code_hash", sa.Text(), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["company_id"], ["companies.id"], name=op.f("fk_pairing_codes_company_id_companies"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"], name=op.f("fk_pairing_codes_created_by_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_pairing_codes")),
        sa.UniqueConstraint("code_hash", name=op.f("uq_pairing_codes_code_hash")),
    )
    op.create_table(
        "device_commands",
        sa.Column("device_id", sa.Uuid(), nullable=False),
        sa.Column("adapter", sa.Text(), nullable=False),
        sa.Column("command", sa.Text(), nullable=False),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("key", sa.Text(), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "waiting",
                "sent",
                "done",
                "failed",
                "cancelled",
                name="status",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("result", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["company_id"], ["companies.id"], name=op.f("fk_device_commands_company_id_companies"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["device_id"], ["devices.id"], name=op.f("fk_device_commands_device_id_devices"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_device_commands")),
        sa.UniqueConstraint("device_id", "key", name=op.f("uq_device_commands_device_id_key")),
    )
    op.create_index("ix_device_commands_device_id_status", "device_commands", ["device_id", "status"], unique=False)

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
        CREATE FUNCTION device_of_token(digest text) RETURNS TABLE (id uuid, company_id uuid)
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
            SELECT d.id, d.company_id FROM devices d WHERE d.token_hash = digest
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION take_pairing_code(digest text) RETURNS TABLE (company_id uuid, created_by uuid)
        LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path = public, pg_temp AS $$
            DELETE FROM pairing_codes p
            WHERE p.code_hash = digest AND p.expires_at > now()
            RETURNING p.company_id, p.created_by
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION device_companies() RETURNS SETOF uuid
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
            SELECT company_id FROM devices
        $$
        """
    )
    for signature in FUNCTIONS:
        op.execute(f"REVOKE ALL ON FUNCTION {signature} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {signature} TO {APP_ROLE}")

    # Tally and the local folders were labels until now. From here on they are connected exactly while a
    # paired computer says so, and no company has one yet.
    for kind, name, description, permissions in BY_COMPUTER:
        row = {"kind": kind, "name": name, "description": description, "permissions": json.dumps(permissions)}
        op.execute(
            sa.text(
                """
                UPDATE integrations
                SET status = 'not_connected', account = NULL, last_sync_at = NULL, note = NULL,
                    name = :name, description = :description, permissions = CAST(:permissions AS jsonb)
                WHERE kind = :kind
                """
            ).bindparams(**row)
        )
        op.execute(
            sa.text(
                """
                INSERT INTO integrations (id, company_id, kind, name, description, status, permissions)
                SELECT gen_random_uuid(), company.id, :kind, :name, :description, 'not_connected',
                       CAST(:permissions AS jsonb)
                FROM companies AS company
                WHERE NOT EXISTS (
                    SELECT 1 FROM integrations AS i WHERE i.company_id = company.id AND i.kind = :kind
                )
                """
            ).bindparams(**row)
        )


def downgrade() -> None:
    # The labels the upgrade cleared are not put back: they stood for nothing.
    for signature in FUNCTIONS:
        op.execute(f"DROP FUNCTION {signature}")
    op.drop_index("ix_device_commands_device_id_status", table_name="device_commands")
    for table in reversed(TABLES):
        op.drop_table(table)
