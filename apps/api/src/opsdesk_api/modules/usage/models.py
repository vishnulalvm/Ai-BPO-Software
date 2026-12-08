from datetime import datetime
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column

from opsdesk_api.core.db import Base, IdMixin, TenantMixin


class UsageRecord(IdMixin, TenantMixin, Base):
    """Metered work: actions and model tokens, with their cost. Append-only.

    The agent runtime writes one row for every step that called a model (``ModelRouter.settle``): one
    action, the tokens of all its calls and what they cost. The seed holds one summary row per agent.
    """

    __tablename__ = "usage_records"
    __table_args__ = (
        sa.Index("ix_usage_records_company_id_at", "company_id", "at"),
        sa.CheckConstraint(
            "actions >= 0 AND tokens_in >= 0 AND tokens_out >= 0 AND cost_minor >= 0", name="amounts_not_negative"
        ),
    )

    agent_id: Mapped[UUID | None] = mapped_column(sa.ForeignKey("agents.id", ondelete="SET NULL"))
    task_id: Mapped[UUID | None] = mapped_column(sa.ForeignKey("tasks.id", ondelete="SET NULL"))
    step: Mapped[str | None]
    actions: Mapped[int] = mapped_column(default=0)
    tokens_in: Mapped[int] = mapped_column(sa.BigInteger, default=0)
    tokens_out: Mapped[int] = mapped_column(sa.BigInteger, default=0)
    cost_minor: Mapped[int] = mapped_column(sa.BigInteger, default=0)  # paise
    at: Mapped[datetime]
