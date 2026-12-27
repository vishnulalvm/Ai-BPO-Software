"""A flow can start by itself: when something arrives for its first agent, or again and again.

- ``flows.arrivals_for``: the agent whose emails, rows or files become tasks of the flow. It is the agent of
  the first stage, or empty when only people give the flow its tasks. What arrives for an agent goes to one
  flow, which the unique index keeps.
- ``schedules.flow_id``: a repeating task is given to an agent or to a flow, never to both.
- ``team_plans.flow_id``: the flow that was made together with the agents of a proposed team.

Revision ID: 0032
Revises: 0031
Create Date: 2026-12-28 09:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0032"
down_revision: str | Sequence[str] | None = "0031"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("flows", sa.Column("arrivals_for", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        op.f("fk_flows_arrivals_for_agents"), "flows", "agents", ["arrivals_for"], ["id"], ondelete="SET NULL"
    )
    op.create_index(
        "uq_flows_arrivals_for", "flows", ["arrivals_for"], unique=True, postgresql_where=sa.text("removed_at IS NULL")
    )

    op.add_column("schedules", sa.Column("flow_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        op.f("fk_schedules_flow_id_flows"), "schedules", "flows", ["flow_id"], ["id"], ondelete="CASCADE"
    )
    op.create_index(op.f("ix_schedules_flow_id"), "schedules", ["flow_id"])
    op.alter_column("schedules", "agent_id", existing_type=sa.Uuid(), nullable=True)
    op.create_check_constraint(
        op.f("ck_schedules_agent_or_flow"), "schedules", "(agent_id IS NULL) <> (flow_id IS NULL)"
    )

    op.add_column("team_plans", sa.Column("flow_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        op.f("fk_team_plans_flow_id_flows"), "team_plans", "flows", ["flow_id"], ["id"], ondelete="SET NULL"
    )


def downgrade() -> None:
    op.drop_constraint(op.f("fk_team_plans_flow_id_flows"), "team_plans", type_="foreignkey")
    op.drop_column("team_plans", "flow_id")

    op.drop_constraint(op.f("ck_schedules_agent_or_flow"), "schedules", type_="check")
    # A repeating task of a flow has no agent, and before this every one had.
    op.execute("DELETE FROM schedules WHERE agent_id IS NULL")
    op.alter_column("schedules", "agent_id", existing_type=sa.Uuid(), nullable=False)
    op.drop_index(op.f("ix_schedules_flow_id"), table_name="schedules")
    op.drop_constraint(op.f("fk_schedules_flow_id_flows"), "schedules", type_="foreignkey")
    op.drop_column("schedules", "flow_id")

    op.drop_index("uq_flows_arrivals_for", table_name="flows")
    op.drop_constraint(op.f("fk_flows_arrivals_for_agents"), "flows", type_="foreignkey")
    op.drop_column("flows", "arrivals_for")
