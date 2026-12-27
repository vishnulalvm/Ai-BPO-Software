"""What an agent can do in a chat besides talking: take on work, and look at the company's tasks and the
approval requests that wait.

The tools are made for one answer (``conversation_tools``): they know who is asking and which agent
answers. A task is created as the person who asked, the same way the "New task" dialog creates one, so the
board, the activity feed and the engine see nothing new.
"""

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Literal
from uuid import UUID

import sqlalchemy as sa
from pydantic import Field

from opsdesk_api.core.errors import AppError
from opsdesk_api.core.money import rupees
from opsdesk_api.modules.agents.models import Agent
from opsdesk_api.modules.approvals.enums import ApprovalStatus
from opsdesk_api.modules.approvals.models import Approval
from opsdesk_api.modules.files.enums import FileStatus
from opsdesk_api.modules.identity.context import CompanyContext
from opsdesk_api.modules.identity.permissions import Permission
from opsdesk_api.modules.tasks.enums import TERMINAL_STATUSES, Priority, TaskStatus
from opsdesk_api.modules.tasks.models import Task
from opsdesk_api.modules.tasks.service import NewTask, TaskService
from opsdesk_api.modules.teams.models import TeamPlan

from .files import files_in_reach, files_of, listed, named
from .tools import Args, Reach, Tool

TITLE_MAX = 80
LISTED_AT_MOST = 15


@dataclass
class Made:
    """What an answer has done so far."""

    task: Task | None = None
    # The team designer's answers: the team it proposed.
    plan: TeamPlan | None = None
    # The Opsdesk assistant's answers: the changes it proposed, by their titles.
    changes: list[str] = field(default_factory=list)
    # The model that read the message first gave it to the larger one (``runtime/economy.py``).
    handed: bool = False


def _short(text: str | None, limit: int) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= limit else f"{text[: limit - 1]}…"


def _then(names: Sequence[str]) -> str:
    return f"{', '.join(names[:-1])} and then {names[-1]}" if len(names) > 1 else names[0]


class CreateTask(Args):
    title: str = Field(
        description="What is to be done, in a few words, as it should stand on the board. At most 80 characters."
    )
    description: str = Field(
        description="Everything the task needs so it can be done without this chat: what the person asked for, "
        "with the names, numbers and dates they gave. Add no facts they did not give."
    )
    priority: Priority = Field(description="medium, unless the person said how urgent it is.")
    files: list[str] = Field(
        description="The names of the files from this chat that the task needs, exactly as they are listed. "
        "Empty when the work needs no file."
    )


class ListTasks(Args):
    which: Literal["open", "waiting_approval", "failed", "finished"] = Field(
        description="open: queued, running, paused or waiting for approval. finished: completed, rejected or cancelled."
    )
    mine: bool = Field(description="true: only your own tasks. false: every agent's tasks.")


class WaitingApprovals(Args):
    pass


WHICH: dict[str, Sequence[TaskStatus]] = {
    "open": [TaskStatus.QUEUED, TaskStatus.RUNNING, TaskStatus.PAUSED, TaskStatus.WAITING_APPROVAL],
    "waiting_approval": [TaskStatus.WAITING_APPROVAL],
    "failed": [TaskStatus.FAILED],
    "finished": sorted(TERMINAL_STATUSES - {TaskStatus.FAILED}),
}


def waiting_tool(context: CompanyContext, currency: str = "INR") -> Tool:
    """The tool that lists the approval requests that wait, for one answer to ``context.user``."""

    async def waiting_approvals(reach: Reach, args: WaitingApprovals) -> str:
        query = (
            sa.select(Approval, Task.ref, Task.title, Agent.name)
            .join(Task, Task.id == Approval.task_id)
            .join(Agent, Agent.id == Approval.agent_id)
            .where(Approval.company_id == reach.company_id, Approval.status == ApprovalStatus.PENDING)
        )
        async with reach.db.acting_for(reach.company_id) as session:
            rows = (await session.execute(query.order_by(Approval.requested_at).limit(LISTED_AT_MOST + 1))).all()
        if not rows:
            return "No approval request is waiting for a decision."
        lines = [
            f"{approval.ref} | task {ref} “{_short(title, 80)}” | {_short(approval.action, 120)}"
            + (f" | {rupees(approval.amount_minor, currency)}" if approval.amount_minor is not None else "")
            + f" | asked by {name} | waiting since {approval.requested_at:%Y-%m-%d}"
            for approval, ref, title, name in rows[:LISTED_AT_MOST]
        ]
        if len(rows) > LISTED_AT_MOST:
            lines.append(f"There are more. These are the {LISTED_AT_MOST} that have waited longest.")
        if context.can(Permission.APPROVALS_DECIDE):
            lines.append("The person you are talking to may decide these, on the Approvals page.")
        else:
            lines.append("The person you are talking to may not decide these: their role does not allow it.")
        return "\n".join(lines)

    return Tool(
        "waiting_approvals",
        "List the approval requests that wait for a person's decision, the longest wait first: reference, "
        "task, what is to be approved, amount, agent, date. Use it for questions such as what is waiting.",
        WaitingApprovals,
        waiting_approvals,
    )


