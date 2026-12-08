from collections.abc import Collection, Sequence
from typing import Literal
from uuid import UUID

from sqlalchemy import or_, select
from sqlalchemy.orm import selectinload

from opsdesk_api.core.db import utcnow
from opsdesk_api.core.pagination import paginate
from opsdesk_api.core.repository import Repository

from .enums import EventTone, Priority, TaskStatus
from .models import Schedule, Task, TaskEvent

# "updated": most recently changed first. "created": newest first.
TaskSort = Literal["updated", "created"]


class TaskRepository(Repository):
    async def list(
        self,
        company_id: UUID,
        *,
        statuses: Collection[TaskStatus] = (),
        agent_id: UUID | None = None,
        priority: Priority | None = None,
        search: str | None = None,
        sort: TaskSort = "updated",
        cursor: str | None = None,
        limit: int = 50,
    ) -> tuple[Sequence[Task], str | None]:
        """One page of tasks, newest first, and the cursor for the next page.

        Each task comes with its steps and handoffs (a card shows the current step) but not its log:
        use ``get`` for that.
        """
        query = select(Task).where(Task.company_id == company_id).options(*_SUMMARY)
        if statuses:
            query = query.where(Task.status.in_(statuses))
        if agent_id is not None:
            query = query.where(Task.agent_id == agent_id)
        if priority is not None:
            query = query.where(Task.priority == priority)
        if search:
            pattern = f"%{_escape_like(search)}%"
            query = query.where(or_(Task.title.ilike(pattern, escape="\\"), Task.ref.ilike(pattern, escape="\\")))
        newest_first = Task.created_at if sort == "created" else Task.updated_at
        return await paginate(
            self.session, query, newest_first=newest_first, row_id=Task.id, cursor=cursor, limit=limit
        )

    async def get(self, company_id: UUID, task_id: UUID) -> Task | None:
        """One task with its steps, log and handoffs."""
        query = select(Task).where(Task.company_id == company_id, Task.id == task_id)
        return await self.session.scalar(query.options(*_DETAIL))

    async def get_by_ref(self, company_id: UUID, ref: str) -> Task | None:
        query = select(Task).where(Task.company_id == company_id, Task.ref == ref)
        return await self.session.scalar(query.options(*_DETAIL))

    async def add_event(self, task: Task, message: str, tone: EventTone = EventTone.INFO) -> TaskEvent:
        """Append a line to the task's log."""
        event = TaskEvent(company_id=task.company_id, task_id=task.id, at=utcnow(), message=message, tone=tone)
        return await self.add(event)


_SUMMARY = (selectinload(Task.steps), selectinload(Task.handoffs))
_DETAIL = (*_SUMMARY, selectinload(Task.events))


def _escape_like(text: str) -> str:
    """Make %, _ and \\ in what a person typed match themselves."""
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


class ScheduleRepository(Repository):
    async def list(self, company_id: UUID) -> Sequence[Schedule]:
        query = select(Schedule).where(Schedule.company_id == company_id).order_by(Schedule.next_run_at)
        return (await self.session.scalars(query)).all()

    async def get(self, company_id: UUID, schedule_id: UUID) -> Schedule | None:
        query = select(Schedule).where(Schedule.company_id == company_id, Schedule.id == schedule_id)
        return await self.session.scalar(query)
