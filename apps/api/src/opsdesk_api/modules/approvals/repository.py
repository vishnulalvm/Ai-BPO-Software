from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import Integer, cast, func, select
from sqlalchemy.dialects.postgresql import insert

from opsdesk_api.core.pagination import paginate
from opsdesk_api.core.repository import Repository
from opsdesk_api.modules.tasks.models import TaskRefCounter

from .enums import ApprovalStatus
from .models import Approval, ApprovalRule

REF_PREFIX = "APR"
# The counter's name. Lower case, so it can never be an agent's task prefix.
REF_COUNTER = "approval"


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

    async def latest_for_step(self, company_id: UUID, task_id: UUID, node_id: str) -> Approval | None:
        """The newest request made at one step of a task."""
        query = select(Approval).where(
            Approval.company_id == company_id, Approval.task_id == task_id, Approval.node_id == node_id
        )
        return await self.session.scalar(query.order_by(Approval.requested_at.desc(), Approval.id.desc()).limit(1))

    async def asked_steps(self, company_id: UUID, task_id: UUID) -> set[str]:
        """The steps of a task at which a request was made."""
        query = select(Approval.node_id).where(
            Approval.company_id == company_id, Approval.task_id == task_id, Approval.node_id.is_not(None)
        )
        return {node_id for node_id in await self.session.scalars(query) if node_id}

    async def next_ref(self, company_id: UUID) -> str:
        """The next reference: "APR-312" after "APR-311". Safe when two requests are made at once."""
        highest = (
            select(func.coalesce(func.max(cast(func.substring(Approval.ref, r"-(\d+)$"), Integer)), 100))
            .where(Approval.company_id == company_id, Approval.ref.like(f"{REF_PREFIX}-%"))
            .scalar_subquery()
        )
        statement = (
            insert(TaskRefCounter)
            .values(company_id=company_id, prefix=REF_COUNTER, last_number=highest + 1)
            .on_conflict_do_update(
                index_elements=["company_id", "prefix"], set_={"last_number": TaskRefCounter.last_number + 1}
            )
            .returning(TaskRefCounter.last_number)
        )
        return f"{REF_PREFIX}-{await self.session.scalar(statement)}"

    async def list_rules(self, company_id: UUID) -> Sequence[ApprovalRule]:
        query = select(ApprovalRule).where(ApprovalRule.company_id == company_id)
        return (await self.session.scalars(query.order_by(ApprovalRule.sort_order, ApprovalRule.key))).all()
