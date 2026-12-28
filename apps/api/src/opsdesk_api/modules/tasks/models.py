from collections.abc import Sequence
from datetime import datetime, time
from typing import Any
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from opsdesk_api.core.db import Base, IdMixin, TenantMixin, TimestampMixin, enum_column, utcnow
from opsdesk_api.modules.approvals.enums import Approver
from opsdesk_api.modules.files.models import Attachment, File
from opsdesk_api.modules.flows.enums import AfterFix
from opsdesk_api.modules.flows.models import Flow
from opsdesk_api.modules.flows.schemas import CheckOut

from .enums import (
    Difficulty,
    DraftStatus,
    EventTone,
    HandoffBy,
    Priority,
    RepeatEvery,
    StageState,
    StepState,
    Stopped,
    TaskStatus,
)


class Schedule(IdMixin, TenantMixin, TimestampMixin, Base):
    """A task template that an agent, or a flow, receives again and again."""

    __tablename__ = "schedules"
    __table_args__ = (
        sa.Index("ix_schedules_company_id_next_run_at", "company_id", "next_run_at"),
        sa.CheckConstraint("weekday BETWEEN 0 AND 6", name="weekday_range"),
        sa.CheckConstraint("month_day BETWEEN 1 AND 28", name="month_day_range"),
        sa.CheckConstraint("repeat_every <> 'week' OR weekday IS NOT NULL", name="week_needs_weekday"),
        sa.CheckConstraint("repeat_every <> 'month' OR month_day IS NOT NULL", name="month_needs_month_day"),
        sa.CheckConstraint("run_count >= 0", name="run_count_not_negative"),
        sa.CheckConstraint("(agent_id IS NULL) <> (flow_id IS NULL)", name="agent_or_flow"),
    )

    # Who gets the task each time: one of the two.
    agent_id: Mapped[UUID | None] = mapped_column(sa.ForeignKey("agents.id", ondelete="CASCADE"), index=True)
    flow_id: Mapped[UUID | None] = mapped_column(sa.ForeignKey("flows.id", ondelete="CASCADE"), index=True)
    title: Mapped[str]
    description: Mapped[str] = mapped_column(default="")
    priority: Mapped[Priority] = mapped_column(enum_column(Priority, "priority"), default=Priority.MEDIUM)
    repeat_every: Mapped[RepeatEvery] = mapped_column(enum_column(RepeatEvery, "repeat_every"))
    time_of_day: Mapped[time] = mapped_column(sa.Time(timezone=False))  # in the company's time zone
    weekday: Mapped[int | None] = mapped_column(sa.SmallInteger)  # 0 = Sunday … 6 = Saturday
    month_day: Mapped[int | None] = mapped_column(sa.SmallInteger)  # 1 to 28, so every month has that day
    paused: Mapped[bool] = mapped_column(default=False)
    next_run_at: Mapped[datetime]
    last_run_at: Mapped[datetime | None]
    run_count: Mapped[int] = mapped_column(default=0)


