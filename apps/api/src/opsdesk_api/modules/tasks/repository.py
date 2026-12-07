from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from opsdesk_api.core.db import utcnow
from opsdesk_api.core.repository import Repository

from .enums import EventTone, TaskStatus
from .models import Schedule, Task, TaskEvent


class TaskRepository(Repository):
    async def list(
        self,
        company_id: UUID,
        *,
        status: TaskStatus | None = None,
        agent_id: UUID | None = None,
        limit: int = 200,
        offset: int = 0,
    ) -> Sequence[Task]:
        """Tasks without their steps and log, most recently updated first. Use ``get`` for the detail."""
        query = select(Task).where(Task.company_id == company_id)
        if status is not None:
            query = query.where(Task.status == status)
        if agent_id is not None:
            query = query.where(Task.agent_id == agent_id)
        query = query.order_by(Task.updated_at.desc(), Task.id).limit(limit).offset(offset)
        return (await self.session.scalars(query)).all()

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


_DETAIL = (selectinload(Task.steps), selectinload(Task.events), selectinload(Task.handoffs))


class ScheduleRepository(Repository):
    async def list(self, company_id: UUID) -> Sequence[Schedule]:
        query = select(Schedule).where(Schedule.company_id == company_id).order_by(Schedule.next_run_at)
        return (await self.session.scalars(query)).all()

    async def get(self, company_id: UUID, schedule_id: UUID) -> Schedule | None:
        query = select(Schedule).where(Schedule.company_id == company_id, Schedule.id == schedule_id)
        return await self.session.scalar(query)