def conversation_tools(
    context: CompanyContext,
    agent: Agent,
    made: Made,
    *,
    then: Sequence[Agent] = (),
    currency: str = "INR",
) -> list[Tool]:
    """The tools for one answer of ``agent`` to ``context.user``. ``then``: the agents a created task goes
    to afterwards."""

    async def create_task(reach: Reach, args: CreateTask) -> str:
        if made.task is not None:
            return (
                f"You already created task {made.task.ref} for this message. One message gets one task: put "
                "everything the person asked for into it, or ask them to send the rest as a message of its own."
            )
        title = _short(args.title, TITLE_MAX)
        if not title:
            return "Give the task a title."
        # The chat's files are the person's own uploads, so the task can take them as it takes any of theirs.
        in_chat = await files_in_reach(reach)
        wanted: list[UUID] = []
        for name in dict.fromkeys(args.files):
            file = named(in_chat, name)
            if file is None and named(await files_of(reach.db, reach.company_id, agent.id), name) is not None:
                return (
                    f"“{name}” is one of your own files: you can open it in the task without naming it here. Create "
                    "the task again without it."
                )
            if file is None:
                have = "; ".join(listed(in_chat)) or "none"
                return f"There is no file called “{name}” in this chat. The files are: {have}. Create the task again."
            if file.status is not FileStatus.READY:
                return f"“{file.name}” is no longer kept. Ask the person to attach it again, or leave it out."
            if file.id not in wanted:
                wanted.append(file.id)
        new = NewTask(
            title=title,
            description=args.description.strip(),
            agent_id=agent.id,
            priority=args.priority,
            route=[other.id for other in then],
            files=wanted,
            channel="Chat",
        )
        try:
            async with reach.db.acting_for(reach.company_id) as session:
                task = await TaskService(session, context).create(new)
        except AppError as error:
            return f"The task was not created. {error.detail or 'Opsdesk refused it.'} Tell the person."
        made.task = task
        told = [f"Created task {task.ref} “{task.title}”. It is in your queue and starts by itself."]
        if agent.paused:
            told = [f"Created task {task.ref} “{task.title}”. You are paused, so it waits until someone resumes you."]
        if then:
            told.append(f"When your part is done it goes to {_then([other.name for other in then])}.")
        if wanted:
            told.append(f"It carries {len(wanted)} file{'' if len(wanted) == 1 else 's'} from this chat.")
        told.append("The person sees the task under your answer and follows it on the board.")
        return " ".join(told)

    async def list_tasks(reach: Reach, args: ListTasks) -> str:
        query = (
            sa.select(Task, Agent.name)
            .join(Agent, Agent.id == Task.agent_id)
            .where(Task.company_id == reach.company_id, Task.status.in_(WHICH[args.which]))
        )
        if args.mine:
            query = query.where(Task.agent_id == agent.id)
        async with reach.db.acting_for(reach.company_id) as session:
            rows = (await session.execute(query.order_by(Task.created_at.desc()).limit(LISTED_AT_MOST + 1))).all()
        what = args.which.replace("_", " ")
        if not rows:
            return f"{'You have' if args.mine else 'The company has'} no tasks that are {what}."
        lines = [
            f"{task.ref} | {_short(task.title, 100)} | {task.status.value} | {name} | "
            f"created {task.created_at:%Y-%m-%d}"
            for task, name in rows[:LISTED_AT_MOST]
        ]
        if len(rows) > LISTED_AT_MOST:
            lines.append(f"There are more. These are the newest {LISTED_AT_MOST}.")
        return "\n".join(lines)

    return [
        Tool(
            "create_task",
            "Take on work the person asked you to do: creates a task for you in Opsdesk, which then runs "
            "through your workflow. Use it once you know what is wanted. Do not use it to answer a question.",
            CreateTask,
            create_task,
        ),
        Tool(
            "list_tasks",
            "List this company's tasks in Opsdesk by where they stand, newest first, one per line: reference, "
            "title, status, agent, date. Use it for questions such as what is open or what failed.",
            ListTasks,
            list_tasks,
        ),
        waiting_tool(context, currency),
    ]