class Task(IdMixin, TenantMixin, TimestampMixin, Base):
    __tablename__ = "tasks"
    __table_args__ = (
        sa.UniqueConstraint("company_id", "ref"),
        sa.Index("ix_tasks_company_id_status", "company_id", "status"),
        sa.Index("ix_tasks_company_id_agent_id", "company_id", "agent_id"),
        # The task list pages through a company's tasks newest first, by either timestamp.
        sa.Index("ix_tasks_company_id_updated_at", "company_id", "updated_at"),
        sa.Index("ix_tasks_company_id_created_at", "company_id", "created_at"),
        sa.CheckConstraint("progress BETWEEN 0 AND 100", name="progress_range"),
        sa.CheckConstraint("eta_minutes >= 0", name="eta_not_negative"),
        sa.CheckConstraint(
            "(status IN ('completed', 'failed', 'rejected', 'cancelled')) = (finished_at IS NOT NULL)",
            name="finished_at_matches_status",
        ),
        sa.CheckConstraint("stopped IS NULL OR status = 'failed'", name="stopped_only_when_failed"),
    )

    # Human-readable reference shown in the UI and in messages, e.g. "ACC-7842". Unique in the company.
    ref: Mapped[str] = mapped_column(sa.String(32))
    # No ON DELETE action: an agent with tasks cannot be deleted, so history is never lost by accident.
    agent_id: Mapped[UUID] = mapped_column(sa.ForeignKey("agents.id"))
    # The workflow version this task started with.
    workflow_id: Mapped[UUID | None] = mapped_column(sa.ForeignKey("workflows.id"), index=True)
    schedule_id: Mapped[UUID | None] = mapped_column(sa.ForeignKey("schedules.id", ondelete="SET NULL"), index=True)
    # The flow it goes through, stage by stage (``stages``). None: one agent has it, and hands it on or not.
    flow_id: Mapped[UUID | None] = mapped_column(sa.ForeignKey("flows.id", ondelete="SET NULL"), index=True)
    # The person who added the task. None: no person did (a repeating task, an email, a row, a file), or
    # the task is from before this was kept. They hear when the task fails.
    created_by_id: Mapped[UUID | None] = mapped_column(sa.ForeignKey("users.id", ondelete="SET NULL"))
    # A part of another task, given out by the agent that leads this one's agent. ``parent_step`` is the
    # step of that task (``task_steps.id``) that waits for the report. No foreign key: a task that starts
    # over gets new steps, and its old parts then belong to none of them.
    parent_id: Mapped[UUID | None] = mapped_column(sa.ForeignKey("tasks.id", ondelete="SET NULL"), index=True)
    parent_step: Mapped[UUID | None] = mapped_column(index=True)
    difficulty: Mapped[Difficulty | None] = mapped_column(enum_column(Difficulty, "difficulty"))
    # How often the lead sent its report back (``MOST_CORRECTIONS`` at most).
    sent_back: Mapped[int] = mapped_column(sa.SmallInteger, default=0, server_default="0")
    title: Mapped[str]
    description: Mapped[str] = mapped_column(default="")
    category: Mapped[str] = mapped_column(default="")
    status: Mapped[TaskStatus] = mapped_column(enum_column(TaskStatus, "status"), default=TaskStatus.QUEUED)
    priority: Mapped[Priority] = mapped_column(enum_column(Priority, "priority"), default=Priority.MEDIUM)
    progress: Mapped[int] = mapped_column(sa.SmallInteger, default=0)
    eta_minutes: Mapped[int | None]
    source: Mapped[dict[str, Any] | None] = mapped_column(JSONB)  # {"document": ..., "channel": ...}
    fields: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)  # label/value rows for the drawer
    validation: Mapped[dict[str, Any] | None] = mapped_column(JSONB)  # {"ok": ..., "text": ...}
    output: Mapped[str | None]
    failure: Mapped[str | None]
    # With ``failure``: the task waits for a person, and nothing broke. None on a failed task: an error.
    stopped: Mapped[Stopped | None] = mapped_column(enum_column(Stopped, "stopped"))
    # Agents still to work on this task, in order. The current agent hands off to the first.
    route: Mapped[list[UUID]] = mapped_column(ARRAY(sa.Uuid), default=list)
    # The workflow engine's execution that works on this task now. Every write the engine makes names its
    # run id and is refused when another execution has taken the task over (see ``engine/runs.py``).
    temporal_workflow_id: Mapped[str | None]
    temporal_run_id: Mapped[str | None]
    finished_at: Mapped[datetime | None]  # when the task reached a terminal status; agent statistics count on it

    # The files attached to it, in the order they were attached.
    files: Mapped[list[File]] = relationship(
        secondary=Attachment.__table__, viewonly=True, lazy="raise", order_by=(Attachment.at, Attachment.id)
    )
    steps: Mapped[list["TaskStep"]] = relationship(lazy="raise", order_by="TaskStep.position")
    events: Mapped[list["TaskEvent"]] = relationship(lazy="raise", order_by="TaskEvent.at")
    handoffs: Mapped[list["TaskHandoff"]] = relationship(lazy="raise", order_by="TaskHandoff.at")
    parent: Mapped["Task | None"] = relationship(viewonly=True, lazy="raise", remote_side="Task.id")
    parts: Mapped[list["Task"]] = relationship(viewonly=True, lazy="raise", order_by="Task.created_at, Task.id")
    # In a team, the parts this one builds on, and the parts that build on it.
    waits: Mapped[list["TaskWait"]] = relationship(
        viewonly=True, lazy="raise", foreign_keys="TaskWait.task_id", order_by="TaskWait.on_id"
    )
    followers: Mapped[list["TaskWait"]] = relationship(
        viewonly=True, lazy="raise", foreign_keys="TaskWait.on_id", order_by="TaskWait.task_id"
    )
    flow: Mapped[Flow | None] = relationship(viewonly=True, lazy="raise")
    stages: Mapped[list["TaskStage"]] = relationship(lazy="raise", order_by="TaskStage.position")

    @property
    def after(self) -> list[UUID]:
        """The parts this one builds on, by their ids, in the order they were given out."""
        return [wait.on_id for wait in self.waits]

    @property
    def builds_on(self) -> list["Task"]:
        """The parts this one builds on. It starts when all of them have reported."""
        return [wait.on for wait in self.waits]

    @property
    def stage(self) -> "TaskStage | None":
        """The stage of the flow that the task is in. None: it goes through no flow, or it is through."""
        return next((stage for stage in self.stages if stage.state is StageState.CURRENT), None)

    @property
    def next_stage(self) -> "TaskStage | None":
        """The stage that follows the one the task is in."""
        return stage_after(self.stages)

    @property
    def round(self) -> int:
        """Which time this task's steps are done from the top: 1, and one more whenever it is handed to an
        agent or run again (``TaskService.pass_on`` writes a handoff each time). A step has the same
        ``node_id`` in every round, so what belongs to one doing of it, such as a person's yes and the message
        that was written, is kept with the round. A retry goes on in the round it is in."""
        return len(self.handoffs) + 1

    def rounds_of(self, agent_id: UUID) -> set[int]:
        """The rounds in which this agent had the task, for the same work as now. Two agents' steps may have the
        same ``node_id``, and so may two stages of a flow that one agent does."""
        first = self.handoffs[0].from_agent_id if self.handoffs else self.agent_id
        had = [(first, 0 if self.flow_id is not None else None)]
        had += [(handoff.to_agent_id, handoff.stage) for handoff in self.handoffs]
        return {number for number, (agent, at) in enumerate(had, start=1) if agent == agent_id and at == had[-1][1]}


