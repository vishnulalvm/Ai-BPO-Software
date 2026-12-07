from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import func, select

from opsdesk_api.core.repository import Repository

from .models import Membership, User


class UserRepository(Repository):
    async def get(self, user_id: UUID) -> User | None:
        return await self.session.get(User, user_id)

    async def get_by_email(self, email: str) -> User | None:
        """Emails are unique without regard to case."""
        return await self.session.scalar(select(User).where(func.lower(User.email) == email.lower()))

    async def get_membership(self, user_id: UUID, company_id: UUID) -> Membership | None:
        return await self.session.get(Membership, (user_id, company_id))

    async def list_memberships(self, user_id: UUID) -> Sequence[Membership]:
        query = select(Membership).where(Membership.user_id == user_id).order_by(Membership.created_at)
        return (await self.session.scalars(query)).all()
