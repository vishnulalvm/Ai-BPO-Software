"""Telling the workflow engine that a task needs its attention. See ``TaskSignal``."""

from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from .enums import TaskStatus
from .models import Task, TaskSignal


def wake_engine(session: AsyncSession, task: Task) -> None:
    """Leave a note for the engine, in the current transaction. Call it after every change a person makes
    to a task that the engine must follow: a new task, a pause, a decision, a handoff."""
    session.add(TaskSignal(company_id=task.company_id, task_id=task.id))


async def wake_queued_tasks(session: AsyncSession, company_id: UUID, agent_id: UUID) -> None:
    """The agent can work again (resumed, or switched on): let the engine start what waited for it."""
    waiting = sa.select(sa.func.gen_random_uuid(), Task.company_id, Task.id).where(
        Task.company_id == company_id, Task.agent_id == agent_id, Task.status == TaskStatus.QUEUED
    )
    await session.execute(sa.insert(TaskSignal).from_select(["id", "company_id", "task_id"], waiting))
