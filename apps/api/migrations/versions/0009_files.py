"""Files and documents (Phase 11).

- ``files``: a file somebody gave to Opsdesk: its name, size, what the check found it to be, its text for
  the agents, and where its bytes lie in storage.
- ``attachments``: a file on a task or with a chat message. One file can be on several.
- ``chat_messages.documents`` goes: it held the names of files that were never stored.
- ``company_settings.file_retention_days``: how long the company keeps attached files. NULL: until somebody
  removes them.
- ``claim_files_to_tidy(batch)``: the files whose bytes are to be taken out of storage, marked "removed"
  in the same statement, so nothing can attach one while it goes. It runs with its owner's rights
  (``SECURITY DEFINER``): the worker tidies across companies, which row-level security forbids to the
  application's role. It takes no input that reaches a query as text.

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-09 14:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0009"
down_revision: str | Sequence[str] | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP_ROLE = "opsdesk_app"
TIDY = "claim_files_to_tidy(integer)"


def upgrade() -> None:
    op.create_table(
        "files",
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("size", sa.BigInteger(), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "uploading",
                "checking",
                "ready",
                "rejected",
                "removed",
                name="status",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column(
            "kind",
            sa.Enum(
                "pdf",
                "image",
                "sheet",
                "document",
                "email",
                name="kind",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=True,
        ),
        sa.Column("media_type", sa.Text(), nullable=True),
        sa.Column("pages", sa.Integer(), nullable=True),
        sa.Column("problem", sa.Text(), nullable=True),
        sa.Column("storage_key", sa.Text(), nullable=False),
        sa.Column("has_view", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=True),
        sa.Column("scanned", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("text", sa.Text(), nullable=True),
        sa.Column("uploaded_by", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("checking_since", sa.DateTime(timezone=True), nullable=True),
        sa.Column("checked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("purged_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint("size > 0", name=op.f("ck_files_size_positive")),
        sa.ForeignKeyConstraint(
            ["company_id"], ["companies.id"], name=op.f("fk_files_company_id_companies"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["uploaded_by"], ["users.id"], name=op.f("fk_files_uploaded_by_users"), ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_files")),
    )
    op.create_index("ix_files_company_id_created_at", "files", ["company_id", "created_at"], unique=False)
    op.create_table(
        "attachments",
        sa.Column("file_id", sa.Uuid(), nullable=False),
        sa.Column("task_id", sa.Uuid(), nullable=True),
        sa.Column("message_id", sa.Uuid(), nullable=True),
        sa.Column("at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint("(task_id IS NULL) <> (message_id IS NULL)", name=op.f("ck_attachments_one_owner")),
        sa.ForeignKeyConstraint(
            ["company_id"], ["companies.id"], name=op.f("fk_attachments_company_id_companies"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["file_id"], ["files.id"], name=op.f("fk_attachments_file_id_files"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["message_id"],
            ["chat_messages.id"],
            name=op.f("fk_attachments_message_id_chat_messages"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["task_id"], ["tasks.id"], name=op.f("fk_attachments_task_id_tasks"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_attachments")),
        sa.UniqueConstraint("file_id", "message_id", name=op.f("uq_attachments_file_id_message_id")),
        sa.UniqueConstraint("file_id", "task_id", name=op.f("uq_attachments_file_id_task_id")),
    )
    op.create_index(op.f("ix_attachments_file_id"), "attachments", ["file_id"], unique=False)
    op.create_index(op.f("ix_attachments_message_id"), "attachments", ["message_id"], unique=False)
    op.create_index(op.f("ix_attachments_task_id"), "attachments", ["task_id"], unique=False)

    for table in ("files", "attachments"):
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(
            f"""
            CREATE POLICY tenant_isolation ON {table}
            USING (company_id = (SELECT app_company_id()))
            WITH CHECK (company_id = (SELECT app_company_id()))
            """
        )

    op.drop_column("chat_messages", "documents")
    op.add_column("company_settings", sa.Column("file_retention_days", sa.Integer(), nullable=True))
    # Written by hand: autogenerate does not see CHECK constraints.
    op.create_check_constraint(
        op.f("ck_company_settings_file_retention_range"),
        "company_settings",
        "file_retention_days BETWEEN 30 AND 3650",
    )

    # A file's bytes go when: somebody removed it; it never became usable, or was attached to nothing, for
    # a day; or the company's retention period for it is over. A row whose bytes are gone and that is on
    # nothing any more is returned too, so the caller can delete it. Rows another transaction holds (a
    # message that is attaching the file this instant) are left for the next round.
    op.execute(
        """
        CREATE FUNCTION claim_files_to_tidy(batch integer)
        RETURNS TABLE (id uuid, company_id uuid, storage_key text, purged boolean)
        LANGUAGE sql SECURITY DEFINER SET search_path = public, pg_temp AS $$
            WITH due AS (
                SELECT file.id
                FROM files AS file
                LEFT JOIN company_settings AS settings ON settings.company_id = file.company_id
                WHERE (
                    file.purged_at IS NULL
                    AND (
                        file.status = 'removed'
                        OR (
                            file.created_at < now() - interval '24 hours'
                            AND (
                                file.status <> 'ready'
                                OR NOT EXISTS (SELECT 1 FROM attachments AS a WHERE a.file_id = file.id)
                            )
                        )
                        OR file.created_at < now() - make_interval(days => settings.file_retention_days)
                    )
                ) OR (
                    file.purged_at IS NOT NULL
                    AND NOT EXISTS (SELECT 1 FROM attachments AS a WHERE a.file_id = file.id)
                )
                ORDER BY file.created_at, file.id
                LIMIT batch
                FOR UPDATE OF file SKIP LOCKED
            )
            UPDATE files SET status = 'removed', text = NULL
            FROM due
            WHERE files.id = due.id
            RETURNING files.id, files.company_id, files.storage_key, files.purged_at IS NOT NULL
        $$
        """
    )
    op.execute(f"REVOKE ALL ON FUNCTION {TIDY} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {TIDY} TO {APP_ROLE}")


def downgrade() -> None:
    op.execute(f"DROP FUNCTION {TIDY}")
    op.drop_constraint(op.f("ck_company_settings_file_retention_range"), "company_settings", type_="check")
    op.drop_column("company_settings", "file_retention_days")
    op.add_column(
        "chat_messages",
        sa.Column("documents", postgresql.ARRAY(sa.Text()), server_default="{}", nullable=False),
    )
    op.drop_index(op.f("ix_attachments_task_id"), table_name="attachments")
    op.drop_index(op.f("ix_attachments_message_id"), table_name="attachments")
    op.drop_index(op.f("ix_attachments_file_id"), table_name="attachments")
    op.drop_table("attachments")
    op.drop_index("ix_files_company_id_created_at", table_name="files")
    op.drop_table("files")
