from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import select

from opsdesk_api.core.repository import Repository
from opsdesk_api.modules.agents.enums import ModelProvider

from .models import ProviderKey


class ProviderKeyRepository(Repository):
    async def list(self, company_id: UUID) -> Sequence[ProviderKey]:
        return (await self.session.scalars(select(ProviderKey).where(ProviderKey.company_id == company_id))).all()

    async def get(self, company_id: UUID, provider: ModelProvider, *, lock: bool = False) -> ProviderKey | None:
        query = select(ProviderKey).where(ProviderKey.company_id == company_id, ProviderKey.provider == provider)
        return await self.session.scalar(query.with_for_update() if lock else query)