class TaskWait(TenantMixin, Base):
    """A part of a split task builds on another part of it: it starts when that one has reported, is given its
    report and its files, and is done again when that one is corrected."""

    __tablename__ = "task_waits"
    __table_args__ = (sa.CheckConstraint("task_id <> on_id", name="not_for_itself"),)

    task_id: Mapped[UUID] = mapped_column(sa.ForeignKey("tasks.id", ondelete="CASCADE"), primary_key=True)
    on_id: Mapped[UUID] = mapped_column(sa.ForeignKey("tasks.id", ondelete="CASCADE"), primary_key=True, index=True)

    on: Mapped[Task] = relationship(viewonly=True, lazy="raise", foreign_keys=[on_id])


class TaskRefCounter(TenantMixin, Base):
    """The last number handed out for a reference prefix: "ACC" at 7842 makes the next task ACC-7843."""

    __tablename__ = "task_ref_counters"

    company_id: Mapped[UUID] = mapped_column(sa.ForeignKey("companies.id", ondelete="CASCADE"), primary_key=True)
    prefix: Mapped[str] = mapped_column(sa.String(8), primary_key=True)
    last_number: Mapped[int]


class TaskStep(IdMixin, TenantMixin, Base):
    __tablename__ = "task_steps"
    __table_args__ = (
        # Deferred to commit, so a task's steps can be replaced or reordered inside one transaction.
        sa.UniqueConstraint("task_id", "position", deferrable=True, initially="DEFERRED"),
    )

    task_id: Mapped[UUID] = mapped_column(sa.ForeignKey("tasks.id", ondelete="CASCADE"))
    position: Mapped[int]
    # The workflow step this row shows. None on rows written before the engine existed: their own id stands in.
    node_id: Mapped[str | None]
    label: Mapped[str]
    detail: Mapped[str | None]
    state: Mapped[StepState] = mapped_column(enum_column(StepState, "state"), default=StepState.PENDING)
    at: Mapped[datetime | None]
    # What the agent does at this step right now, in Opsdesk's words ("Reading invoice.pdf").
    doing: Mapped[str | None]
    # A decision that could not be made: the answers a person can choose from.
    choices: Mapped[list[str] | None] = mapped_column(ARRAY(sa.Text))
    # A person said to go on without this step, which is the current one: the way out to take, 0 where a step
    # has only one. The engine then marks it as skipped and starts the next.
    leave: Mapped[int | None] = mapped_column(sa.SmallInteger)
    # What the person said when they had this step tried again after it stopped. The agent is told it.
    said: Mapped[str | None]

    @property
    def key(self) -> str:
        """What the engine and approval requests call this step."""
        return self.node_id or str(self.id)


