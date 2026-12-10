from datetime import datetime
from typing import Any
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from opsdesk_api.core.db import Base, IdMixin, TenantMixin


class AuditEntry(IdMixin, TenantMixin, Base):
    """One thing that was done in a company: who, what, when, and what they saw or changed.

    Written in the action's own transaction and never changed after. The application's database role may
    insert and read, not update or delete. When the transaction commits, the database numbers the entry
    (``seq``) and chains it to the one before (``hash`` covers the entry and ``prev_hash``), so an entry
    that was edited or taken out later shows when the chain is checked (``audit_check``).
    """

    __tablename__ = "audit_log"
    __table_args__ = (
        sa.UniqueConstraint("company_id", "seq"),
        sa.Index("ix_audit_log_company_id_at", "company_id", "at"),
    )

    at: Mapped[datetime]
    # Set by the database at commit. None only inside the transaction that writes the entry.
    seq: Mapped[int | None] = mapped_column(sa.BigInteger)
    prev_hash: Mapped[str | None]
    hash: Mapped[str | None]
    # "user": a signed-in person. "agent": the workflow engine, for an agent. "system": Opsdesk itself.
    actor_kind: Mapped[str] = mapped_column(sa.String(16))
    actor_id: Mapped[UUID | None]  # the user; no foreign key, the entry outlives the account
    actor_name: Mapped[str]
    actor_email: Mapped[str | None]
    # What happened, as the live updates name it: "approval.decided", "settings.updated".
    action: Mapped[str]
    entity_id: Mapped[UUID | None]
    task_id: Mapped[UUID | None]
    agent_id: Mapped[UUID | None]
    summary: Mapped[str]
    outcome: Mapped[str] = mapped_column(sa.String(16))
    # What the person was shown or what changed, as it was at that moment.
    data: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    ip: Mapped[str | None]
    user_agent: Mapped[str | None]
