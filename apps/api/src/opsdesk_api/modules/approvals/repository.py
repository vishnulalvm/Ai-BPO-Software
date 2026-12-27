from collections.abc import Collection, Sequence
from uuid import UUID

from sqlalchemy import ColumnElement, Integer, cast, func, select
from sqlalchemy.dialects.postgresql import insert

from opsdesk_api.core.db import utcnow
from opsdesk_api.core.ids import uuid7
from opsdesk_api.core.pagination import paginate
from opsdesk_api.core.repository import Repository
from opsdesk_api.modules.tasks.models import Task, TaskRefCounter

from .enums import ApprovalStatus
from .models import Approval, ApprovalRule, Counterparty
from .rules import Rule, party_key

REF_PREFIX = "APR"
# The counter's name. Lower case, so it can never be an agent's task prefix.
REF_COUNTER = "approval"


def request_facts(approval: Approval) -> dict[str, object]:
    """What an approval request says, for the audit log: the same that the person deciding is shown."""
    return {
        "ref": approval.ref,
        "action": approval.action,
        "reasons": list(approval.reasons),
        "amountMinor": approval.amount_minor,
        "kind": approval.kind.value if approval.kind else None,
        "counterparty": approval.counterparty,
        "approver": approval.approver.value,
        "needed": approval.needed,
    } | ({"call": approval.call} if approval.call is not None else {})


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

    async def latest_for_step(self, task: Task, node_id: str) -> Approval | None:
        """The newest request made at one step of a task, in the round it is in."""
        query = select(Approval).where(*self._at(task, node_id))
        return await self.session.scalar(query.order_by(Approval.requested_at.desc(), Approval.id.desc()).limit(1))

    async def approved_at_step(self, task: Task, node_id: str) -> Sequence[Approval]:
        """Every request made at one step of a task, in the round it is in, that people said yes to."""
        query = select(Approval).where(*self._at(task, node_id), Approval.status == ApprovalStatus.APPROVED)
        return (await self.session.scalars(query.order_by(Approval.requested_at))).all()

    @staticmethod
    def _at(task: Task, node_id: str) -> tuple[ColumnElement[bool], ...]:
        """The requests of one step in this round. The steps of a task that is run again have the ids they
        had, and what people said about the round before must not count for this one."""
        return (
            Approval.company_id == task.company_id,
            Approval.task_id == task.id,
            Approval.node_id == node_id,
            Approval.round == task.round,
        )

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

    async def rules(self, company_id: UUID) -> Sequence[Rule]:
        """The company's rules as the rule engine reads them."""
        return [Rule.of(row) for row in await self.list_rules(company_id)]

    async def new_parties(self, company_id: UUID, names: Collection[str]) -> set[str]:
        """The keys of those among ``names`` that no agent of this company has done anything with."""
        keys = {party_key(name) for name in names if name.strip()}
        if not keys:
            return set()
        query = select(Counterparty.key).where(Counterparty.company_id == company_id, Counterparty.key.in_(keys))
        return keys - set(await self.session.scalars(query))

    async def remember_parties(self, company_id: UUID, names: Collection[str]) -> None:
        """Something was done with these parties: from now on they are not new."""
        rows = {party_key(name): " ".join(name.split()) for name in names if name.strip()}
        if not rows:
            return
        now = utcnow()
        await self.session.execute(
            insert(Counterparty)
            .values(
                [
                    {"id": uuid7(), "company_id": company_id, "key": key, "name": name, "first_seen_at": now}
                    for key, name in sorted(rows.items())
                ]
            )
            .on_conflict_do_nothing(index_elements=["company_id", "key"])
        )
