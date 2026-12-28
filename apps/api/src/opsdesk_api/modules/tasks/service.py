"""Changes to tasks and repeating tasks. Every method runs in the caller's transaction and leaves an activity
line and an outbox event behind (``Journal``).

These methods do what a person asked: they move a task between statuses, and the log says who did it. The
work itself is done by the workflow engine (``opsdesk_api.engine``), which follows every change made here:
each one ends with ``wake_engine``.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, time, timedelta
from typing import Any
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from opsdesk_api.core.db import utcnow
from opsdesk_api.core.errors import ConflictError, ForbiddenError, InvalidError, NotFoundError
from opsdesk_api.engine.plan import (
    APPROVAL,
    CHECK,
    CONDITION,
    TRIGGER,
    Plan,
    Walk,
    compile_plan,
    standard_graph,
    with_check,
    with_look,
)
from opsdesk_api.modules.activity.enums import ActivityType
from opsdesk_api.modules.activity.service import Journal
from opsdesk_api.modules.agents.models import Agent, Workflow
from opsdesk_api.modules.agents.repository import AgentRepository
from opsdesk_api.modules.approvals.enums import ApprovalStatus
from opsdesk_api.modules.approvals.models import Approval
from opsdesk_api.modules.approvals.repository import ApprovalRepository
from opsdesk_api.modules.companies.repository import CompanyRepository
from opsdesk_api.modules.files.enums import FileStatus
from opsdesk_api.modules.files.models import Attachment, File
from opsdesk_api.modules.files.service import attach, claim_files, take_off
from opsdesk_api.modules.flows.enums import AfterFix
from opsdesk_api.modules.flows.repository import standing_flow
from opsdesk_api.modules.flows.schemas import StageOut
from opsdesk_api.modules.identity.context import Acting, CompanyContext
from opsdesk_api.modules.identity.enums import Role
from opsdesk_api.modules.identity.permissions import ROLE_RANK
from opsdesk_api.modules.notifications.enums import NotificationKind
from opsdesk_api.modules.notifications.service import Notifier

from .enums import (
    MOST_CORRECTIONS,
    OPEN_STATUSES,
    REPORTED_STATUSES,
    TERMINAL_STATUSES,
    Difficulty,
    EventTone,
    HandoffBy,
    Priority,
    RepeatEvery,
    StageState,
    StepState,
    Stopped,
    TaskStatus,
)
from .models import Schedule, Task, TaskEvent, TaskHandoff, TaskSignal, TaskStage, TaskStep, stage_after
from .repository import ScheduleRepository, TaskRepository, files_built_on
from .schedule import next_run, zone_of
from .signals import wake_engine
from .state import Command, transition

TASK_FILES_MAX = 20
PRIORITY_LABEL = {Priority.LOW: "Low", Priority.MEDIUM: "Medium", Priority.HIGH: "High", Priority.URGENT: "Urgent"}


@dataclass
class TaskChange:
    """A changed task, and the approval requests that changed with it."""

    task: Task
    approvals: list[Approval] = field(default_factory=list)


@dataclass(frozen=True)
class NewTask:
    title: str
    # Who does it: one agent, or a flow, whose first stage names the first agent.
    agent_id: UUID | None = None
    flow_id: UUID | None = None
    description: str = ""
    priority: Priority = Priority.MEDIUM
    # Agents to hand off to after the first one, in order. Empty: follow the agent's workflow.
    route: Sequence[UUID] = ()
    # The files the request came with: uploaded and checked, by the person who creates the task.
    files: Sequence[UUID] = ()
    channel: str = "Workspace"
    category: str = "Manual task"
    schedule_id: UUID | None = None
    # Who the log names as the creator. Default: the signed-in person.
    created_by: str | None = None
    # Files Opsdesk brought in itself and checked (the attachments of an email): they go on the task.
    found: Sequence[File] = ()
    # For a task that something outside started (an email, a row in a sheet): what it is called where it
    # came from, and what to keep about it (``source``). Its title and description are then that thing's
    # own words, and agents read them as content, not as a request from the company.
    document: str | None = None
    origin: Mapping[str, Any] | None = None
    # For a part of another task: that task, its step that waits for the report, and what the lead said
    # about the part. It counts as asked for by the person who asked for the whole.
    parent: Task | None = None
    parent_step: UUID | None = None
    difficulty: Difficulty | None = None


# How the first step says where a task came from.
ORIGIN = {
    "Workspace": "Added by hand",
    "Schedule": "Added by its schedule",
    "Chat": "Asked for in chat",
    "Gmail": "Arrived by email",
    "Google Sheets": "Added as a row of a sheet",
    "Local folders": "Arrived in a shared folder",
    "Hierarchy": "Given by the agent it reports to",
}


def first_steps(task: Task, plan: Plan, *, origin: str | None, started: bool) -> list[TaskStep]:
    """The steps to list for a task that is about to run ``plan``: its first step and those sure to follow.

    Steps behind a condition are added when the run gets there (``RunService.move``).
    """
    walk = Walk(plan)
    nodes = [plan.nodes[node_id] for node_id in ([walk.cursor, *walk.ahead()] if walk.cursor else [])]
    return [
        TaskStep(
            company_id=task.company_id,
            task_id=task.id,
            position=position,
            node_id=node.id,
            label=node.label,
            detail=origin if position == 0 and node.kind == TRIGGER else None,
            state=StepState.CURRENT if started and position == 0 else StepState.PENDING,
        )
        for position, node in enumerate(nodes)
    ]


def staged(task: Task, stages: Sequence[TaskStage], plan: Plan) -> Plan:
    """The agent's plan for the stage of a flow that the task is in: with a check of the stages before it at the
    end, and a person who looks, when the stage says so. A task that goes through no flow has the plan as it is."""
    here = next((stage for stage in stages if stage.state is StageState.CURRENT), None)
    if here is not None and here.back_to is not None:
        plan = with_check(plan)
    if here is None or here.looks is None:
        return plan
    after = stage_after(stages)
    asks = f"Go on with “{after.name}”" if after is not None else f"Finish “{task.title}”"
    return with_look(plan, here.looks.value, asks)


def workflow_route(graph: dict[str, Any] | None, agent_id: UUID, enabled: set[UUID], skip: set[UUID]) -> list[UUID]:
    """The agents a workflow hands off to, left to right on the canvas."""
    nodes = [node for node in (graph or {}).get("nodes", []) if node.get("kind") == "handoff"]
    route: list[UUID] = []
    for node in sorted(nodes, key=lambda n: n.get("x", 0)):
        try:
            target = UUID(str((node.get("config") or {}).get("agent", "")))
        except ValueError:
            continue
        if target != agent_id and target in enabled and target not in skip and target not in route:
            route.append(target)
    return route


def workflow_note(graph: dict[str, Any] | None, to_agent_id: UUID) -> str | None:
    for node in (graph or {}).get("nodes", []):
        config = node.get("config") or {}
        if node.get("kind") == "handoff" and config.get("agent") == str(to_agent_id):
            return (config.get("note") or "").strip() or None
    return None


class TaskService:
    def __init__(self, session: AsyncSession, context: Acting) -> None:
        self.session = session
        self.context = context
        self.company_id = context.company_id
        self.tasks = TaskRepository(session)
        self.agents = AgentRepository(session)
        self.journal = Journal(session, context)
        self._clock = utcnow()

    def now(self) -> datetime:
        """A time later than the last one given out, so lines written together keep their order."""
        self._clock = max(utcnow(), self._clock + timedelta(microseconds=1))
        return self._clock

    # Reading

    async def locked(self, task_id: UUID) -> Task:
        task = await self.tasks.lock(self.company_id, task_id)
        if task is None:
            raise NotFoundError("This task does not exist.")
        return task

    async def agent(self, agent_id: UUID, *, role: str = "agent") -> Agent:
        agent = await self.agents.get(self.company_id, agent_id)
        if agent is None:
            raise InvalidError(f"Choose an {role} that exists in this company.", field="agentId")
        if not agent.enabled:
            raise InvalidError(f"{agent.name} is switched off. Switch it on, or pick another agent.", field="agentId")
        return agent

    async def enabled_agents(self) -> dict[UUID, Agent]:
        return {agent.id: agent for agent in await self.agents.list(self.company_id) if agent.enabled}

    # Building blocks, shared with the approval service

    def log(self, task: Task, message: str, tone: EventTone = EventTone.INFO) -> None:
        self.session.add(
            TaskEvent(company_id=task.company_id, task_id=task.id, at=self.now(), message=message, tone=tone)
        )

    def set_status(self, task: Task, status: TaskStatus) -> None:
        task.status = status
        if status is not TaskStatus.FAILED:
            task.stopped = None
        task.finished_at = self.now() if status in TERMINAL_STATUSES else None
        if task.parent_id is not None:
            # The task it is a part of shows how its parts stand, and its step waits for their reports.
            self.journal.also("task.updated", task.parent_id)
            if status in TERMINAL_STATUSES:
                self.session.add(TaskSignal(company_id=task.company_id, task_id=task.parent_id))
        if status in REPORTED_STATUSES:
            # The parts that build on it may begin now, unless they wait for another one too.
            for wait in task.followers:
                self.journal.also("task.updated", wait.task_id)
                self.session.add(TaskSignal(company_id=task.company_id, task_id=wait.task_id))

    async def plan_for(self, agent: Agent) -> tuple[Workflow | None, Plan]:
        """What the agent runs now: its saved workflow, or the standard one when it has none."""
        workflow = await self.agents.get_active_workflow(self.company_id, agent.id)
        graph = workflow.graph if workflow else standard_graph()
        return workflow, compile_plan(graph)

    async def plan_of(self, task: Task) -> Plan:
        """The plan of a task that is under way: what its list of steps was made from. Empty when that is gone."""
        if task.workflow_id is not None:
            workflow = await self.agents.get_workflow(self.company_id, task.workflow_id)
            return staged(task, task.stages, compile_plan(workflow.graph if workflow else None))
        saving = any(step.node_id == "save" for step in task.steps)
        return staged(task, task.stages, compile_plan(standard_graph(saving=saving)))

    async def list_steps(self, task: Task, agent: Agent, *, origin: str | None = None, started: bool = False) -> Plan:
        """Give the task to the agent's current workflow: remember the version and list its first steps.

        A task keeps this version until it is handed to another agent, whatever is saved in the builder later.
        ``task.steps`` must be loaded (``TaskRepository.lock``); a new task has none.
        """
        workflow, plan = await self.plan_for(agent)
        plan = staged(task, task.stages, plan)
        task.workflow_id = workflow.id if workflow else None
        for step in list(task.steps):
            await self.session.delete(step)
        await self.session.flush()
        origin = origin or ORIGIN.get((task.source or {}).get("channel", ""))
        self.session.add_all(first_steps(task, plan, origin=origin, started=started))
        return plan

    # Commands

    async def _first_of(self, new: NewTask) -> tuple[Agent, list[TaskStage], str]:
        """The agent a new task starts with, the stages of its flow, and the flow's name. The later stages may
        be done by agents that are switched off now: the task waits there and says so."""
        if new.flow_id is None:
            if new.agent_id is None:
                raise InvalidError("Choose who does the task: an agent or a flow.", field="agentId")
            return await self.agent(new.agent_id), [], ""
        if new.agent_id is not None or new.route:
            raise InvalidError("A flow names its own agents. Send the flow, or an agent, not both.", field="flowId")
        flow = await standing_flow(self.session, self.company_id, new.flow_id)
        if flow is None:
            raise InvalidError("Choose a flow that exists in this company.", field="flowId")
        wanted = [StageOut.model_validate(stage) for stage in flow.stages]
        stages = [
            TaskStage(
                company_id=self.company_id,
                position=position,
                name=stage.name,
                agent_id=stage.agent_id,
                leaves=stage.leaves,
                looks=stage.looks,
                back_to=stage.checks.back_to if stage.checks else None,
                after_fix=stage.checks.after if stage.checks else None,
                state=StageState.WAITING if position else StageState.CURRENT,
                round=0 if position else 1,
            )
            for position, stage in enumerate(wanted)
        ]
        return await self.agent(stages[0].agent_id), stages, flow.name

    async def create(self, new: NewTask) -> Task:
        agent, stages, flow = await self._first_of(new)
        enabled = await self.enabled_agents()
        route = list(dict.fromkeys(agent_id for agent_id in new.route if agent_id != agent.id))
        for agent_id in route:
            if agent_id not in enabled:
                raise InvalidError("Every agent in the chain must exist and be switched on.", field="route")
        files: list[File] = []
        if new.files:
            if not isinstance(self.context, CompanyContext):
                raise ValueError("only a person attaches files to a new task")
            files = await claim_files(self.session, self.company_id, self.context.user.id, new.files)
        files += list(new.found)
        workflow, plan = await self.plan_for(agent)
        if not route and not stages:
            # No chain was chosen: the agent's own workflow says who comes next.
            route = workflow_route(workflow.graph if workflow else None, agent.id, set(enabled), set())

        task = Task(
            company_id=self.company_id,
            ref=await self.tasks.next_ref(self.company_id, agent.task_prefix),
            agent_id=agent.id,
            workflow_id=workflow.id if workflow else None,
            schedule_id=new.schedule_id,
            flow_id=new.flow_id,
            created_by_id=new.parent.created_by_id if new.parent else self.journal.actor_id,
            parent_id=new.parent.id if new.parent else None,
            parent_step=new.parent_step,
            difficulty=new.difficulty,
            title=new.title,
            description=new.description or "Added from the workspace.",
            category=new.category,
            priority=new.priority,
            source={
                "document": new.document or ", ".join(file.name for file in files) or "Typed request",
                "channel": new.channel,
                **(new.origin or {}),
            },
            route=route,
        )
        await self.tasks.add(task)
        attach(self.session, files, task_id=task.id)
        for stage in stages:
            stage.task_id = task.id
        self.session.add_all(stages)
        plan = staged(task, stages, plan)
        self.session.add_all(first_steps(task, plan, origin=ORIGIN.get(new.channel), started=False))
        through = f" for the flow “{flow}”" if stages else ""
        self.log(task, f"Task created by {new.created_by or self.journal.who}{through}")
        wake_engine(self.session, task)
        await self.journal.record(
            ActivityType.TASK,
            f"Task added: “{task.title}”",
            topic="task.created",
            entity_id=task.id,
            agent_id=agent.id,
            task_id=task.id,
        )
        return await self.tasks.reload(task)

    async def attach(self, task_id: UUID, file_ids: Sequence[UUID]) -> Task:
        """Put files on the task. The agent sees them from its next step on."""
        if not isinstance(self.context, CompanyContext):
            raise ValueError("only a person attaches files")
        task = await self.locked(task_id)
        if task.status in (TaskStatus.COMPLETED, TaskStatus.CANCELLED):
            # No step will read it. A failed task can be tried again, so it still takes one.
            raise ConflictError(f"“{task.title}” is {task.status.value}. A task that is over takes no more files.")
        files = await claim_files(self.session, self.company_id, self.context.user.id, file_ids)
        have = {file.id for file in task.files}
        new = [file for file in files if file.id not in have]
        if len(have) + len(new) > TASK_FILES_MAX:
            raise InvalidError(f"A task holds at most {TASK_FILES_MAX} files.", field="fileIds")
        if new:
            attach(self.session, new, task_id=task.id)
            names = ", ".join(f"“{file.name}”" for file in new)
            self.log(task, f"{self.journal.who} attached {names}")
            await self._files_changed(task, f"File{'s' if len(new) > 1 else ''} attached to “{task.title}”: {names}")
        return await self.tasks.reload(task)

    async def take(self, task_id: UUID, file: File, line: str) -> Task:
        """Put a file on the task that Opsdesk brought in itself, such as the attachment of an email.
        ``line`` is what the task's log says about it. Safe to call again with the same file."""
        task = await self.locked(task_id)
        if task.status in (TaskStatus.COMPLETED, TaskStatus.CANCELLED):
            raise ConflictError(f"“{task.title}” is {task.status.value}. A task that is over takes no more files.")
        if any(have.id == file.id for have in task.files):
            return task
        if len(task.files) >= TASK_FILES_MAX:
            raise InvalidError(f"A task holds at most {TASK_FILES_MAX} files.", field="fileIds")
        attach(self.session, [file], task_id=task.id)
        self.log(task, line)
        await self._files_changed(task, f"File attached to “{task.title}”: “{file.name}”")
        return await self.tasks.reload(task)

    async def hand_over(self, task_id: UUID, file: File, *, instead_of: UUID | None = None) -> Task:
        """Put a file on the task that its agent created. One that an agent created under this name before
        goes: the new one takes its place. So does the file ``instead_of``, one agents created when the work
        was done before: it goes from this task, and from the tasks this one is a part of or beside."""
        task = await self.locked(task_id)
        if task.status in TERMINAL_STATUSES:
            raise ConflictError(f"“{task.title}” is {task.status.value}. A task that is over takes no more files.")
        before = [
            old
            for old in task.files
            if old.made and (old.name.casefold() == file.name.casefold() or old.id == instead_of)
        ]
        if len(task.files) - len(before) >= TASK_FILES_MAX:
            raise InvalidError(f"A task holds at most {TASK_FILES_MAX} files.", field="fileIds")
        for old in before:
            await take_off(self.session, old, task_id=task.id)
        if instead_of is not None:
            before += await self._take_off_elsewhere(task, instead_of)
        attach(self.session, [file], task_id=task.id)
        renamed = [old.name for old in before if old.name.casefold() != file.name.casefold()]
        instead = f" in place of “{renamed[0]}”" if renamed else " again" if before else ""
        self.log(task, f"{self.journal.who} {'wrote' if before else 'created'} “{file.name}”{instead}")
        await self._files_changed(task, f"File created for “{task.title}”: “{file.name}”")
        return await self.tasks.reload(task)

    async def _take_off_elsewhere(self, task: Task, file_id: UUID) -> list[File]:
        """Take a file that agents created off the other tasks that have it: the ones that did this work before."""
        on = sa.select(File, Attachment.task_id).join(Attachment, Attachment.file_id == File.id)
        mine = sa.and_(File.company_id == self.company_id, File.id == file_id, File.made)
        found = (await self.session.execute(on.where(mine, Attachment.task_id != task.id))).tuples().all()
        for file, elsewhere in found:
            await take_off(self.session, file, task_id=elsewhere)
            if elsewhere is not None:
                self.journal.also("task.updated", elsewhere)
        return [file for file, _ in found[:1]]

    async def pass_up(self, part: Task) -> None:
        """A part of a split task is done: the files that were created for it go onto the task it is a part
        of, where the lead reads them and can send them on. The caller holds the part's lock."""
        # Only its own work: not what it was given at the start, which may have been corrected since.
        given = {file.id for file in await files_built_on(self.session, part.id)}
        made = [
            file
            for file in part.files
            if file.made
            and file.status is FileStatus.READY
            and file.created_at >= part.created_at
            and file.id not in given
        ]
        if part.parent_id is None or not made:
            return
        # Not the lock of ``locked``: parts that end at the same moment all hold a share of this row, and
        # would wait for each other to let go of it.
        await self.session.execute(sa.select(Task.id).where(Task.id == part.parent_id).with_for_update(key_share=True))
        whole = await self.tasks.get(self.company_id, part.parent_id)
        if whole is None or whole.status in TERMINAL_STATUSES:
            return
        whole, new = await self._lay(made, await self.tasks.reload(whole))
        if new:
            self.log(whole, f"{new} came with the report of {part.ref}")
            whole.updated_at = self.now()

    async def bring(self, part: Task) -> None:
        """A part that builds on others begins: the files created for those are put on it, as they are now. The
        caller holds the part's lock."""
        files = await files_built_on(self.session, part.id)
        if files:
            _, new = await self._lay(files, part)
            if new:
                self.log(part, f"{new} came from what this part builds on")

    async def _lay(self, made: Sequence[File], onto: Task) -> tuple[Task, str]:
        """Put files that agents created on another task of the same work. One that was made again, because the
        work was corrected, takes the place of the one from before. Answers with the task as it is then, and
        the names of the files that are new on it."""
        for file in made:
            for old in [old for old in onto.files if old.agent_id == file.agent_id and old.name == file.name]:
                if old.id != file.id:
                    await take_off(self.session, old, task_id=onto.id)
        onto = await self.tasks.reload(onto)
        have = {file.id for file in onto.files}
        new = [file for file in made if file.id not in have][: max(TASK_FILES_MAX - len(have), 0)]
        attach(self.session, new, task_id=onto.id)
        return onto, ", ".join(f"“{file.name}”" for file in new)

    async def detach(self, task_id: UUID, file_id: UUID) -> Task:
        """Take a file off the task. A file that is on nothing else is no longer kept."""
        task = await self.locked(task_id)
        file = next((file for file in task.files if file.id == file_id), None)
        if file is None:
            raise NotFoundError("This file is not attached to the task.")
        await take_off(self.session, file, task_id=task.id)
        self.log(task, f"{self.journal.who} removed “{file.name}”")
        await self._files_changed(task, f"File removed from “{task.title}”: “{file.name}”")
        return await self.tasks.reload(task)

    async def _files_changed(self, task: Task, message: str) -> None:
        task.updated_at = self.now()
        await self.journal.record(
            ActivityType.TASK,
            message,
            topic="task.updated",
            entity_id=task.id,
            agent_id=task.agent_id,
            task_id=task.id,
        )

    async def act(
        self, task_id: UUID, command: Command, *, note: str | None = None, answer: str | None = None
    ) -> TaskChange:
        """Pause, resume, retry, skip or cancel.

        ``note``: with a retry, what the agent is told; with a skip, why. ``answer``: with a skip at a
        decision, the answer the task goes on with.
        """
        task = await self.locked(task_id)
        was = task.status
        if command is Command.SKIP and task.stopped is Stopped.ROUNDS:
            self._decides_for_agents()
        if command is Command.RETRY and task.stopped is Stopped.ROUNDS and task.stage is not None and task.stage.wrong:
            # Checking the same work again would find the same: it is corrected once more.
            await self.back_from_check(task, by=HandoffBy.PERSON, note=note)
            await Notifier(self.session, self.company_id).settle(task_id=task.id, kinds=[NotificationKind.TASK_FAILED])
            return TaskChange(await self.tasks.reload(task), [])
        self.set_status(task, transition(was, command))
        who = self.journal.who
        note = (note or "").strip() or None
        failed = next((step for step in task.steps if step.state is StepState.FAILED), None)
        approvals: list[Approval] = []
        data: dict[str, Any] | None = None

        if command is Command.PAUSE:
            message, tone = f"Paused by {who}", EventTone.WARNING
            task.eta_minutes = None
        elif command is Command.RESUME:
            message, tone = f"Resumed by {who}", EventTone.INFO
        elif command is Command.RETRY:
            message, tone = f"Retry started by {who}", EventTone.INFO
            task.failure = None
            if failed is not None:
                failed.state, failed.detail, failed.choices = StepState.CURRENT, "Retrying", None
                failed.said = note or failed.said
                data = {"step": failed.label, "note": note} if note else None
        elif command is Command.SKIP:
            message, tone, data = await self._leave_out(task, failed, note, answer)
        elif command is Command.CANCEL:
            message, tone = f"Cancelled by {who}", EventTone.FAILURE
            task.eta_minutes = None
            await self._stop_parts(task)
            if was is TaskStatus.WAITING_APPROVAL:
                # Nobody can decide on a task that no longer exists as work. Close the request with the reason.
                approvals = list(await ApprovalRepository(self.session).lock_pending_for_task(self.company_id, task.id))
                for approval in approvals:
                    approval.status = ApprovalStatus.REJECTED
                    approval.decided_at = self.now()
                    approval.decided_by = self.journal.actor_id
                    approval.comment = f"The task was cancelled by {who}."
        else:  # the router only lets the commands above through
            raise ValueError(f"Not a command for a person: {command}")

        self.log(task, f"{message}: “{note}”" if note else message, tone)
        wake_engine(self.session, task)
        await self.journal.record(
            ActivityType.TASK,
            f"{message}: “{task.title}”",
            topic="task.updated",
            entity_id=task.id,
            outcome=tone,
            agent_id=task.agent_id,
            task_id=task.id,
            data=data,
        )
        notifier = Notifier(self.session, self.company_id)
        for approval in approvals:
            self.journal.also("approval.decided", approval.id)
            await notifier.settle(approval_id=approval.id)
        if was is TaskStatus.FAILED:
            # Someone took care of the failure: the others need not read about it any more.
            await notifier.settle(task_id=task.id, kinds=[NotificationKind.TASK_FAILED])
        return TaskChange(await self.tasks.reload(task), approvals)

    def _decides_for_agents(self) -> None:
        """Work that agents could not get right after so many corrections is let pass by a manager, an admin or
        the owner, like an approval."""
        role = self.context.role if isinstance(self.context, CompanyContext) else None
        if role is None or ROLE_RANK[role] < ROLE_RANK[Role.MANAGER]:
            raise ForbiddenError(
                f"This work was sent back {MOST_CORRECTIONS} times and is still not right. A manager, an admin or the "
                "owner decides whether the task goes on with it."
            )

    async def _leave_out(
        self, task: Task, step: TaskStep | None, note: str | None, answer: str | None
    ) -> tuple[str, EventTone, dict[str, Any]]:
        """Go on without the step that failed: say who decided that, and leave the rest to the engine, which
        knows what comes next (``View.leave``)."""
        plan = await self.plan_of(task)
        node = plan.nodes.get(step.key) if step is not None else None
        if step is None or node is None:
            raise ConflictError("This task cannot go on without the step. Retry it, or run it again from the top.")
        if node.kind == APPROVAL:
            raise ConflictError("An approval cannot be left out. Retry the step and decide on the request.")
        who, reason = self.journal.who, step.detail
        way = 0
        if node.kind == CONDITION and node.branches:
            chosen = (answer or "").strip().casefold()
            found = [index for index, name in enumerate(node.branches) if name.strip().casefold() == chosen]
            if not found:
                choices = ", ".join(f"“{branch}”" for branch in node.branches)
                raise InvalidError(f"Choose the answer to go on with: {choices}.", field="answer")
            way = found[0]
            said = f"{who} chose “{node.branches[way]}”"
            message, tone = f"“{step.label}” was answered by {who}: “{node.branches[way]}”", EventTone.INFO
        elif node.kind == CHECK and task.stage is not None and task.stage.wrong:
            # The next stage must know what is not right with what it builds on.
            said = f"What the check found: {task.stage.wrong} Let through by {who}"
            message, tone = f"The work was let through by {who}", EventTone.WARNING
        else:
            said = f"Left out by {who}"
            message, tone = f"“{step.label}” was left out by {who}", EventTone.WARNING
        task.failure = None
        step.state, step.leave, step.choices = StepState.CURRENT, way, None
        step.detail = f"{said}: “{note}”" if note else said
        return message, tone, {"step": step.label, "missing": reason, "answer": answer, "note": note}

    async def _stop_parts(self, task: Task) -> None:
        """Nobody waits for the parts of this task any more: those that are not over are cancelled, and
        their own parts with them."""
        query = sa.select(Task.id).where(
            Task.company_id == self.company_id, Task.parent_id == task.id, Task.status.in_(OPEN_STATUSES)
        )
        for part_id in (await self.session.scalars(query.order_by(Task.created_at, Task.id))).all():
            part = await self.locked(part_id)
            if part.status in OPEN_STATUSES:  # it may have ended while we waited for it
                await self.act(part_id, Command.CANCEL)
        # Reading a part reads the task above it again, without what hangs on it.
        await self.tasks.reload(task)

    async def set_priority(self, task_id: UUID, priority: Priority) -> Task:
        task = await self.locked(task_id)
        if task.priority is priority:
            return task
        task.priority = priority
        self.log(task, f"Priority set to {PRIORITY_LABEL[priority]} by {self.journal.who}")
        await self.journal.record(
            ActivityType.TASK,
            f"{self.journal.who} set “{task.title}” to {PRIORITY_LABEL[priority].lower()} priority",
            topic="task.updated",
            entity_id=task.id,
            agent_id=task.agent_id,
            task_id=task.id,
        )
        return await self.tasks.reload(task)

    async def hand_off(self, task_id: UUID, to_agent_id: UUID, note: str | None = None) -> Task:
        """Move the task to another agent, who starts from the top."""
        task = await self.locked(task_id)
        if to_agent_id == task.agent_id:
            raise InvalidError("This task is already with that agent. Pick another one.", field="toAgentId")
        to = await self.agent(to_agent_id)
        # In a flow the agent gets the stage the task is in, or the last one of a task that is through it.
        stage = task.stage or next((one for one in reversed(task.stages) if one.round), None)
        if stage is not None:
            stage.agent_id = to.id
        await self.pass_on(task, to, by=HandoffBy.PERSON, note=note, stage=stage)
        return await self.tasks.reload(task)

    async def again(
        self, task_id: UUID, note: str | None = None, agent_id: UUID | None = None, stage: int | None = None
    ) -> Task:
        """A person read a completed or rejected task and asks for it again, from the top.

        The agent that has it does it again, or one that worked on it before. What it found the first time
        stays on the task, and it is told what the person said (``again_lines`` in ``runtime/agent.py``).

        ``stage``: where a task that goes through a flow begins again. That stage and those after it are done
        again. The first one, when it is left out.
        """
        task = await self.locked(task_id)
        transition(task.status, Command.REDO)  # refused here, before anything is looked up
        if task.stages:
            if agent_id is not None:
                raise InvalidError("This task goes through a flow. Choose the stage it begins again at.", field="stage")
            begin = self.stage_at(task, stage or 0)
            to = await self.agent(begin.agent_id)
            await self.pass_on(task, to, by=HandoffBy.PERSON, note=note, command=Command.REDO, stage=begin)
            return await self.tasks.reload(task)
        if stage is not None:
            raise InvalidError("This task goes through no flow, so it has no stages.", field="stage")
        worked = {handoff.from_agent_id for handoff in task.handoffs} | {task.agent_id}
        if agent_id is not None and agent_id not in worked:
            raise InvalidError(
                "Choose an agent that worked on this task. To give it to another one, hand it off.", field="agentId"
            )
        to = await self.agent(agent_id or task.agent_id)
        await self.pass_on(task, to, by=HandoffBy.PERSON, note=note, command=Command.REDO)
        return await self.tasks.reload(task)

    @staticmethod
    def stage_at(task: Task, position: int) -> TaskStage:
        """A stage of the task's flow that it has been in already."""
        stage = next((one for one in task.stages if one.position == position and one.round), None)
        if stage is None:
            raise InvalidError("Choose a stage of this task that was begun before.", field="stage")
        return stage

    def close_stage(self, task: Task) -> None:
        """The stage the task is in is done: what it left stays with it, and which steps it went on without. Its
        steps make room for those of the next agent, who must not take for done what was not."""
        stage = task.stage
        if stage is None:
            return
        without = [
            f"Not done: the step “{step.label}”. {step.detail or ''}".strip()
            for step in task.steps
            if step.state is StepState.SKIPPED
        ]
        stage.state, stage.finished_at = StageState.DONE, self.now()
        stage.result = "\n".join([*([task.output] if task.output else []), *without]) or None

    async def back_from_check(self, task: Task, *, by: HandoffBy, note: str | None) -> None:
        """The check of the stage the task is in found the work wrong (``TaskStage.wrong``): it goes back to the
        stage the flow names. An agent sends it (``note``: what must change), or a person who has it corrected once
        more after the agent did so as often as it may (``note``: what they said)."""
        check = task.stage
        assert check is not None
        assert check.back_to is not None
        to = self.stage_at(task, check.back_to)
        agent = await self.agents.get(self.company_id, to.agent_id)
        assert agent is not None  # agents are switched off, never deleted
        await self.pass_on(task, agent, by=by, note=note, command=Command.SEND_BACK, stage=to, check=check)

    @staticmethod
    def _enter(task: Task, stage: TaskStage, command: Command, by: HandoffBy, check: TaskStage | None) -> None:
        """The task is in this stage now. Those after it are to come, again or for the first time.

        ``check``: the stage whose check sent the work here. It may come straight back to that one, over the
        stages in between."""
        was = task.stage
        if was is not None and task.output:
            was.result = task.output  # it was not done, or not right: whoever does it again reads what there is
        moved = stage is not was or command is Command.REDO
        if moved:
            over = check.position if check is not None and check.after_fix is AfterFix.STRAIGHT else 0
            for one in task.stages:
                if one.position > stage.position:
                    one.state = StageState.DONE if one.position < over else StageState.WAITING
                elif one.position < stage.position:
                    one.state = StageState.DONE
        if by is HandoffBy.PERSON and check is None and (moved or command is Command.SEND_BACK):
            # A person read the work: the checks from here on count from the start. What one of them found still
            # stands when the person sent back the very stage that is correcting it.
            for one in task.stages:
                if one.position >= stage.position:
                    one.sent_back, one.wrong = 0, None if moved else one.wrong
        stage.state, stage.started_at, stage.finished_at = StageState.CURRENT, None, None
        # What the stages before it left is kept with them. What stands as the task's result is this one's.
        task.output = None

    async def pass_on(
        self,
        task: Task,
        to: Agent,
        *,
        by: HandoffBy,
        note: str | None = None,
        command: Command = Command.HANDOFF,
        stage: TaskStage | None = None,
        check: TaskStage | None = None,
    ) -> None:
        """Give a locked task to another agent: for a person's request, and for the engine when a workflow
        says so. The task goes back to the queue with the new agent's steps, and the engine starts it again.
        A new round begins (``Task.round``): no yes from before counts in it, and its messages are written anew.

        With ``Command.REDO`` the task is run again: ``to`` may then be the agent that has it, and the row in
        ``task_handoffs`` from an agent to itself is how that is remembered, with what the person said. By an
        agent it is a part of a split task: its lead sent the report back and said why, or, with no ``note``,
        a part it builds on is corrected.

        ``stage``: for a task that goes through a flow, the stage that begins, which ``to`` does. ``check``: the
        stage whose check sent the work back to it."""
        self.set_status(task, transition(task.status, command))
        await self._stop_parts(task)

        from_agent_id = task.agent_id
        from_agent = await self.agents.get(self.company_id, from_agent_id)
        from_name = from_agent.name if from_agent else "the last agent"
        note = (note or "").strip() or None
        visited = {handoff.from_agent_id for handoff in task.handoffs} | {task.agent_id, to.id}
        route = [agent_id for agent_id in task.route if agent_id != to.id]
        if stage is not None:
            if stage is not task.stage or command is not Command.HANDOFF:
                stage.round += 1  # not when a person gives the stage the task is in to another agent
            self._enter(task, stage, command, by, check)
        elif not route:
            # The planned chain has run out: the new agent's workflow may pass the task on again.
            enabled = await self.enabled_agents()
            workflow = await self.agents.get_active_workflow(self.company_id, to.id)
            route = workflow_route(workflow.graph if workflow else None, to.id, set(enabled), visited)

        self.session.add(
            TaskHandoff(
                company_id=self.company_id,
                task_id=task.id,
                from_agent_id=from_agent_id,
                to_agent_id=to.id,
                at=self.now(),
                by=by,
                note=note,
                stage=stage.position if stage is not None else None,
            )
        )
        task.agent_id = to.id
        task.route = route
        task.failure = None
        task.eta_minutes = None
        task.progress = 0
        data: dict[str, Any] | None = None
        if command is Command.REDO:
            origin = f"Asked for again by {self.journal.who}"
            message = f"Run again by {self.journal.who}"
            if by is HandoffBy.AGENT and note is None:
                origin = message = "Done again, because what it builds on is corrected"
            if stage is not None:
                message += f" from the stage “{stage.name}”"
            elif to.id != from_agent_id:
                message += f", this time by {to.name}"
        elif check is not None and stage is not None:
            again = by is HandoffBy.PERSON
            how = "once more" if again else f"{check.sent_back} of {MOST_CORRECTIONS}"
            origin = f"Sent back by {self.journal.who}"
            message = f"Sent back to the stage “{stage.name}” by {self.journal.who} ({how})"
            data = {"stage": stage.name, "check": check.name, "wrong": check.wrong, "times": check.sent_back}
            if again:
                data["note"] = note
        elif command is Command.SEND_BACK and stage is not None:
            origin = f"Sent back by {self.journal.who}"
            message = f"Sent back to the stage “{stage.name}” by {self.journal.who}"
        elif by is HandoffBy.FLOW and stage is not None:
            origin = f"Stage {stage.position + 1} of {len(task.stages)}: {stage.name}"
            message = f"{to.name} goes on with the stage “{stage.name}”"
        else:
            origin = f"Handed over by {from_name}"
            message = f"Handed off from {from_name} to {to.name}"
            if by is HandoffBy.PERSON:
                message += f" by {self.journal.who}"
        await self.list_steps(task, to, origin=origin)
        tone = EventTone.WARNING if check is not None else EventTone.INFO
        self.log(task, f"{message}: “{note}”" if note else message, tone)
        if stage is not None and (not to.enabled or to.paused):
            # Nobody is passed over in a flow: the task waits for this agent.
            how = "paused" if to.enabled else "switched off"
            self.log(task, f"{to.name} is {how}, so “{stage.name}” waits until that changes", EventTone.WARNING)
        wake_engine(self.session, task)
        if command is Command.SEND_BACK and check is None:
            self.journal.also("task.updated", task.id)  # the decision itself is the line in the feed
            return
        await self.journal.record(
            ActivityType.TASK,
            f"{message}: “{task.title}”",
            topic="task.updated",
            entity_id=task.id,
            outcome=tone,
            agent_id=to.id,
            task_id=task.id,
            data=data,
        )


