from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import func, select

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

    async def lock(self, company_id: UUID) -> Company | None:
        query = select(Company).where(Company.id == company_id).with_for_update()
        return await self.session.scalar(query.execution_options(populate_existing=True))

    async def lock_settings(self, company_id: UUID) -> CompanySettings | None:
        query = select(CompanySettings).where(CompanySettings.company_id == company_id).with_for_update()
        return await self.session.scalar(query.execution_options(populate_existing=True))

    async def get_department(self, company_id: UUID, department_id: UUID) -> Department | None:
        query = select(Department).where(Department.company_id == company_id, Department.id == department_id)
        return await self.session.scalar(query.with_for_update())

    async def department_name_taken(self, company_id: UUID, name: str, *, except_id: UUID | None = None) -> bool:
        query = select(Department.id).where(
            Department.company_id == company_id, func.lower(Department.name) == name.lower()
        )
        if except_id is not None:
            query = query.where(Department.id != except_id)
        return await self.session.scalar(query.limit(1)) is not None

    async def next_department_order(self, company_id: UUID) -> int:
        query = select(func.max(Department.sort_order)).where(Department.company_id == company_id)
        highest = await self.session.scalar(query)
        return 0 if highest is None else highest + 1
