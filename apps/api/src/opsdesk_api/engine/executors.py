"""What doing a step means, by kind of step.

An action, a message, a condition and a check are done by the agent's AI model (``runtime.agent``). A notification step
tells the people it names, in Opsdesk and by email (``tell_people``).

A step is done, or it says what is missing (``Outcome.missing``): no provider is set up, a file is not there, a
handoff names nobody. The task then stops at it and waits for a person. Loops need lists that only tools give, so
they always say so.

Delays, approvals and the trigger are not here: the workflow handles them itself.
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Protocol
from uuid import UUID

import sqlalchemy as sa

from opsdesk_api.core.db import Database
from opsdesk_api.core.ids import uuid7
from opsdesk_api.modules.agents.models import Agent
from opsdesk_api.modules.agents.repository import AgentRepository
from opsdesk_api.modules.approvals.rules import Covered
from opsdesk_api.modules.notifications.enums import NotificationKind
from opsdesk_api.modules.notifications.routing import Person, for_starter, named
from opsdesk_api.modules.notifications.service import Note, Notifier, sentence
from opsdesk_api.modules.tasks.enums import StepState
from opsdesk_api.modules.tasks.models import Task

from .messages import Outcome
from .plan import ACTION, CHECK, CONDITION, HANDOFF, LOOP, MESSAGE, NOTIFICATION, STEP, Node


class StepFailedError(Exception):
    """An error stopped the step, and trying again by itself will not help. The message is shown to people:
    say what happened and what they can do. For something that is not there, answer with ``Outcome.missing``:
    the task then waits for a person as work to do, not as an error."""


@dataclass(frozen=True)
class Job:
    """A step to do. The task and its agent are as they were read when the step began, and belong to no
    open transaction: a step may take minutes, and must not hold a database connection while it thinks.
    An executor that needs the database opens a short transaction of its own (``db.acting_for``)."""

    db: Database
    task: Task
    agent: Agent
    node: Node
    # A person said yes to what this step does: an approval request at this step, or at the approval step
    # right before it, was approved.
    approved: bool = False
    # What exactly people said yes to at this step, one entry per approved request. A yes at the approval
    # step right before covers everything the step does (``Covered.kind`` is None).
    covered: tuple[Covered, ...] = ()
    # What names this doing of the step. The engine gives the same name when it does the step again after
    # a crash, so the step is metered as one action.
    run: str | None = None
    # Which attempt at this doing it is: more than 1 after a crash.
    attempt: int = 1

    @property
    def doing(self) -> str | None:
        """What tells this doing of the step from every other, a second attempt too (``outside_writes``)."""
        return f"{self.run}:{self.attempt}" if self.run else None


Executor = Callable[[Job], Awaitable[Outcome]]


class Doer(Protocol):
    """Who does the steps that need thought: the agent runtime."""

    async def act(self, job: Job) -> Outcome: ...

    async def write(self, job: Job) -> Outcome: ...

    async def judge(self, job: Job) -> Outcome: ...

    async def check(self, job: Job) -> Outcome: ...


def not_yet(reason: str) -> Executor:
    async def run(job: Job) -> Outcome:
        return Outcome(missing=reason)

    return run


async def hand_over(job: Job) -> Outcome:
    """A handoff step: the task goes to the chosen agent, unless that agent cannot take it."""
    if job.task.stages:
        name = f"“{job.task.flow.name}” " if job.task.flow is not None else ""
        return Outcome(detail=f"Not handed on here: the flow {name}decides who is next", branch=0)
    try:
        target = UUID(job.node.config.get("agent", ""))
    except ValueError:
        return Outcome(missing="No agent is chosen for this handoff. Choose one in the agent's workflow.")
    async with job.db.acting_for(job.task.company_id) as session:
        to = await AgentRepository(session).get(job.task.company_id, target)
    if to is None:
        return Outcome(
            missing="The agent this handoff names is not in the company any more. Choose another one in the workflow."
        )
    if to.id == job.task.agent_id or to.id in {handoff.from_agent_id for handoff in job.task.handoffs}:
        # A task that came back to an agent it already visited would go round for ever.
        return Outcome(detail=f"Not handed on: {to.name} already worked on this task", branch=0)
    if not to.enabled:
        return Outcome(missing=f"{to.name} is switched off, so the task cannot go there. Switch it on, then retry.")
    return Outcome(hand_to=str(to.id), hand_note=job.node.config.get("note") or None)


def called(people: list[Person]) -> str:
    """The people by name, as a step's line says them: the first three, and how many more."""
    names = [person.name for person in people[:3]]
    if len(people) > 3:
        names.append(f"{len(people) - 3} more")
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"


def tell_people(*, mail_ready: bool) -> Executor:
    """A notification step: the people the step names are told where the task stands, in Opsdesk, and by
    email when the step says so. ``mail_ready``: whether this server can send email at all.

    Whom the step's "Who to tell" means is ``notifications.routing.named``. Done again after a crash, the step
    tells nobody twice: the doing's name is the notification's key.
    """

    async def run(job: Job) -> Outcome:
        via = job.node.config.get("via", "").strip().casefold()
        if via == "whatsapp":
            return Outcome(
                missing="Opsdesk cannot send WhatsApp messages yet. Choose Opsdesk or email in the agent's workflow."
            )
        by_email = via == "email" and mail_ready
        task = job.task
        said = (
            job.node.description.strip()
            or task.output
            or next((step.detail for step in reversed(task.steps) if step.state is StepState.DONE and step.detail), "")
        )
        note = Note(
            NotificationKind.STEP,
            f"{job.node.label}: “{task.title}”",
            f"{job.agent.name}, {task.ref}. {sentence(said)}".strip(),
            task_id=task.id,
            key=f"step:{job.run or uuid7()}",
        )
        async with job.db.acting_for(task.company_id) as session:
            notifier = Notifier(session, task.company_id)
            to = job.node.config.get("to", "")
            if task.parent_id is not None and for_starter(to):
                # A part of another task: it was the agent above that asked, and it reads the report.
                above = await session.scalar(
                    sa.select(Agent.name).join(Task, Task.agent_id == Agent.id).where(Task.id == task.parent_id)
                )
                return Outcome(detail=f"Reported to {above}")
            if task.next_stage is not None and for_starter(to):
                # The person who gave the task to the flow hears when it is through, not after every stage.
                return Outcome(detail=f"Goes on with “{task.next_stage.name}”")
            people = named(to, await notifier.people(), task.created_by_id)
            if not people:
                return Outcome(detail="Nobody was told: no person started this task")
            await notifier.tell(note, people, email=by_email)
        if via == "email" and not mail_ready:
            return Outcome(
                detail=f"Told {called(people)} in Opsdesk. No email was sent: email is not set up on this server"
            )
        return Outcome(detail=f"Told {called(people)} in Opsdesk{' and by email' if by_email else ''}")

    return run


def executors_with(doer: Doer, *, mail_ready: bool = False) -> dict[str, Executor]:
    return {
        ACTION: doer.act,
        STEP: doer.act,
        MESSAGE: doer.write,
        CONDITION: doer.judge,
        CHECK: doer.check,
        NOTIFICATION: tell_people(mail_ready=mail_ready),
        LOOP: not_yet("Opsdesk cannot repeat a step for every line of a list yet. Take the loop out of the workflow."),
        HANDOFF: hand_over,
    }
