from datetime import time
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response, status

from opsdesk_api.core.errors import NotFoundError
from opsdesk_api.core.pagination import DEFAULT_LIMIT, Cursor, Limit, Page
from opsdesk_api.deps import CompanyContextDep, SessionDep, require
from opsdesk_api.modules.approvals.schemas import ApprovalOut
from opsdesk_api.modules.files.schemas import FileIds
from opsdesk_api.modules.identity.context import CompanyContext
from opsdesk_api.modules.identity.permissions import Permission
from opsdesk_api.modules.system.idempotency import IdempotencyDep, Reply

from .enums import Priority, TaskStatus
from .models import Schedule
from .repository import ScheduleRepository, TaskRepository, TaskSort
from .schemas import (
    RepeatRuleIn,
    RepeatRuleOut,
    ScheduleCreate,
    ScheduleOut,
    ScheduleRunOut,
    ScheduleUpdate,
    TaskActionIn,
    TaskAgainIn,
    TaskChangeOut,
    TaskCount,
    TaskCreate,
    TaskDetail,
    TaskHandoffIn,
    TaskOut,
    TaskSummary,
    TaskUpdate,
)
from .service import NewTask, Rule, ScheduleRun, ScheduleService, TaskChange, TaskService
from .state import Command

router = APIRouter(tags=["tasks"])

CreatesTasks = Annotated[CompanyContext, Depends(require(Permission.TASKS_CREATE))]
ManagesTasks = Annotated[CompanyContext, Depends(require(Permission.TASKS_MANAGE))]
ManagesSchedules = Annotated[CompanyContext, Depends(require(Permission.SCHEDULES_MANAGE))]


def task_change_out(change: TaskChange) -> TaskChangeOut:
    return TaskChangeOut(
        task=TaskDetail.model_validate(change.task),
        approvals=[ApprovalOut.model_validate(approval) for approval in change.approvals],
    )


def schedule_run_out(run: ScheduleRun) -> ScheduleRunOut:
    return ScheduleRunOut(
        schedules=[schedule_out(schedule) for schedule in run.schedules],
        tasks=[TaskDetail.model_validate(task) for task in run.tasks],
    )


def rule_of(repeat: RepeatRuleIn) -> Rule:
    return Rule(repeat.every, time.fromisoformat(repeat.time), weekday=repeat.weekday, month_day=repeat.month_day)


def schedule_out(schedule: Schedule) -> ScheduleOut:
    return ScheduleOut(
        id=schedule.id,
        title=schedule.title,
        description=schedule.description,
        agent_id=schedule.agent_id,
        flow_id=schedule.flow_id,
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
    flow_id: Annotated[UUID | None, Query(alias="flowId")] = None,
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
        flow_id=flow_id,
        priority=priority,
        search=q.strip() if q else None,
        sort=sort,
        cursor=cursor,
        limit=limit,
    )
    return Page(items=[TaskOut.model_validate(task) for task in tasks], next_cursor=next_cursor)


@router.get("/tasks/summary")
async def summarise_tasks(context: CompanyContextDep, session: SessionDep) -> TaskSummary:
    """Task counts by agent and status, for totals on screens that load only part of the task list."""
    counts = await TaskRepository(session).count_by_agent_and_status(context.company_id)
    return TaskSummary(
        counts=[TaskCount(agent_id=agent_id, status=status, count=count) for agent_id, status, count in counts]
    )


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


@router.post("/tasks", status_code=status.HTTP_201_CREATED, response_model=TaskDetail)
async def create_task(
    body: TaskCreate, context: CreatesTasks, session: SessionDep, idempotency: IdempotencyDep
) -> Reply:
    """Give a task to an agent, or to a flow, whose first stage names the first agent. The reference
    ("ACC-7843") is the next one for the agent's prefix.

    The task is `queued` in the answer. The workflow engine starts it, and the event stream says when."""

    async def work() -> TaskDetail:
        task = await TaskService(session, context).create(
            NewTask(
                title=body.title,
                description=body.description,
                agent_id=body.agent_id,
                flow_id=body.flow_id,
                priority=body.priority,
                route=body.route,
                files=body.files,
            )
        )
        return TaskDetail.model_validate(task)

    return await idempotency.run(work, status_code=status.HTTP_201_CREATED)


