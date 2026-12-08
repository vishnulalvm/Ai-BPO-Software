from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import select

from opsdesk_api.core.pagination import paginate
from opsdesk_api.core.repository import Repository

from .enums import ApprovalStatus
from .models import Approval, ApprovalRule


class ApprovalRepository(Repository):
    async def list(self, company_id: UUID, *, status: ApprovalStatus | None = None) -> Sequence[Approval]:
        """Newest request first."""
        query = select(Approval).where(Approval.company_id == company_id)
        if status is not None:
            query = query.where(Approval.status == status)
        return (await self.session.scalars(query.order_by(Approval.requested_at.desc(), Approval.id))).all()

    async def page(
        self,
        company_id: UUID,
        *,
        status: ApprovalStatus | None = None,
        task_id: UUID | None = None,
        cursor: str | None = None,
        limit: int = 50,
    ) -> tuple[Sequence[Approval], str | None]:
        """One page, newest request first, and the cursor for the next page."""
        query = select(Approval).where(Approval.company_id == company_id)
        if status is not None:
            query = query.where(Approval.status == status)
        if task_id is not None:
            query = query.where(Approval.task_id == task_id)
        return await paginate(
            self.session, query, newest_first=Approval.requested_at, row_id=Approval.id, cursor=cursor, limit=limit
        )

    async def get(self, company_id: UUID, approval_id: UUID) -> Approval | None:
        query = select(Approval).where(Approval.company_id == company_id, Approval.id == approval_id)
        return await self.session.scalar(query)

    async def lock(self, company_id: UUID, approval_id: UUID) -> Approval | None:
        query = select(Approval).where(Approval.company_id == company_id, Approval.id == approval_id)
        return await self.session.scalar(query.with_for_update().execution_options(populate_existing=True))

    async def lock_pending_for_task(self, company_id: UUID, task_id: UUID) -> Sequence[Approval]:
        query = select(Approval).where(
            Approval.company_id == company_id, Approval.task_id == task_id, Approval.status == ApprovalStatus.PENDING
        )
        return (await self.session.scalars(query.with_for_update().execution_options(populate_existing=True))).all()

    async def list_rules(self, company_id: UUID) -> Sequence[ApprovalRule]:
        query = select(ApprovalRule).where(ApprovalRule.company_id == company_id)
        return (await self.session.scalars(query.order_by(ApprovalRule.sort_order, ApprovalRule.key))).all()
