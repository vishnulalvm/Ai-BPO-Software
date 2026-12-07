from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import select

from opsdesk_api.core.repository import Repository

from .models import Company, CompanySettings, Department


class CompanyRepository(Repository):
    async def get(self, company_id: UUID) -> Company | None:
        return await self.session.get(Company, company_id)

    async def get_by_slug(self, slug: str) -> Company | None:
        return await self.session.scalar(select(Company).where(Company.slug == slug))

    async def list_departments(self, company_id: UUID) -> Sequence[Department]:
        query = select(Department).where(Department.company_id == company_id)
        return (await self.session.scalars(query.order_by(Department.sort_order, Department.name))).all()

    async def get_settings(self, company_id: UUID) -> CompanySettings | None:
        return await self.session.get(CompanySettings, company_id)
