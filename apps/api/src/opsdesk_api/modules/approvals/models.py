from datetime import datetime
from typing import Any
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from opsdesk_api.core.db import Base, IdMixin, TenantMixin, TimestampMixin, enum_column

from .enums import ApprovalStatus


class Approval(IdMixin, TenantMixin, Base):
    """A risky action that waits for a person's decision."""

    __tablename__ = "approvals"
    __table_args__ = (
        sa.UniqueConstraint("company_id", "ref"),
        sa.Index("ix_approvals_company_id_status", "company_id", "status"),
        sa.Index("ix_approvals_company_id_requested_at", "company_id", "requested_at"),
        sa.CheckConstraint("(status = 'pending') = (decided_at IS NULL)", name="decided_at_matches_status"),
        sa.CheckConstraint("amount_minor >= 0", name="amount_not_negative"),
    )

    ref: Mapped[str] = mapped_column(sa.String(32))  # human-readable reference, e.g. "APR-311"
    task_id: Mapped[UUID] = mapped_column(sa.ForeignKey("tasks.id", ondelete="CASCADE"), index=True)
    agent_id: Mapped[UUID] = mapped_column(sa.ForeignKey("agents.id"))
    # The step of the task that waits for this decision (``TaskStep.key``). None until the request is
    # decided or the engine picks the task up, for requests written before the engine existed.
    node_id: Mapped[str | None]
    action: Mapped[str]
    reason: Mapped[str]
    amount_minor: Mapped[int | None] = mapped_column(sa.BigInteger)  # paise, in the company's currency
    status: Mapped[ApprovalStatus] = mapped_column(
        enum_column(ApprovalStatus, "status"), default=ApprovalStatus.PENDING
    )
    requested_at: Mapped[datetime]
    decided_at: Mapped[datetime | None]
    decided_by: Mapped[UUID | None] = mapped_column(sa.ForeignKey("users.id", ondelete="SET NULL"))
    comment: Mapped[str | None]


class ApprovalRule(IdMixin, TenantMixin, TimestampMixin, Base):
    """A company setting that says which actions wait for a person. Evaluated by the rule engine (Phase 14)."""

    __tablename__ = "approval_rules"
    __table_args__ = (
        sa.UniqueConstraint("company_id", "key"),
        sa.CheckConstraint("threshold_minor >= 0", name="threshold_not_negative"),
    )

    key: Mapped[str]  # stable name the rule engine matches on, e.g. "amount"
    label: Mapped[str]
    detail: Mapped[str] = mapped_column(default="")
    enabled: Mapped[bool] = mapped_column(default=True)
    threshold_minor: Mapped[int | None] = mapped_column(sa.BigInteger)  # paise
    expression: Mapped[dict[str, Any] | None] = mapped_column(JSONB)  # for custom rules, Phase 14
    sort_order: Mapped[int] = mapped_column(default=0)