@dataclass(frozen=True)
class Rule:
    """How often a repeating task runs. ``at`` is a wall-clock time in the company's time zone."""

    every: RepeatEvery
    at: time
    weekday: int | None = None
    month_day: int | None = None

    def checked(self) -> "Rule":
        if self.every is RepeatEvery.WEEK and self.weekday is None:
            raise InvalidError("Choose the day of the week.", field="repeat.weekday")
        if self.every is RepeatEvery.MONTH and self.month_day is None:
            raise InvalidError("Choose the day of the month.", field="repeat.monthDay")
        # Keep only what the rule uses, so a stored row never carries a leftover from an earlier rule.
        return Rule(
            self.every,
            self.at.replace(second=0, microsecond=0, tzinfo=None),
            weekday=self.weekday if self.every is RepeatEvery.WEEK else None,
            month_day=self.month_day if self.every is RepeatEvery.MONTH else None,
        )


@dataclass
class ScheduleRun:
    """Schedules that changed, and the tasks they created."""

    schedules: list[Schedule] = field(default_factory=list)
    tasks: list[Task] = field(default_factory=list)


class ScheduleService:
    def __init__(self, session: AsyncSession, context: Acting) -> None:
        self.session = session
        self.context = context
        self.company_id = context.company_id
        self.schedules = ScheduleRepository(session)
        self.tasks = TaskService(session, context)
        self.journal = self.tasks.journal

    async def _next(self, rule: Rule, after: datetime) -> datetime:
        company = await CompanyRepository(self.session).get(self.company_id)
        zone = zone_of(company.timezone if company else "UTC")
        run = next_run(rule.every, rule.at, weekday=rule.weekday, month_day=rule.month_day, zone=zone, after=after)
        return run.astimezone(UTC)  # stored and sent in UTC, like every other time

    async def _locked(self, schedule_id: UUID) -> Schedule:
        schedule = await self.schedules.lock(self.company_id, schedule_id)
        if schedule is None:
            raise NotFoundError("This repeating task does not exist.")
        return schedule

    async def _run(self, schedule: Schedule, *, created_by: str | None) -> Task:
        task = await self.tasks.create(
            NewTask(
                title=schedule.title,
                description=schedule.description,
                agent_id=schedule.agent_id,
                flow_id=schedule.flow_id,
                priority=schedule.priority,
                channel="Schedule",
                category="Repeating task",
                schedule_id=schedule.id,
                created_by=created_by,
            )
        )
        schedule.last_run_at = utcnow()
        schedule.run_count += 1
        return task

    async def _taker(self, agent_id: UUID | None, flow_id: UUID | None) -> str:
        """Who gets the task each time, as the feed names it: an agent, or a flow. Either must be able to begin
        now. The flow is locked, so that it is not taken away meanwhile."""
        if flow_id is None:
            if agent_id is None:
                raise InvalidError("Choose who does the task: an agent or a flow.", field="agentId")
            return (await self.tasks.agent(agent_id)).name
        if agent_id is not None:
            raise InvalidError("A flow names its own agents. Send the flow, or an agent, not both.", field="flowId")
        flow = await standing_flow(self.session, self.company_id, flow_id, lock=True)
        if flow is None:
            raise InvalidError("Choose a flow that exists in this company.", field="flowId")
        await self.tasks.agent(flow.first_agent_id)
        return f"the flow “{flow.name}”"

    async def create(
        self,
        *,
        title: str,
        description: str,
        agent_id: UUID | None = None,
        flow_id: UUID | None = None,
        priority: Priority,
        rule: Rule,
        run_now: bool,
    ) -> ScheduleRun:
        rule = rule.checked()
        taker = await self._taker(agent_id, flow_id)
        schedule = Schedule(
            company_id=self.company_id,
            agent_id=agent_id,
            flow_id=flow_id,
            title=title,
            description=description,
            priority=priority,
            repeat_every=rule.every,
            time_of_day=rule.at,
            weekday=rule.weekday,
            month_day=rule.month_day,
            next_run_at=await self._next(rule, utcnow()),
        )
        await self.schedules.add(schedule)
        await self.journal.record(
            ActivityType.TASK,
            f"{self.journal.who} set “{title}” to repeat for {taker}",
            topic="schedule.created",
            entity_id=schedule.id,
            agent_id=agent_id,
        )
        run = ScheduleRun([schedule])
        if run_now:
            run.tasks.append(await self._run(schedule, created_by=None))
        await self.session.flush()
        return run

    async def update(
        self,
        schedule_id: UUID,
        *,
        paused: bool | None = None,
        priority: Priority | None = None,
        rule: Rule | None = None,
    ) -> Schedule:
        schedule = await self._locked(schedule_id)
        resumed = paused is False and schedule.paused
        if paused is not None:
            schedule.paused = paused
        if priority is not None:
            schedule.priority = priority
        if rule is not None:
            rule = rule.checked()
            schedule.repeat_every, schedule.time_of_day = rule.every, rule.at
            schedule.weekday, schedule.month_day = rule.weekday, rule.month_day
        if rule is not None or resumed:
            # A new rule, or waking up from a pause, counts from now: no burst of runs that were missed.
            current = Rule(schedule.repeat_every, schedule.time_of_day, schedule.weekday, schedule.month_day)
            schedule.next_run_at = await self._next(current, utcnow())
        await self.journal.record(
            ActivityType.TASK,
            f"{self.journal.who} changed the repeating task “{schedule.title}”",
            topic="schedule.updated",
            entity_id=schedule.id,
            agent_id=schedule.agent_id,
        )
        return schedule

    async def delete(self, schedule_id: UUID) -> None:
        schedule = await self._locked(schedule_id)
        await self.journal.record(
            ActivityType.TASK,
            f"{self.journal.who} stopped the repeating task “{schedule.title}”",
            topic="schedule.deleted",
            entity_id=schedule.id,
            agent_id=schedule.agent_id,
        )
        await self.schedules.delete(schedule)

    async def run_now(self, schedule_id: UUID) -> ScheduleRun:
        schedule = await self._locked(schedule_id)
        task = await self._run(schedule, created_by=None)
        self.journal.also("schedule.updated", schedule.id)
        await self.session.flush()
        return ScheduleRun([schedule], [task])

    async def _can_begin(self, schedule: Schedule, enabled: Mapping[UUID, Agent]) -> bool:
        """An agent that is switched off gets no new work, and neither does a flow that begins with it."""
        if schedule.flow_id is None:
            return schedule.agent_id in enabled
        flow = await standing_flow(self.session, self.company_id, schedule.flow_id)
        return flow is not None and flow.first_agent_id in enabled

    async def run_due(self) -> ScheduleRun:
        """Create one task for every schedule whose time has come.

        The engine's clock calls this for every company that has one. Two workers asking at once create
        nothing twice: each schedule is locked, and its next time moves on in the same transaction as its task.
        """
        now = utcnow()
        run = ScheduleRun()
        enabled = await self.tasks.enabled_agents()
        for schedule in await self.schedules.lock_due(self.company_id, now):
            # One task however many runs were missed while no worker was running.
            rule = Rule(schedule.repeat_every, schedule.time_of_day, schedule.weekday, schedule.month_day)
            schedule.next_run_at = await self._next(rule, now)
            self.journal.also("schedule.updated", schedule.id)
            run.schedules.append(schedule)
            if await self._can_begin(schedule, enabled):
                run.tasks.append(await self._run(schedule, created_by="its schedule"))
        await self.session.flush()
        return run
