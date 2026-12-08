from datetime import datetime
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column

from opsdesk_api.core.db import Base, IdMixin, TenantMixin, TimestampMixin, enum_column, utcnow

from .enums import Role

INVITATION_DAYS = 14


class User(IdMixin, TimestampMixin, Base):
    """A person. Not tenant-owned: one user can belong to several companies through memberships.

    The tables exist from Phase 03 so that approvals, workflows and chats can reference a user.
    Phase 04 adds sign-in (``external_auth_id`` is the identity provider's subject).
    """

    __tablename__ = "users"
    __table_args__ = (sa.Index("uq_users_email_lower", sa.text("lower(email)"), unique=True),)

    external_auth_id: Mapped[str | None] = mapped_column(unique=True)
    email: Mapped[str]
    name: Mapped[str]


class Membership(Base):
    __tablename__ = "memberships"
    __table_args__ = (sa.Index("ix_memberships_company_id", "company_id"),)

    user_id: Mapped[UUID] = mapped_column(sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    company_id: Mapped[UUID] = mapped_column(sa.ForeignKey("companies.id", ondelete="CASCADE"), primary_key=True)
    role: Mapped[Role] = mapped_column(enum_column(Role, "role"))
    title: Mapped[str] = mapped_column(default="")  # job title shown in the UI, e.g. "Operations manager"
    created_at: Mapped[datetime] = mapped_column(default=utcnow, server_default=sa.func.now())


class Invitation(IdMixin, TenantMixin, Base):
    """An offer to join a company, sent to an email address.

    It is accepted when a user signs in with that address, verified by the identity provider. Revoking deletes it.
    """

    __tablename__ = "invitations"
    __table_args__ = (
        # One open invitation per address in a company.
        sa.Index(
            "uq_invitations_company_id_email_pending",
            "company_id",
            "email",
            unique=True,
            postgresql_where=sa.text("accepted_at IS NULL"),
        ),
        sa.CheckConstraint("email = lower(email)", name="email_lower_case"),
    )

    email: Mapped[str] = mapped_column(index=True)  # lower case; the invitee finds invitations by it
    role: Mapped[Role] = mapped_column(enum_column(Role, "role"))
    invited_by: Mapped[UUID | None] = mapped_column(sa.ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(default=utcnow, server_default=sa.func.now())
    expires_at: Mapped[datetime]
    accepted_at: Mapped[datetime | None]
    accepted_by: Mapped[UUID | None] = mapped_column(sa.ForeignKey("users.id", ondelete="SET NULL"))