class TaskStage(IdMixin, TenantMixin, Base):
    """A stage of the flow a task goes through, as the flow had it when the task started, and what it left."""

    __tablename__ = "task_stages"
    __table_args__ = (
        sa.UniqueConstraint("task_id", "position"),
        sa.CheckConstraint("back_to < position", name="back_to_before"),
        sa.CheckConstraint("(back_to IS NULL) = (after_fix IS NULL)", name="check_is_whole"),
    )

    task_id: Mapped[UUID] = mapped_column(sa.ForeignKey("tasks.id", ondelete="CASCADE"))
    position: Mapped[int] = mapped_column(sa.SmallInteger)  # from 0
    name: Mapped[str]
    # Who does it: the flow's choice, or the agent a person gave this stage of this task to.
    agent_id: Mapped[UUID] = mapped_column(sa.ForeignKey("agents.id"))
    # What must be there when it is done, in a sentence or two. The agent is told it.
    leaves: Mapped[str]
    # A person looks at what it left before the task goes on: the least role that may. None: nobody does.
    looks: Mapped[Approver | None] = mapped_column(enum_column(Approver, "looks"))
    # Before that its agent checks the work of the stages before it. What is not right goes to the stage at this
    # position, and comes back by ``after_fix``. None: it checks nothing.
    back_to: Mapped[int | None] = mapped_column(sa.SmallInteger)
    after_fix: Mapped[AfterFix | None] = mapped_column(enum_column(AfterFix, "after_fix"))
    # How often its check sent the work back since a person last had a hand in it (``MOST_CORRECTIONS`` at most).
    sent_back: Mapped[int] = mapped_column(sa.SmallInteger, default=0, server_default="0")
    # What its check found wrong, until the check passes or a person lets the work through.
    wrong: Mapped[str | None]
    state: Mapped[StageState] = mapped_column(enum_column(StageState, "state"), default=StageState.WAITING)
    # How often it was begun. More than 1: the work came back to it, or it was asked for again.
    round: Mapped[int] = mapped_column(sa.SmallInteger, default=0, server_default="0")
    # What it left the last time it was done. It stays while the stage is done again: the agent corrects it.
    result: Mapped[str | None]
    started_at: Mapped[datetime | None]
    finished_at: Mapped[datetime | None]

    @property
    def checks(self) -> CheckOut | None:
        if self.back_to is None or self.after_fix is None:
            return None
        return CheckOut(back_to=self.back_to, after=self.after_fix)


def stage_after(stages: Sequence[TaskStage]) -> TaskStage | None:
    """The stage that follows the current one: the first after it that is still to be done. After a correction
    that comes straight back to the check, the stages in between are done already and are gone past."""
    here = next((stage for stage in stages if stage.state is StageState.CURRENT), None)
    if here is None:
        return None
    waiting = (stage for stage in stages if stage.position > here.position and stage.state is StageState.WAITING)
    return min(waiting, key=lambda stage: stage.position, default=None)


class MessageDraft(IdMixin, TenantMixin, Base):
    """The message an agent wrote at a message step of a task: its words, where it is kept, and whether it
    went out. One per step and round (``Task.round``): a task that is run again gets a new message. What is
    sent is this row's text as the mailbox holds it, not a second writing: a person who approves a message
    approves these words."""

    __tablename__ = "message_drafts"
    __table_args__ = (sa.UniqueConstraint("task_id", "node_id", "round"),)

    task_id: Mapped[UUID] = mapped_column(sa.ForeignKey("tasks.id", ondelete="CASCADE"))
    node_id: Mapped[str]
    round: Mapped[int] = mapped_column(default=1, server_default="1")
    # "email" or "chat message", as the step says.
    channel: Mapped[str]
    # Who it is for, as the agent wrote it, and the email addresses among that.
    to: Mapped[str | None]
    recipients: Mapped[list[str]] = mapped_column(JSONB, default=list)
    subject: Mapped[str | None]
    body: Mapped[str]
    # The files that go with it: ones that agents created on this task.
    file_ids: Mapped[list[UUID]] = mapped_column(ARRAY(sa.Uuid), default=list, server_default="{}")
    # The agent's line about it, for the task's list of steps.
    note: Mapped[str] = mapped_column(default="")
    # The mailbox its draft is saved in, and the draft's id there.
    integration_id: Mapped[UUID | None] = mapped_column(sa.ForeignKey("integrations.id", ondelete="SET NULL"))
    external_id: Mapped[str | None]
    # Why it is not in the mailbox, when a mailbox was there to save it in.
    problem: Mapped[str | None]
    status: Mapped[DraftStatus] = mapped_column(enum_column(DraftStatus, "status"), default=DraftStatus.WRITTEN)
    created_at: Mapped[datetime] = mapped_column(default=utcnow, server_default=sa.func.now())
    sent_at: Mapped[datetime | None]


