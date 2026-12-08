from collections.abc import Sequence
from datetime import datetime
from uuid import UUID

from sqlalchemy import func, select

from opsdesk_api.core.repository import Repository
from opsdesk_api.modules.companies.models import Company

from .enums import Role
from .models import Invitation, Membership, User


class UserRepository(Repository):
    async def get(self, user_id: UUID) -> User | None:
        return await self.session.get(User, user_id)

    async def get_by_email(self, email: str) -> User | None:
        """Emails are unique without regard to case."""
        return await self.session.scalar(select(User).where(func.lower(User.email) == email.lower()))

    async def get_by_external_auth_id(self, external_auth_id: str) -> User | None:
        return await self.session.scalar(select(User).where(User.external_auth_id == external_auth_id))

    async def get_membership(self, user_id: UUID, company_id: UUID) -> Membership | None:
        return await self.session.get(Membership, (user_id, company_id))

    async def list_memberships(self, user_id: UUID) -> Sequence[Membership]:
        query = select(Membership).where(Membership.user_id == user_id).order_by(Membership.created_at)
        return (await self.session.scalars(query)).all()

    async def list_companies(self, user_id: UUID) -> list[tuple[Membership, Company]]:
        """The user's memberships with their companies, by company name."""
        query = (
            select(Membership, Company)
            .join(Company, Company.id == Membership.company_id)
            .where(Membership.user_id == user_id)
            .order_by(Company.name, Company.id)
        )
        return [(membership, company) for membership, company in await self.session.execute(query)]


class MemberRepository(Repository):
    """The people in one company and the invitations to join it."""

    async def list(self, company_id: UUID) -> list[tuple[Membership, User]]:
        query = (
            select(Membership, User)
            .join(User, User.id == Membership.user_id)
            .where(Membership.company_id == company_id)
            .order_by(User.name, User.id)
        )
        return [(membership, user) for membership, user in await self.session.execute(query)]

    async def get(self, company_id: UUID, user_id: UUID) -> tuple[Membership, User] | None:
        query = (
            select(Membership, User)
            .join(User, User.id == Membership.user_id)
            .where(Membership.company_id == company_id, Membership.user_id == user_id)
        )
        row = (await self.session.execute(query)).one_or_none()
        return None if row is None else (row[0], row[1])

    async def lock_owners(self, company_id: UUID) -> Sequence[UUID]:
        """The owners' user ids, with their rows locked until the transaction ends.

        Call before changing or removing an owner, so two requests cannot each remove "the other" last owner.
        """
        query = select(Membership.user_id).where(Membership.company_id == company_id, Membership.role == Role.OWNER)
        return (await self.session.scalars(query.with_for_update())).all()

    async def is_member(self, company_id: UUID, email: str) -> bool:
        query = (
            select(Membership.user_id)
            .join(User, User.id == Membership.user_id)
            .where(Membership.company_id == company_id, func.lower(User.email) == email.lower())
        )
        return (await self.session.scalar(query)) is not None

    async def list_invitations(self, company_id: UUID) -> Sequence[Invitation]:
        """Invitations that were not accepted yet, newest first. Expired ones are included."""
        query = select(Invitation).where(Invitation.company_id == company_id, Invitation.accepted_at.is_(None))
        return (await self.session.scalars(query.order_by(Invitation.created_at.desc(), Invitation.id))).all()

    async def get_invitation(self, company_id: UUID, invitation_id: UUID) -> Invitation | None:
        query = select(Invitation).where(Invitation.company_id == company_id, Invitation.id == invitation_id)
        return await self.session.scalar(query)

    async def get_pending_invitation(self, company_id: UUID, email: str) -> Invitation | None:
        query = select(Invitation).where(
            Invitation.company_id == company_id, Invitation.email == email.lower(), Invitation.accepted_at.is_(None)
        )
        return await self.session.scalar(query)

    async def open_invitations_for(self, email: str, now: datetime) -> Sequence[Invitation]:
        """Invitations in any company that this address can still accept."""
        query = select(Invitation).where(
            Invitation.email == email.lower(), Invitation.accepted_at.is_(None), Invitation.expires_at > now
        )
        return (await self.session.scalars(query.order_by(Invitation.created_at))).all()
