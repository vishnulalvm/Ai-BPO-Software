from datetime import datetime
from typing import Any
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from opsdesk_api.core.db import Base, IdMixin, TenantMixin, TimestampMixin, enum_column
from opsdesk_api.engine.plan import LOOK

from .enums import ActionKind, ApprovalStatus, Approver, PartyMatch


class Approval(IdMixin, TenantMixin, Base):
    """A risky action that waits for a person's decision."""

    __tablename__ = "approvals"
    __table_args__ = (
        sa.UniqueConstraint("company_id", "ref"),
        sa.Index("ix_approvals_company_id_status", "company_id", "status"),
        sa.Index("ix_approvals_company_id_requested_at", "company_id", "requested_at"),
        sa.CheckConstraint("(status = 'pending') = (decided_at IS NULL)", name="decided_at_matches_status"),
        sa.CheckConstraint("amount_minor >= 0", name="amount_not_negative"),
        sa.CheckConstraint("needed IN (1, 2)", name="needed_one_or_two"),
    )

    ref: Mapped[str] = mapped_column(sa.String(32))  # human-readable reference, e.g. "APR-311"
    task_id: Mapped[UUID] = mapped_column(sa.ForeignKey("tasks.id", ondelete="CASCADE"), index=True)
    agent_id: Mapped[UUID] = mapped_column(sa.ForeignKey("agents.id"))
    # The step of the task that waits for this decision (``TaskStep.key``). None until the request is
    # decided or the engine picks the task up, for requests written before the engine existed.
    node_id: Mapped[str | None]
    # The round of the task it was made in (``Task.round``). A yes counts in that round only: a task that is
    # run again asks again.
    round: Mapped[int] = mapped_column(default=1, server_default="1")
    action: Mapped[str]
    # Why a person is asked, one sentence per cause. ``reason`` is the first of them.
    reason: Mapped[str]
    reasons: Mapped[list[str]] = mapped_column(JSONB, default=list, server_default="[]")
    amount_minor: Mapped[int | None] = mapped_column(sa.BigInteger)  # paise, in the company's currency
    # What the agent is about to do, when the request is about one action and not about a step as a whole.
    kind: Mapped[ActionKind | None] = mapped_column(enum_column(ActionKind, "kind"))
    counterparty: Mapped[str | None]
    # The call an agent wants to make at a system whose doings Opsdesk cannot read for itself (a tool of an
    # MCP server): {"tool", "title", "server", "args"}. The person sees all of it, and a yes is for exactly it.
    call: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    # Who may decide, and how many people must say yes.
    approver: Mapped[Approver] = mapped_column(
        enum_column(Approver, "approver"), default=Approver.MANAGER, server_default=Approver.MANAGER.value
    )
    needed: Mapped[int] = mapped_column(sa.SmallInteger, default=1, server_default="1")
    status: Mapped[ApprovalStatus] = mapped_column(
        enum_column(ApprovalStatus, "status"), default=ApprovalStatus.PENDING
    )
    requested_at: Mapped[datetime]
    decided_at: Mapped[datetime | None]
    # When nobody answered in the time its step gives and the request went one level up. Once at most.
    escalated_at: Mapped[datetime | None]
    decided_by: Mapped[UUID | None] = mapped_column(sa.ForeignKey("users.id", ondelete="SET NULL"))
    comment: Mapped[str | None]

    # Each person's yes or no, oldest first. A request that needs two has one here while it still waits.
    decisions: Mapped[list["ApprovalDecision"]] = relationship(
        lazy="selectin", order_by="ApprovalDecision.decided_at", cascade="all, delete-orphan"
    )

    @property
    def can_send_back(self) -> bool:
        """A person looks at what a stage of a flow left, and may also send the work back."""
        return self.node_id == LOOK


class ApprovalDecision(IdMixin, TenantMixin, Base):
    """One person's answer to a request."""

    __tablename__ = "approval_decisions"
    __table_args__ = (sa.UniqueConstraint("approval_id", "user_id"),)

    approval_id: Mapped[UUID] = mapped_column(sa.ForeignKey("approvals.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[UUID | None] = mapped_column(sa.ForeignKey("users.id", ondelete="SET NULL"))
    # Kept with the answer: the person may leave the company, and the answer must still say who gave it.
    name: Mapped[str]
    approved: Mapped[bool]
    comment: Mapped[str | None]
    decided_at: Mapped[datetime]


class ApprovalRule(IdMixin, TenantMixin, TimestampMixin, Base):
    """A company setting that says which actions wait for a person, and who may say yes. ``rules.py``
    decides with it. Every condition a rule has must hold for it to match; one it does not have is not asked."""

    __tablename__ = "approval_rules"
    __table_args__ = (
        sa.UniqueConstraint("company_id", "key"),
        sa.CheckConstraint("threshold_minor >= 0", name="threshold_not_negative"),
        sa.CheckConstraint("approvals_needed IN (1, 2)", name="approvals_needed_one_or_two"),
    )

    key: Mapped[str]  # a stable name, e.g. "amount"; a rule a person added gets a made-up one
    label: Mapped[str]
    detail: Mapped[str] = mapped_column(default="")
    enabled: Mapped[bool] = mapped_column(default=True)
    # The kinds of action it is about (``ActionKind`` values). Empty: every kind.
    actions: Mapped[list[str]] = mapped_column(JSONB, default=list, server_default="[]")
    # It matches an action whose amount is above this (paise). None: the amount is not asked.
    threshold_minor: Mapped[int | None] = mapped_column(sa.BigInteger)
    parties: Mapped[PartyMatch] = mapped_column(
        enum_column(PartyMatch, "parties"), default=PartyMatch.ANY, server_default=PartyMatch.ANY.value
    )
    party_names: Mapped[list[str]] = mapped_column(JSONB, default=list, server_default="[]")
    approver: Mapped[Approver] = mapped_column(
        enum_column(Approver, "approver"), default=Approver.MANAGER, server_default=Approver.MANAGER.value
    )
    approvals_needed: Mapped[int] = mapped_column(sa.SmallInteger, default=1, server_default="1")
    sort_order: Mapped[int] = mapped_column(default=0)


class Counterparty(IdMixin, TenantMixin, Base):
    """A vendor, customer or address that an agent has done something with. One that is not here is new,
    which is what the rule "first time with this party" asks."""

    __tablename__ = "counterparties"
    __table_args__ = (sa.UniqueConstraint("company_id", "key"),)

    key: Mapped[str]  # the name in lower case, with single spaces
    name: Mapped[str]  # as it was written the first time
    first_seen_at: Mapped[datetime]