class TaskSignal(IdMixin, TenantMixin, Base):
    """A note to the workflow engine: "something about this task changed, look at it".

    Written in the transaction of the change (a new task, a pause, a decision), so the engine hears of every
    committed change and of none that was rolled back. The engine's dispatcher passes it on to Temporal and
    deletes the row. It carries no detail: the engine reads the task itself, so a note delivered twice or
    late does no harm.
    """

    __tablename__ = "task_signals"

    task_id: Mapped[UUID] = mapped_column(sa.ForeignKey("tasks.id", ondelete="CASCADE"), index=True)
    created_at: Mapped[datetime] = mapped_column(default=utcnow, server_default=sa.func.now())


class GoneTask(Base):
    """An unfinished task that was deleted with its company (``companies.closing``). Its workflow may still
    be open, waiting for a person who will never answer: the engine's dispatcher wakes it, it finds the task
    gone and ends, and this row is deleted. Ids only, and no company: the company no longer exists."""

    __tablename__ = "gone_tasks"

    task_id: Mapped[UUID] = mapped_column(primary_key=True)
    created_at: Mapped[datetime] = mapped_column(default=utcnow, server_default=sa.func.now())


class TaskEvent(IdMixin, TenantMixin, Base):
    """A line in the task's log. Append-only: rows are never updated."""

    __tablename__ = "task_events"
    __table_args__ = (sa.Index("ix_task_events_task_id_at", "task_id", "at"),)

    task_id: Mapped[UUID] = mapped_column(sa.ForeignKey("tasks.id", ondelete="CASCADE"))
    at: Mapped[datetime]
    message: Mapped[str]
    tone: Mapped[EventTone] = mapped_column(enum_column(EventTone, "tone"), default=EventTone.INFO)


class TaskHandoff(IdMixin, TenantMixin, Base):
    """A pass of the task from one agent to another."""

    __tablename__ = "task_handoffs"
    __table_args__ = (sa.Index("ix_task_handoffs_task_id_at", "task_id", "at"),)

    task_id: Mapped[UUID] = mapped_column(sa.ForeignKey("tasks.id", ondelete="CASCADE"))
    from_agent_id: Mapped[UUID] = mapped_column(sa.ForeignKey("agents.id"))
    to_agent_id: Mapped[UUID] = mapped_column(sa.ForeignKey("agents.id"))
    at: Mapped[datetime]
    by: Mapped[HandoffBy] = mapped_column(enum_column(HandoffBy, "by"))
    note: Mapped[str | None]
    # The stage of the task's flow that began with it (``TaskStage.position``). None: the task has no flow.
    stage: Mapped[int | None] = mapped_column(sa.SmallInteger)


def pass_start(handoffs: Sequence[TaskHandoff]) -> tuple[int, datetime | None]:
    """The round in which the present pass over a task began, and when (None: with the task itself).

    A pass begins when a person gives the task to an agent, asks for it again or sends it back, and when an agent
    sends work back, a lead a part or a check a stage: the work is then done anew, over what the last pass left. A
    workflow that hands the task on, and a flow that goes on with its next stage, go on with the same pass."""
    start: tuple[int, datetime | None] = (1, None)
    for number, handoff in enumerate(handoffs, start=2):
        if handoff.by is HandoffBy.FLOW:
            continue  # the next stage, which the same agent may do
        # An agent passes a task on by itself outside a flow only. In a flow it is a check that sent it back.
        sent_back = handoff.stage is not None or handoff.from_agent_id == handoff.to_agent_id
        if handoff.by is HandoffBy.PERSON or sent_back:
            start = (number, handoff.at)
    return start
