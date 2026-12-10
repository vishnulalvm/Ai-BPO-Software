"""What doing a step means, by kind of step.

An action, a message and a condition are done by the agent's AI model (``runtime.agent``). Where no provider
is set up for the company, each says under its name that it was not run, and why. Notifications need
delivery (Phase 16) and loops need lists that only tools give (Phases 12 and 13): they say "Not run" too,
and the run goes on.

Delays, approvals and the trigger are not here: the workflow handles them itself.
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Protocol
from uuid import UUID

from opsdesk_api.core.db import Database
from opsdesk_api.modules.agents.models import Agent
from opsdesk_api.modules.agents.repository import AgentRepository
from opsdesk_api.modules.approvals.rules import Covered
from opsdesk_api.modules.tasks.models import Task

from .messages import Outcome
from .plan import ACTION, CONDITION, HANDOFF, LOOP, MESSAGE, NOTIFICATION, STEP, Node

# How a step that was not done begins its line. A finished task says so when it has such steps.
NOT_RUN = "Not run"


class StepFailedError(Exception):
    """A step could not be done, and trying again by itself will not help. The message is shown to people:
    say what happened and what they can do."""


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


Executor = Callable[[Job], Awaitable[Outcome]]


class Doer(Protocol):
    """Who does the steps that need thought: the agent runtime."""

    async def act(self, job: Job) -> Outcome: ...

    async def write(self, job: Job) -> Outcome: ...

    async def judge(self, job: Job) -> Outcome: ...


def not_yet(detail: str) -> Executor:
    async def run(job: Job) -> Outcome:
        return Outcome(detail=detail)

    return run


async def hand_over(job: Job) -> Outcome:
    """A handoff step: the task goes to the chosen agent, unless that agent cannot take it."""
    try:
        target = UUID(job.node.config.get("agent", ""))
    except ValueError:
        return Outcome(detail="Skipped: no agent is chosen for this handoff", branch=0)
    async with job.db.acting_for(job.task.company_id) as session:
        to = await AgentRepository(session).get(job.task.company_id, target)
    if to is None:
        return Outcome(detail="Skipped: the agent of this handoff is not in this company", branch=0)
    if to.id == job.task.agent_id or to.id in {handoff.from_agent_id for handoff in job.task.handoffs}:
        # A task that came back to an agent it already visited would go round for ever.
        return Outcome(detail=f"Skipped: {to.name} already worked on this task", branch=0)
    if not to.enabled:
        return Outcome(detail=f"Skipped: {to.name} is switched off", branch=0)
    return Outcome(hand_to=str(to.id), hand_note=job.node.config.get("note") or None)


def executors_with(doer: Doer) -> dict[str, Executor]:
    return {
        ACTION: doer.act,
        STEP: doer.act,
        MESSAGE: doer.write,
        CONDITION: doer.judge,
        NOTIFICATION: not_yet(f"{NOT_RUN}: notifications cannot be sent yet"),
        LOOP: not_yet(f"{NOT_RUN}: lists cannot be read yet, so nothing was repeated"),
        HANDOFF: hand_over,
    }
