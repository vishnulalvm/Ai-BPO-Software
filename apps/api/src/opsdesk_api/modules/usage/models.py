from datetime import date, datetime
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from opsdesk_api.core.db import Base, IdMixin, TenantMixin, enum_column
from opsdesk_api.modules.agents.enums import ModelProvider
from opsdesk_api.modules.ai.enums import KeySource

from .enums import UsageKind


class UsageRecord(IdMixin, TenantMixin, Base):
    """Metered work: one action, the tokens of its model calls and what they cost. Rows are added, never
    changed, with one exception: a step that the engine does again after a crash adds to its own row.

    The agent runtime writes one row for every doing of a step that called a model, and one for every chat
    answer (``ModelRouter.settle``). ``key`` names the doing: a second try of the same doing adds its
    tokens and cost to the row and counts no second action. The seed holds summary rows without a model.
    """

    __tablename__ = "usage_records"
    __table_args__ = (
        sa.Index("ix_usage_records_company_id_at", "company_id", "at"),
        sa.Index(
            "uq_usage_records_company_id_key",
            "company_id",
            "key",
            unique=True,
            postgresql_where=sa.text("key IS NOT NULL"),
        ),
        sa.CheckConstraint(
            "actions >= 0 AND tokens_in >= 0 AND tokens_out >= 0 AND cost_minor >= 0 AND calls >= 0",
            name="amounts_not_negative",
        ),
    )

    kind: Mapped[UsageKind] = mapped_column(
        enum_column(UsageKind, "kind"), default=UsageKind.STEP, server_default=UsageKind.STEP.value
    )
    agent_id: Mapped[UUID | None] = mapped_column(sa.ForeignKey("agents.id", ondelete="SET NULL"))
    task_id: Mapped[UUID | None] = mapped_column(sa.ForeignKey("tasks.id", ondelete="SET NULL"))
    step: Mapped[str | None]
    key: Mapped[str | None]
    actions: Mapped[int] = mapped_column(default=0)
    # Whose account the model calls were made on, and the model that answered last. NULL: sample data.
    provider: Mapped[ModelProvider | None] = mapped_column(enum_column(ModelProvider, "provider"))
    model: Mapped[str | None]
    key_source: Mapped[KeySource | None] = mapped_column(enum_column(KeySource, "key_source"))
    # Model calls, the failed tries included.
    calls: Mapped[int] = mapped_column(default=0, server_default="0")
    tokens_in: Mapped[int] = mapped_column(sa.BigInteger, default=0)
    tokens_out: Mapped[int] = mapped_column(sa.BigInteger, default=0)
    cost_minor: Mapped[int] = mapped_column(sa.BigInteger, default=0)  # paise
    # How often the step used each connection: {"gmail": 3, "tally": 1}.
    tool_calls: Mapped[dict[str, int]] = mapped_column(JSONB, default=dict, server_default="{}")
    # The notes of the company's knowledge the agent was given for this step or answer (their ids): what
    # it knew beyond the task itself.
    note_ids: Mapped[list[str]] = mapped_column(JSONB, default=list, server_default="[]")
    at: Mapped[datetime]


class UsageNotice(IdMixin, TenantMixin, Base):
    """That a company was told it had used a share of the month's actions. One row per month and share, so
    it is told once however many steps finish at the same moment."""

    __tablename__ = "usage_notices"
    __table_args__ = (sa.UniqueConstraint("company_id", "period_start", "percent"),)

    # The first day of the month, where the company is.
    period_start: Mapped[date]
    percent: Mapped[int]
    at: Mapped[datetime]
