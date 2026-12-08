"""Live updates from the outbox (Phase 07).

- ``outbox_events.seq``: the number an event gets once it is committed. Streams read "everything after N".
- ``outbox_events.user_id``: an event for one person only (their chats).
- ``outbox_position``: one row with the last number given and the last number deleted.
- ``publish_outbox()``: numbers the committed events, one caller at a time, and notifies ``opsdesk_events``
  with the id of each company that has new ones.
- ``trim_outbox(keep)``: deletes numbered events older than ``keep``.
- A trigger notifies ``opsdesk_outbox`` when a transaction that wrote events commits, so the relay runs
  ``publish_outbox()`` at once.

The two functions run with their owner's rights (``SECURITY DEFINER``): they work across companies, which
row-level security forbids to the API's role. They take no input that reaches a query as text.

Events written before this migration were never delivered and cannot be replayed to anyone. They are deleted.

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-08 14:10:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0005"
down_revision: str | Sequence[str] | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP_ROLE = "opsdesk_app"


def upgrade() -> None:
    op.execute("DELETE FROM outbox_events")
    op.drop_index(
        "ix_outbox_events_unpublished", table_name="outbox_events", postgresql_where=sa.text("published_at IS NULL")
    )
    op.add_column("outbox_events", sa.Column("user_id", sa.Uuid(), nullable=True))
    op.add_column("outbox_events", sa.Column("seq", sa.BigInteger(), nullable=True))
    op.create_foreign_key(
        op.f("fk_outbox_events_user_id_users"), "outbox_events", "users", ["user_id"], ["id"], ondelete="CASCADE"
    )
    op.create_index(
        "ix_outbox_events_unnumbered",
        "outbox_events",
        ["created_at", "id"],
        unique=False,
        postgresql_where=sa.text("seq IS NULL"),
    )
    op.create_index(
        "ix_outbox_events_company_id_seq",
        "outbox_events",
        ["company_id", "seq"],
        unique=True,
        postgresql_where=sa.text("seq IS NOT NULL"),
    )
    op.create_index("ix_outbox_events_published_at", "outbox_events", ["published_at"], unique=False)

    op.create_table(
        "outbox_position",
        sa.Column("id", sa.SmallInteger(), nullable=False),
        sa.Column("last_seq", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("trimmed_seq", sa.BigInteger(), server_default="0", nullable=False),
        sa.CheckConstraint("id = 1", name=op.f("ck_outbox_position_single_row")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_outbox_position")),
    )
    op.execute("INSERT INTO outbox_position (id) VALUES (1)")
    # The default privileges from 0002 gave the API's role every right on the new table. It only reads it.
    op.execute(f"REVOKE INSERT, UPDATE, DELETE ON outbox_position FROM {APP_ROLE}")

    op.execute(
        """
        CREATE FUNCTION publish_outbox() RETURNS integer
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
        DECLARE
            base bigint;
            numbered integer;
            companies uuid[];
        BEGIN
            -- One caller at a time. The next one waits here, then sees what this one numbered.
            SELECT last_seq INTO base FROM outbox_position WHERE id = 1 FOR UPDATE;

            WITH pending AS (
                SELECT id, row_number() OVER (ORDER BY created_at, id) AS place
                FROM outbox_events WHERE seq IS NULL
            ), stamped AS (
                UPDATE outbox_events AS event SET seq = base + pending.place, published_at = now()
                FROM pending WHERE event.id = pending.id
                RETURNING event.company_id
            )
            SELECT count(*), array_agg(DISTINCT company_id) INTO numbered, companies FROM stamped;

            IF numbered > 0 THEN
                UPDATE outbox_position SET last_seq = base + numbered WHERE id = 1;
                FOR i IN 1 .. array_length(companies, 1) LOOP
                    PERFORM pg_notify('opsdesk_events', companies[i]::text);
                END LOOP;
            END IF;
            RETURN numbered;
        END $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION trim_outbox(keep interval) RETURNS integer
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
        DECLARE
            removed integer;
            highest bigint;
        BEGIN
            PERFORM 1 FROM outbox_position WHERE id = 1 FOR UPDATE;
            WITH gone AS (
                DELETE FROM outbox_events WHERE seq IS NOT NULL AND published_at < now() - keep RETURNING seq
            )
            SELECT count(*), max(seq) INTO removed, highest FROM gone;
            IF removed > 0 THEN
                UPDATE outbox_position SET trimmed_seq = greatest(trimmed_seq, highest) WHERE id = 1;
            END IF;
            RETURN removed;
        END $$
        """
    )
    for signature in ("publish_outbox()", "trim_outbox(interval)"):
        op.execute(f"REVOKE ALL ON FUNCTION {signature} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {signature} TO {APP_ROLE}")

    # Notifications are delivered when the transaction commits, and one per transaction however many rows.
    op.execute(
        """
        CREATE FUNCTION notify_outbox() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            PERFORM pg_notify('opsdesk_outbox', '');
            RETURN NULL;
        END $$
        """
    )
    op.execute(
        "CREATE TRIGGER outbox_events_notify AFTER INSERT ON outbox_events "
        "FOR EACH STATEMENT EXECUTE FUNCTION notify_outbox()"
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER outbox_events_notify ON outbox_events")
    op.execute("DROP FUNCTION notify_outbox()")
    op.execute("DROP FUNCTION trim_outbox(interval)")
    op.execute("DROP FUNCTION publish_outbox()")
    op.drop_table("outbox_position")
    op.drop_index("ix_outbox_events_published_at", table_name="outbox_events")
    op.drop_index(
        "ix_outbox_events_company_id_seq", table_name="outbox_events", postgresql_where=sa.text("seq IS NOT NULL")
    )
    op.drop_index("ix_outbox_events_unnumbered", table_name="outbox_events", postgresql_where=sa.text("seq IS NULL"))
    op.drop_constraint(op.f("fk_outbox_events_user_id_users"), "outbox_events", type_="foreignkey")
    op.drop_column("outbox_events", "seq")
    op.drop_column("outbox_events", "user_id")
    op.create_index(
        "ix_outbox_events_unpublished",
        "outbox_events",
        ["id"],
        unique=False,
        postgresql_where=sa.text("published_at IS NULL"),
    )
