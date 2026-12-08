from datetime import datetime
from uuid import UUID

from opsdesk_api.core.schemas import ApiModel

from .enums import EventTone, HandoffBy, Priority, RepeatEvery, StepState, TaskStatus


class TaskStepOut(ApiModel):
    id: UUID
    label: str
    detail: str | None
    state: StepState
    # When the step finished. Null while it is pending or current.
    at: datetime | None


class TaskEventOut(ApiModel):
    id: UUID
    at: datetime
    message: str
    tone: EventTone


class HandoffOut(ApiModel):
    id: UUID
    from_agent_id: UUID
    to_agent_id: UUID
    at: datetime
    # A person moved the task, or the agent passed it on by itself.
    by: HandoffBy
    note: str | None


class TaskSource(ApiModel):
    document: str
    channel: str


class TaskFieldOut(ApiModel):
    label: str
    value: str
    # Show in the monospace face: ids, amounts, dates.
    mono: bool = False
    emphasis: bool = False


class TaskValidation(ApiModel):
    ok: bool
    text: str


class TaskOut(ApiModel):
    id: UUID
    # The reference people read and quote, e.g. "ACC-7842". Unique in the company.
    ref: str
    title: str
    description: str
    category: str
    agent_id: UUID
    status: TaskStatus
    priority: Priority
    created_at: datetime
    updated_at: datetime
    # Set when the task was completed, failed, rejected or cancelled.
    finished_at: datetime | None
    # 0 to 100. Only meaningful while the task is open.
    progress: int
    eta_minutes: int | None
    source: TaskSource | None
    # Facts the agent read from the source document.
    fields: list[TaskFieldOut]
    validation: TaskValidation | None
    output: str | None
    failure: str | None
    # Set when a repeating schedule created the task.
    schedule_id: UUID | None
    # Agents still to work on this task, in order.
    route: list[UUID]
    steps: list[TaskStepOut]
    # Every pass from one agent to another, oldest first.
    handoffs: list[HandoffOut]


class TaskDetail(TaskOut):
    # The task's log, oldest first.
    events: list[TaskEventOut]


class RepeatRuleOut(ApiModel):
    every: RepeatEvery
    # 24-hour "HH:MM" in the company's time zone.
    time: str
    # For "week": 0 = Sunday … 6 = Saturday.
    weekday: int | None
    # For "month": 1 to 28.
    month_day: int | None


class ScheduleOut(ApiModel):
    id: UUID
    title: str
    description: str
    agent_id: UUID
    priority: Priority
    repeat: RepeatRuleOut
    paused: bool
    created_at: datetime
    next_run_at: datetime
    last_run_at: datetime | None
    run_count: int
