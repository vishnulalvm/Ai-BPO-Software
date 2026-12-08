"""What doing a step means, by kind of step.

Nothing here does real work yet. An action needs the agent runtime (Phase 09), tools need integrations
(Phases 12 and 13), notifications need delivery (Phase 16). Until then each of those steps says, under its
name in the task, that it was not run, and the run goes on: that is what lets the rest of the engine
(order, branches, approvals, waiting, handoffs, pause and cancel) work and be tested today.

Delays, approvals and the trigger are not here: the workflow handles them itself.
"""

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from opsdesk_api.modules.agents.models import Agent
from opsdesk_api.modules.agents.repository import AgentRepository
from opsdesk_api.modules.tasks.models import Task

from .messages import Outcome
from .plan import ACTION, CONDITION, HANDOFF, LOOP, MESSAGE, NOTIFICATION, STEP, Node

# How a step that stood in for real work begins its line. A finished task says so when it has such steps.
NOT_RUN = "Not run"


class StepFailedError(Exception):
    """A step could not be done, and trying again by itself will not help. The message is shown to people:
    say what happened and what they can do."""


@dataclass(frozen=True)
class Job:
    session: AsyncSession
    task: Task
    agent: Agent
    node: Node


Executor = Callable[[Job], Awaitable[Outcome]]


def not_yet(detail: str) -> Executor:
    async def run(job: Job) -> Outcome:
        return Outcome(detail=detail)

    return run


async def judge(job: Job) -> Outcome:
    """A condition. Its rule is a sentence for the agent to judge, which it cannot do yet: take the first branch."""
    branches = job.node.branches
    if not branches:
        return Outcome()
    return Outcome(detail=f"Took “{branches[0]}”: checks cannot be judged yet", branch=0)


async def hand_over(job: Job) -> Outcome:
    """A handoff step: the task goes to the chosen agent, unless that agent cannot take it."""
    try:
        target = UUID(job.node.config.get("agent", ""))
    except ValueError:
        return Outcome(detail="Skipped: no agent is chosen for this handoff", branch=0)
    to = await AgentRepository(job.session).get(job.task.company_id, target)
    if to is None:
        return Outcome(detail="Skipped: the agent of this handoff is not in this company", branch=0)
    if to.id == job.task.agent_id or to.id in {handoff.from_agent_id for handoff in job.task.handoffs}:
        # A task that came back to an agent it already visited would go round for ever.
        return Outcome(detail=f"Skipped: {to.name} already worked on this task", branch=0)
    if not to.enabled:
        return Outcome(detail=f"Skipped: {to.name} is switched off", branch=0)
    return Outcome(hand_to=str(to.id), hand_note=job.node.config.get("note") or None)


EXECUTORS: Mapping[str, Executor] = {
    ACTION: not_yet(f"{NOT_RUN}: agents cannot use tools yet"),
    STEP: not_yet(f"{NOT_RUN}: agents cannot use tools yet"),
    MESSAGE: not_yet(f"{NOT_RUN}: agents cannot write messages yet"),
    NOTIFICATION: not_yet(f"{NOT_RUN}: notifications cannot be sent yet"),
    LOOP: not_yet(f"{NOT_RUN}: lists cannot be read yet, so nothing was repeated"),
    CONDITION: judge,
    HANDOFF: hand_over,
}
