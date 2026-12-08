"""The workflow engine (Phase 08).

- ``task_signals``: notes from the API to the engine, written in the transaction of the change they are about.
  A trigger notifies ``opsdesk_engine`` when such a transaction commits.
- ``claim_task_signals(batch)`` and ``delete_task_signals(ids)``: how the engine's dispatcher reads and clears
  them. ``due_schedule_companies()``: the companies that have a repeating task to hand out. The three run
  with their owner's rights (``SECURITY DEFINER``), because the dispatcher works across companies, which
  row-level security forbids to the application's role. None takes input that reaches a query as text.
- ``tasks.temporal_run_id``: the execution that owns the task. ``task_steps.node_id`` and
  ``approvals.node_id``: the workflow step a row belongs to.
- ``engine_status``: one row with the time a worker last said it was alive.

Tasks that are queued when this migration runs get a note, so the engine starts them.

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-08 19:30:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0006"
down_revision: str | Sequence[str] | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP_ROLE = "opsdesk_app"
FUNCTIONS = ("claim_task_signals(integer)", "delete_task_signals(uuid[])", "due_schedule_companies()")


def upgrade() -> None:
    op.add_column("tasks", sa.Column("temporal_run_id", sa.Text(), nullable=True))
    op.add_column("task_steps", sa.Column("node_id", sa.Text(), nullable=True))
    op.add_column("approvals", sa.Column("node_id", sa.Text(), nullable=True))

    op.create_table(
        "task_signals",
        sa.Column("task_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["company_id"], ["companies.id"], name=op.f("fk_task_signals_company_id_companies"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["task_id"], ["tasks.id"], name=op.f("fk_task_signals_task_id_tasks"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_task_signals")),
    )
    op.create_index(op.f("ix_task_signals_task_id"), "task_signals", ["task_id"], unique=False)
    op.execute("ALTER TABLE task_signals ENABLE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY tenant_isolation ON task_signals
        USING (company_id = (SELECT app_company_id()))
        WITH CHECK (company_id = (SELECT app_company_id()))
        """
    )
    # The API only adds notes. Reading and deleting go through the two functions below.
    op.execute(f"REVOKE UPDATE, DELETE ON task_signals FROM {APP_ROLE}")

    op.create_table(
        "engine_status",
        sa.Column("id", sa.SmallInteger(), nullable=False),
        sa.Column("seen_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("id = 1", name=op.f("ck_engine_status_single_row")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_engine_status")),
    )
    op.execute("INSERT INTO engine_status (id) VALUES (1)")
    op.execute(f"REVOKE INSERT, DELETE ON engine_status FROM {APP_ROLE}")

    # The rows stay locked until the caller's transaction ends: a second dispatcher skips them, and a
    # dispatcher that fails before deleting them leaves them for the next round.
    op.execute(
        """
        CREATE FUNCTION claim_task_signals(batch integer)
        RETURNS TABLE (id uuid, company_id uuid, task_id uuid, status text, ref text)
        LANGUAGE sql SECURITY DEFINER SET search_path = public, pg_temp AS $$
            SELECT signal.id, signal.company_id, signal.task_id, task.status::text, task.ref::text
            FROM task_signals AS signal JOIN tasks AS task ON task.id = signal.task_id
            ORDER BY signal.created_at, signal.id
            LIMIT batch
            FOR UPDATE OF signal SKIP LOCKED
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION delete_task_signals(ids uuid[]) RETURNS integer
        LANGUAGE sql SECURITY DEFINER SET search_path = public, pg_temp AS $$
            WITH gone AS (DELETE FROM task_signals WHERE id = ANY(ids) RETURNING 1)
            SELECT count(*)::integer FROM gone
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION due_schedule_companies() RETURNS SETOF uuid
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
            SELECT DISTINCT company_id FROM schedules WHERE NOT paused AND next_run_at <= now()
        $$
        """
    )
    for signature in FUNCTIONS:
        op.execute(f"REVOKE ALL ON FUNCTION {signature} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {signature} TO {APP_ROLE}")

    # Delivered when the transaction commits, and once per transaction however many rows.
    op.execute(
        """
        CREATE FUNCTION notify_engine() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            PERFORM pg_notify('opsdesk_engine', '');
            RETURN NULL;
        END $$
        """
    )
    op.execute(
        "CREATE TRIGGER task_signals_notify AFTER INSERT ON task_signals "
        "FOR EACH STATEMENT EXECUTE FUNCTION notify_engine()"
    )

    op.execute(
        """
        INSERT INTO task_signals (id, company_id, task_id)
        SELECT gen_random_uuid(), company_id, id FROM tasks WHERE status = 'queued'
        """
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER task_signals_notify ON task_signals")
    op.execute("DROP FUNCTION notify_engine()")
    for signature in FUNCTIONS:
        op.execute(f"DROP FUNCTION {signature}")
    op.drop_table("engine_status")
    op.execute("DROP POLICY tenant_isolation ON task_signals")
    op.drop_index(op.f("ix_task_signals_task_id"), table_name="task_signals")
    op.drop_table("task_signals")
    op.drop_column("approvals", "node_id")
    op.drop_column("task_steps", "node_id")
    op.drop_column("tasks", "temporal_run_id")
