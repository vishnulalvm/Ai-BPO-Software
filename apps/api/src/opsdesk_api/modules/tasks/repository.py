from collections.abc import Collection, Sequence
from datetime import datetime
from typing import Literal
from uuid import UUID

from sqlalchemy import Integer, cast, func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from opsdesk_api.core.db import utcnow
from opsdesk_api.core.pagination import paginate
from opsdesk_api.core.repository import Repository
from opsdesk_api.modules.files.enums import FileStatus
from opsdesk_api.modules.files.models import Attachment, File

from .enums import EventTone, Priority, TaskStatus
from .models import Schedule, Task, TaskEvent, TaskRefCounter, TaskWait

# "updated": most recently changed first. "created": newest first.
TaskSort = Literal["updated", "created"]


class TaskRepository(Repository):
    async def list(
        self,
        company_id: UUID,
        *,
        statuses: Collection[TaskStatus] = (),
        agent_id: UUID | None = None,
        flow_id: UUID | None = None,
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
        if flow_id is not None:
            query = query.where(Task.flow_id == flow_id)
        if priority is not None:
            query = query.where(Task.priority == priority)
        if search:
            pattern = f"%{_escape_like(search)}%"
            query = query.where(or_(Task.title.ilike(pattern, escape="\\"), Task.ref.ilike(pattern, escape="\\")))
        newest_first = Task.created_at if sort == "created" else Task.updated_at
        return await paginate(
            self.session, query, newest_first=newest_first, row_id=Task.id, cursor=cursor, limit=limit
        )

    async def count_by_agent_and_status(self, company_id: UUID) -> Sequence[tuple[UUID, TaskStatus, int]]:
        query = (
            select(Task.agent_id, Task.status, func.count())
            .where(Task.company_id == company_id)
            .group_by(Task.agent_id, Task.status)
            .order_by(Task.agent_id, Task.status)
        )
        return [(agent_id, status, count) for agent_id, status, count in (await self.session.execute(query)).all()]

    async def get(self, company_id: UUID, task_id: UUID) -> Task | None:
        """One task with its steps, log and handoffs."""
        query = select(Task).where(Task.company_id == company_id, Task.id == task_id)
        return await self.session.scalar(query.options(*_DETAIL))

    async def lock(self, company_id: UUID, task_id: UUID) -> Task | None:
        """The task with everything on it, locked until the transaction ends: one change at a time."""
        # The task it is a part of comes first, so that two changes never wait for each other: cancelling a
        # task locks it and then its parts, and a part that ends leaves a note about the task above it.
        above = select(Task.parent_id).where(Task.id == task_id).scalar_subquery()
        await self.session.execute(
            select(Task.id)
            .where(Task.company_id == company_id, Task.id == above)
            .with_for_update(key_share=True, read=True)
        )
        query = select(Task).where(Task.company_id == company_id, Task.id == task_id).with_for_update()
        return await self.session.scalar(query.options(*_DETAIL).execution_options(populate_existing=True))

    async def reload(self, task: Task) -> Task:
        """Read the task again after changing its steps, log or handoffs, so the collections match the database."""
        await self.session.flush()
        query = select(Task).where(Task.id == task.id).options(*_DETAIL).execution_options(populate_existing=True)
        return (await self.session.scalars(query)).one()

    async def next_ref(self, company_id: UUID, prefix: str) -> str:
        """The next reference for the prefix: "ACC-7843" after "ACC-7842". Safe when two tasks are made at once.

        The first use of a prefix starts after the highest number already on a task (the demo data has some),
        or at 1001.
        """
        highest = (
            select(func.coalesce(func.max(cast(func.substring(Task.ref, r"-(\d+)$"), Integer)), 1000))
            .where(Task.company_id == company_id, Task.ref.like(f"{prefix}-%"))
            .scalar_subquery()
        )
        statement = (
            insert(TaskRefCounter)
            .values(company_id=company_id, prefix=prefix, last_number=highest + 1)
            .on_conflict_do_update(
                index_elements=["company_id", "prefix"], set_={"last_number": TaskRefCounter.last_number + 1}
            )
            .returning(TaskRefCounter.last_number)
        )
        number = await self.session.scalar(statement)
        return f"{prefix}-{number}"

    async def get_by_ref(self, company_id: UUID, ref: str) -> Task | None:
        query = select(Task).where(Task.company_id == company_id, Task.ref == ref)
        return await self.session.scalar(query.options(*_DETAIL))

    async def add_event(self, task: Task, message: str, tone: EventTone = EventTone.INFO) -> TaskEvent:
        """Append a line to the task's log."""
        event = TaskEvent(company_id=task.company_id, task_id=task.id, at=utcnow(), message=message, tone=tone)
        return await self.add(event)


_SUMMARY = (
    selectinload(Task.steps),
    selectinload(Task.handoffs),
    selectinload(Task.files),
    selectinload(Task.parent),
    selectinload(Task.parts).selectinload(Task.waits),
    selectinload(Task.waits).selectinload(TaskWait.on),
    selectinload(Task.flow),
    selectinload(Task.stages),
)
_DETAIL = (*_SUMMARY, selectinload(Task.events), selectinload(Task.followers))


async def files_built_on(session: AsyncSession, task_id: UUID) -> list[File]:
    """The files agents created for the parts that this one builds on, oldest first: not this part's own work."""
    query = (
        select(File)
        .join(Attachment, Attachment.file_id == File.id)
        .join(TaskWait, TaskWait.on_id == Attachment.task_id)
        .where(TaskWait.task_id == task_id, File.made, File.status == FileStatus.READY)
        .order_by(File.created_at, File.id)
    )
    return list((await session.scalars(query)).unique())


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

    async def lock(self, company_id: UUID, schedule_id: UUID) -> Schedule | None:
        query = select(Schedule).where(Schedule.company_id == company_id, Schedule.id == schedule_id)
        return await self.session.scalar(query.with_for_update().execution_options(populate_existing=True))

    async def lock_due(self, company_id: UUID, now: datetime) -> Sequence[Schedule]:
        """Schedules whose time has come, locked. One that another request is running right now is skipped."""
        query = select(Schedule).where(
            Schedule.company_id == company_id, Schedule.paused.is_(False), Schedule.next_run_at <= now
        )
        query = query.order_by(Schedule.next_run_at).with_for_update(skip_locked=True)
        return (await self.session.scalars(query.execution_options(populate_existing=True))).all()
