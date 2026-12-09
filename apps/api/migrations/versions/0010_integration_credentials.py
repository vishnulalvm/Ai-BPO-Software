"""Connections to outside systems (Phase 12).

- ``integration_credentials``: the tokens a provider gave for a company's connected account, encrypted.
  One row per connection; disconnecting deletes it.
- Every company gets an integration for each kind that can be connected, where it has none. Companies
  made in the app had no integrations at all.
- Integrations that Opsdesk can now really connect (Gmail, Google Sheets) and that said "connected" or
  "needs attention" go back to "not connected". Until this migration no connection existed: those were
  labels of the demo data, and an agent would be told the account is connected when nothing is.

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-09 14:30:00
"""

import json
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0010"
down_revision: str | Sequence[str] | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "integration_credentials"
# As the connectors were when this migration was written (``modules/integrations/connectors.py``).
CONNECTABLE = (
    (
        "gmail",
        "Gmail",
        "Read invoices, orders and enquiries from a mailbox, and save reply drafts.",
        [
            "Read the messages and attachments of this mailbox",
            "Save drafts in this mailbox",
            "Send a message only after a person approved it",
        ],
    ),
    (
        "sheets",
        "Google Sheets",
        "Read order books, rosters and request forms. Add rows and write reports.",
        [
            "Read the spreadsheets of this account",
            "Add and change rows in them",
            "No access to other Drive files",
        ],
    ),
)


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("integration_id", sa.Uuid(), nullable=False),
        sa.Column("provider", sa.Text(), nullable=False),
        sa.Column("scopes", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("access", sa.Text(), nullable=False),
        sa.Column("refresh", sa.Text(), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("connected_by", sa.Uuid(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["company_id"],
            ["companies.id"],
            name=op.f("fk_integration_credentials_company_id_companies"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["connected_by"],
            ["users.id"],
            name=op.f("fk_integration_credentials_connected_by_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["integration_id"],
            ["integrations.id"],
            name=op.f("fk_integration_credentials_integration_id_integrations"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_integration_credentials")),
        sa.UniqueConstraint("integration_id", name=op.f("uq_integration_credentials_integration_id")),
    )
    op.execute(f"ALTER TABLE {TABLE} ENABLE ROW LEVEL SECURITY")
    op.execute(
        f"""
        CREATE POLICY tenant_isolation ON {TABLE}
        USING (company_id = (SELECT app_company_id()))
        WITH CHECK (company_id = (SELECT app_company_id()))
        """
    )
    op.execute(
        """
        UPDATE integrations
        SET status = 'not_connected', account = NULL, last_sync_at = NULL, note = NULL
        WHERE kind IN ('gmail', 'sheets') AND status <> 'not_connected'
        """
    )

    for kind, name, description, permissions in CONNECTABLE:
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
            ).bindparams(kind=kind, name=name, description=description, permissions=json.dumps(permissions))
        )
        # What a connection may do is now what its connector asks for, also where the demo data said otherwise.
        op.execute(
            sa.text("UPDATE integrations SET permissions = CAST(:permissions AS jsonb) WHERE kind = :kind").bindparams(
                kind=kind, permissions=json.dumps(permissions)
            )
        )


def downgrade() -> None:
    # The labels the upgrade cleared are not put back: they stood for nothing.
    op.drop_table(TABLE)
