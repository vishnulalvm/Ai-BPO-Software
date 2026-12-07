from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import select

from opsdesk_api.core.repository import Repository

from .models import Integration


class IntegrationRepository(Repository):
    async def list(self, company_id: UUID) -> Sequence[Integration]:
        query = select(Integration).where(Integration.company_id == company_id).order_by(Integration.name)
        return (await self.session.scalars(query)).all()

    async def get(self, company_id: UUID, integration_id: UUID) -> Integration | None:
        query = select(Integration).where(Integration.company_id == company_id, Integration.id == integration_id)
        return await self.session.scalar(query)
