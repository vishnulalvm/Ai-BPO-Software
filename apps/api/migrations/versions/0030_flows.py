"""Flows: a named order of stages, each done by an agent.

- ``flows``: what a person draws up. ``stages`` is JSON that a Pydantic model checks. A flow that is taken away
  keeps its row (``removed_at``): the tasks that went through it still say its name.
- ``task_stages``: one row for each stage of a task, copied from the flow when the task starts. A flow that is
  changed later changes no task that is under way. It keeps what the stage left.
- ``tasks.flow_id``, and ``task_handoffs.stage``: which stage began with the handoff.
- A handoff can be made by the flow, and an approval request can be answered with "send it back".

Revision ID: 0030
Revises: 0029
Create Date: 2026-12-27 21:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0030"
down_revision: str | Sequence[str] | None = "0029"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP_ROLE = "opsdesk_app"
BY = ("person", "agent")
ANSWERS = ("pending", "approved", "rejected")


def _enum(name: str, *values: str) -> sa.Enum:
    return sa.Enum(*values, name=name, native_enum=False, create_constraint=True, length=32)


def _values(table: str, column: str, values: Sequence[str]) -> None:
    op.drop_constraint(op.f(f"ck_{table}_{column}"), table, type_="check")
    op.create_check_constraint(op.f(f"ck_{table}_{column}"), table, sa.column(column).in_(values))


def _own(table: str) -> None:
    op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    op.execute(
        f"""
        CREATE POLICY tenant_isolation ON {table}
        USING (company_id = (SELECT app_company_id()))
        WITH CHECK (company_id = (SELECT app_company_id()))
        """
    )
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {table} TO {APP_ROLE}")


def upgrade() -> None:
    op.create_table(
        "flows",
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("purpose", sa.Text(), nullable=False),
        sa.Column("stages", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("created_by_id", sa.Uuid(), nullable=True),
        sa.Column("removed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("version", sa.Integer(), server_default="1", nullable=False),
        sa.ForeignKeyConstraint(
            ["company_id"], ["companies.id"], name=op.f("fk_flows_company_id_companies"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["created_by_id"], ["users.id"], name=op.f("fk_flows_created_by_id_users"), ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_flows")),
    )
    op.create_index(op.f("ix_flows_company_id"), "flows", ["company_id"])
    _own("flows")

    op.create_table(
        "task_stages",
        sa.Column("task_id", sa.Uuid(), nullable=False),
        sa.Column("position", sa.SmallInteger(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("agent_id", sa.Uuid(), nullable=False),
        sa.Column("leaves", sa.Text(), nullable=False),
        sa.Column("looks", _enum("looks", "manager", "admin", "owner"), nullable=True),
        sa.Column("state", _enum("state", "waiting", "current", "done"), nullable=False),
        sa.Column("round", sa.SmallInteger(), server_default="0", nullable=False),
        sa.Column("result", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(["agent_id"], ["agents.id"], name=op.f("fk_task_stages_agent_id_agents")),
        sa.ForeignKeyConstraint(
            ["company_id"], ["companies.id"], name=op.f("fk_task_stages_company_id_companies"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["task_id"], ["tasks.id"], name=op.f("fk_task_stages_task_id_tasks"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_task_stages")),
        sa.UniqueConstraint("task_id", "position", name=op.f("uq_task_stages_task_id_position")),
    )
    _own("task_stages")

    op.add_column("tasks", sa.Column("flow_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(op.f("fk_tasks_flow_id_flows"), "tasks", "flows", ["flow_id"], ["id"], ondelete="SET NULL")
    op.create_index(op.f("ix_tasks_flow_id"), "tasks", ["flow_id"])
    op.add_column("task_handoffs", sa.Column("stage", sa.SmallInteger(), nullable=True))
    _values("task_handoffs", "by", (*BY, "flow"))
    _values("approvals", "status", (*ANSWERS, "sent_back"))


def downgrade() -> None:
    # The nearest thing there was: a person did not take the work as it stood.
    op.execute("UPDATE approvals SET status = 'rejected' WHERE status = 'sent_back'")
    _values("approvals", "status", ANSWERS)
    op.execute("UPDATE task_handoffs SET by = 'agent' WHERE by = 'flow'")
    _values("task_handoffs", "by", BY)
    op.drop_column("task_handoffs", "stage")
    op.drop_index(op.f("ix_tasks_flow_id"), "tasks")
    op.drop_constraint(op.f("fk_tasks_flow_id_flows"), "tasks", type_="foreignkey")
    op.drop_column("tasks", "flow_id")
    op.drop_table("task_stages")
    op.drop_table("flows")
