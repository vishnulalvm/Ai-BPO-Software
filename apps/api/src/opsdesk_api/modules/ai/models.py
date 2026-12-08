from datetime import datetime
from typing import Any
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from opsdesk_api.core.db import Base, IdMixin, TenantMixin, TimestampMixin, enum_column
from opsdesk_api.modules.agents.enums import ModelProvider

from .enums import CallStatus, KeySource


class ProviderKey(IdMixin, TenantMixin, TimestampMixin, Base):
    """A company's own API key for an AI provider. One per provider.

    ``sealed`` is the key, encrypted (``core.secrets.Vault``). No endpoint answers with it, in either form:
    a saved key can be replaced or removed, never read back.
    """

    __tablename__ = "provider_keys"
    __table_args__ = (sa.UniqueConstraint("company_id", "provider"),)

    provider: Mapped[ModelProvider] = mapped_column(enum_column(ModelProvider, "provider"))
    sealed: Mapped[str]
    # The key's last characters, so people can tell which key is saved.
    hint: Mapped[str] = mapped_column(sa.String(8))
    saved_by: Mapped[UUID | None] = mapped_column(sa.ForeignKey("users.id", ondelete="SET NULL"))


class ModelCall(IdMixin, TenantMixin, Base):
    """One request to an AI model, with what was sent, what came back and what it cost. Append-only.

    Written for every try, the failed ones too: it is how a step's answer is explained afterwards, and what
    the provider's bill is checked against.
    """

    __tablename__ = "model_calls"
    __table_args__ = (
        sa.Index("ix_model_calls_company_id_task_id", "company_id", "task_id"),
        sa.Index("ix_model_calls_company_id_at", "company_id", "at"),
        sa.CheckConstraint(
            "tokens_in >= 0 AND tokens_out >= 0 AND cache_read >= 0 AND cache_write >= 0 AND cost_micros >= 0",
            name="amounts_not_negative",
        ),
    )

    agent_id: Mapped[UUID | None] = mapped_column(sa.ForeignKey("agents.id", ondelete="SET NULL"))
    task_id: Mapped[UUID | None] = mapped_column(sa.ForeignKey("tasks.id", ondelete="SET NULL"))
    # The workflow step the call was made for (``TaskStep.key``), and what kind of step it is.
    step: Mapped[str | None]
    purpose: Mapped[str]
    provider: Mapped[ModelProvider] = mapped_column(enum_column(ModelProvider, "provider"))
    model: Mapped[str]
    key_source: Mapped[KeySource] = mapped_column(enum_column(KeySource, "key_source"))
    status: Mapped[CallStatus] = mapped_column(enum_column(CallStatus, "status"))
    error: Mapped[str | None]
    # Tokens as the provider bills them: input that was not cached, input read from its cache, input written
    # to its cache, and output (the model's thinking included).
    tokens_in: Mapped[int] = mapped_column(sa.BigInteger, default=0)
    cache_read: Mapped[int] = mapped_column(sa.BigInteger, default=0)
    cache_write: Mapped[int] = mapped_column(sa.BigInteger, default=0)
    tokens_out: Mapped[int] = mapped_column(sa.BigInteger, default=0)
    # Millionths of a US dollar, at the provider's list price. NULL: the model's price is not known here.
    cost_micros: Mapped[int | None] = mapped_column(sa.BigInteger)
    latency_ms: Mapped[int]
    request: Mapped[dict[str, Any]] = mapped_column(JSONB)
    response: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    # The provider's own id for the call, for its support.
    request_id: Mapped[str | None]
    at: Mapped[datetime]