@router.post("/tasks/{task_id}/actions")
async def act_on_task(task_id: UUID, body: TaskActionIn, context: ManagesTasks, session: SessionDep) -> TaskChangeOut:
    """Pause, resume, retry, skip or cancel. 409 when the task's status does not allow it.

    Pause takes hold after the step that is running. Retry starts the failed step again. Skip goes on without
    it, or, at a decision, with the answer you give. An approval cannot be skipped. Cancelling a task that
    waits for approval also closes its approval request.
    """
    change = await TaskService(session, context).act(task_id, Command(body.action), note=body.note, answer=body.answer)
    return task_change_out(change)


@router.patch("/tasks/{task_id}")
async def update_task(task_id: UUID, body: TaskUpdate, context: ManagesTasks, session: SessionDep) -> TaskDetail:
    task = await TaskService(session, context).set_priority(task_id, body.priority)
    return TaskDetail.model_validate(task)


@router.post("/tasks/{task_id}/handoff")
async def hand_off_task(task_id: UUID, body: TaskHandoffIn, context: ManagesTasks, session: SessionDep) -> TaskDetail:
    """Move the task to another agent, who starts it from the top. Not while it waits for approval. A task
    that goes through a flow stays in its stage, which that agent now does, and goes on from there."""
    task = await TaskService(session, context).hand_off(task_id, body.to_agent_id, body.note)
    return TaskDetail.model_validate(task)


@router.post("/tasks/{task_id}/again")
async def run_task_again(task_id: UUID, body: TaskAgainIn, context: ManagesTasks, session: SessionDep) -> TaskDetail:
    """Have a completed or rejected task done again from the top, by the agent that has it or by one that
    worked on it before. The agent is told the note, and still has what was found the first time.
    409 for any other status: a failed task is retried.

    A task that goes through a flow begins again at one of its stages, and goes on from there."""
    task = await TaskService(session, context).again(task_id, body.note, body.agent_id, body.stage)
    return TaskDetail.model_validate(task)


@router.post("/tasks/{task_id}/files")
async def attach_files(task_id: UUID, body: FileIds, context: ManagesTasks, session: SessionDep) -> TaskDetail:
    """Attach files you uploaded (``POST /files``) to the task. The agent can read them from its next step
    on. A file that is already on the task is left as it is."""
    return TaskDetail.model_validate(await TaskService(session, context).attach(task_id, body.file_ids))


@router.delete("/tasks/{task_id}/files/{file_id}")
async def remove_file(task_id: UUID, file_id: UUID, context: ManagesTasks, session: SessionDep) -> TaskDetail:
    """Take a file off the task. Unless it is also on another task or in a chat, it is deleted."""
    return TaskDetail.model_validate(await TaskService(session, context).detach(task_id, file_id))


@router.post("/schedules", status_code=status.HTTP_201_CREATED, response_model=ScheduleRunOut)
async def create_schedule(
    body: ScheduleCreate, context: ManagesSchedules, session: SessionDep, idempotency: IdempotencyDep
) -> Reply:
    """Make a task repeat, for an agent or for a flow. The next run is worked out in the company's time zone."""

    async def work() -> ScheduleRunOut:
        run = await ScheduleService(session, context).create(
            title=body.title,
            description=body.description,
            agent_id=body.agent_id,
            flow_id=body.flow_id,
            priority=body.priority,
            rule=rule_of(body.repeat),
            run_now=body.run_now,
        )
        return schedule_run_out(run)

    return await idempotency.run(work, status_code=status.HTTP_201_CREATED)


@router.patch("/schedules/{schedule_id}")
async def update_schedule(
    schedule_id: UUID, body: ScheduleUpdate, context: ManagesSchedules, session: SessionDep
) -> ScheduleOut:
    """Pause or resume, or change the priority or the rule. A new rule or a resume counts from now."""
    schedule = await ScheduleService(session, context).update(
        schedule_id,
        paused=body.paused,
        priority=body.priority,
        rule=rule_of(body.repeat) if body.repeat else None,
    )
    return schedule_out(schedule)


@router.delete("/schedules/{schedule_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_schedule(schedule_id: UUID, context: ManagesSchedules, session: SessionDep) -> Response:
    """Stop repeating. Tasks the schedule already created stay."""
    await ScheduleService(session, context).delete(schedule_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/schedules/{schedule_id}/run", response_model=ScheduleRunOut)
async def run_schedule(
    schedule_id: UUID, context: ManagesSchedules, session: SessionDep, idempotency: IdempotencyDep
) -> Reply:
    """Create a task from the schedule now. Its next run stays where it was."""

    async def work() -> ScheduleRunOut:
        return schedule_run_out(await ScheduleService(session, context).run_now(schedule_id))

    return await idempotency.run(work)
