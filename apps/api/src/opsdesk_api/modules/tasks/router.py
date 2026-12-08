from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query

from opsdesk_api.core.errors import NotFoundError
from opsdesk_api.core.pagination import DEFAULT_LIMIT, Cursor, Limit, Page
from opsdesk_api.deps import CompanyContextDep, SessionDep

from .enums import Priority, TaskStatus
from .models import Schedule
from .repository import ScheduleRepository, TaskRepository, TaskSort
from .schemas import RepeatRuleOut, ScheduleOut, TaskDetail, TaskOut

router = APIRouter(tags=["tasks"])


def schedule_out(schedule: Schedule) -> ScheduleOut:
    return ScheduleOut(
        id=schedule.id,
        title=schedule.title,
        description=schedule.description,
        agent_id=schedule.agent_id,
        priority=schedule.priority,
        repeat=RepeatRuleOut(
            every=schedule.repeat_every,
            time=schedule.time_of_day.strftime("%H:%M"),
            weekday=schedule.weekday,
            month_day=schedule.month_day,
        ),
        paused=schedule.paused,
        created_at=schedule.created_at,
        next_run_at=schedule.next_run_at,
        last_run_at=schedule.last_run_at,
        run_count=schedule.run_count,
    )


@router.get("/tasks")
async def list_tasks(
    context: CompanyContextDep,
    session: SessionDep,
    status: Annotated[
        list[TaskStatus] | None, Query(description="Only these statuses. Repeat to give several.")
    ] = None,
    agent_id: Annotated[UUID | None, Query(alias="agentId")] = None,
    priority: Priority | None = None,
    q: Annotated[str | None, Query(max_length=100, description="Text in the title or the reference.")] = None,
    sort: Annotated[TaskSort, Query(description="`updated`: last changed first. `created`: newest first.")] = "updated",
    cursor: Cursor = None,
    limit: Limit = DEFAULT_LIMIT,
) -> Page[TaskOut]:
    """Tasks, a page at a time. Each has its steps and handoffs; the log comes with the single task."""
    tasks, next_cursor = await TaskRepository(session).list(
        context.company_id,
        statuses=status or (),
        agent_id=agent_id,
        priority=priority,
        search=q.strip() if q else None,
        sort=sort,
        cursor=cursor,
        limit=limit,
    )
    return Page(items=[TaskOut.model_validate(task) for task in tasks], next_cursor=next_cursor)


@router.get("/tasks/{task_id}")
async def get_task(task_id: UUID, context: CompanyContextDep, session: SessionDep) -> TaskDetail:
    task = await TaskRepository(session).get(context.company_id, task_id)
    if task is None:
        raise NotFoundError("This task does not exist.")
    return TaskDetail.model_validate(task)


@router.get("/schedules")
async def list_schedules(context: CompanyContextDep, session: SessionDep) -> list[ScheduleOut]:
    """Repeating tasks, the next to run first."""
    schedules = await ScheduleRepository(session).list(context.company_id)
    return [schedule_out(schedule) for schedule in schedules]
