from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, StringConstraints, model_validator

from opsdesk_api.core.schemas import ApiInput, ApiModel
from opsdesk_api.modules.approvals.schemas import ApprovalOut
from opsdesk_api.modules.files.schemas import FileOut

from .enums import Difficulty, EventTone, HandoffBy, Priority, RepeatEvery, StepState, Stopped, TaskStatus


class TaskStepOut(ApiModel):
    id: UUID
    label: str
    detail: str | None
    state: StepState
    # When the step finished. Null while it is pending or current.
    at: datetime | None
    # What the agent does at this step right now, in a few words. Null when it does nothing.
    doing: str | None
    # The step failed and is a decision: the answers a person can give instead of the agent.
    choices: list[str] | None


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


class LinkedTask(ApiModel):
    """The task this one is a part of, or one of its parts, as a line."""

    id: UUID
    ref: str
    title: str
    agent_id: UUID
    status: TaskStatus
    # What the lead said about it. Null: it is no part.
    difficulty: Difficulty | None
    # How often the lead read its report and sent it back.
    sent_back: int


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
    # Why a failed task waits for a person: something is missing, or its work was sent back as often as an
    # agent may send it. Null: an error stopped it.
    stopped: Stopped | None
    # Set when a repeating schedule created the task.
    schedule_id: UUID | None
    # Agents still to work on this task, in order.
    route: list[UUID]
    # The files attached to the task, in the order they were attached. Agents can read the ready ones.
    files: list[FileOut]
    steps: list[TaskStepOut]
    # Every pass from one agent to another, oldest first.
    handoffs: list[HandoffOut]
    # In a hierarchy: the task this one is a part of, and the parts it was split into, oldest first.
    parent: LinkedTask | None
    parts: list[LinkedTask]


class TaskDetail(TaskOut):
    # The task's log, oldest first.
    events: list[TaskEventOut]


class TaskCount(ApiModel):
    agent_id: UUID
    status: TaskStatus
    count: int


class TaskSummary(ApiModel):
    """How many tasks each agent has in each status. Pairs with no task are left out."""

    counts: list[TaskCount]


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


# Requests

Title = Annotated[str, StringConstraints(min_length=1, max_length=200)]
LongText = Annotated[str, StringConstraints(max_length=4000)]
ClockTime = Annotated[str, StringConstraints(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")]


class TaskCreate(ApiInput):
    title: Title
    description: LongText = ""
    agent_id: UUID
    priority: Priority = Priority.MEDIUM
    # Agents to hand off to after the first one, in order. Empty: follow the agent's workflow.
    route: list[UUID] = Field(default_factory=list, max_length=10)
    # Files the request comes with: ids from POST /files, uploaded by you and ready.
    files: list[UUID] = Field(default_factory=list, max_length=10)


class TaskActionIn(ApiInput):
    # "skip": go on without the step that failed.
    action: Literal["pause", "resume", "retry", "skip", "cancel"]
    # With "retry": what the agent should know this time. It is told it, word for word. With "skip": why.
    note: Annotated[str, StringConstraints(max_length=500)] | None = None
    # With "skip" at a decision, which needs one: the answer to go on with, one of the step's ``choices``.
    answer: Annotated[str, StringConstraints(max_length=200)] | None = None

    @model_validator(mode="after")
    def fits(self) -> "TaskActionIn":
        if self.note is not None and self.action not in ("retry", "skip"):
            raise ValueError("A note goes with a retry or a skip only.")
        if self.answer is not None and self.action != "skip":
            raise ValueError("An answer goes with a skip only.")
        return self


class TaskUpdate(ApiInput):
    priority: Priority


class TaskHandoffIn(ApiInput):
    to_agent_id: UUID
    note: Annotated[str, StringConstraints(max_length=500)] | None = None


class TaskAgainIn(ApiInput):
    # What should be different this time. The agent is told it, word for word.
    note: Annotated[str, StringConstraints(max_length=500)] | None = None
    # The agent that has the task, when left out. Else one that worked on it before.
    agent_id: UUID | None = None


class TaskChangeOut(ApiModel):
    task: TaskDetail
    # Approval requests that changed with the task: closed when their task is cancelled, or the one decided.
    approvals: list[ApprovalOut]


class RepeatRuleIn(ApiInput):
    every: RepeatEvery
    # 24-hour "HH:MM" in the company's time zone.
    time: ClockTime
    # For "week": 0 = Sunday … 6 = Saturday.
    weekday: int | None = Field(default=None, ge=0, le=6)
    # For "month": 1 to 28, so every month has that day.
    month_day: int | None = Field(default=None, ge=1, le=28)


class ScheduleCreate(ApiInput):
    title: Title
    description: LongText = ""
    agent_id: UUID
    priority: Priority = Priority.MEDIUM
    repeat: RepeatRuleIn
    # Also create the first task right away.
    run_now: bool = False


class ScheduleUpdate(ApiInput):
    paused: bool | None = None
    priority: Priority | None = None
    repeat: RepeatRuleIn | None = None


class ScheduleRunOut(ApiModel):
    # The schedules that changed, and the tasks they created.
    schedules: list[ScheduleOut]
    tasks: list[TaskDetail]
