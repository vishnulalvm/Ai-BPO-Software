"""What the workflow and its activities say to each other. Plain data: Temporal stores every value in the
run's history as JSON, and the workflow must be able to import this module without anything else."""

from dataclasses import dataclass, field
from typing import Any

from .plan import Node, Plan

TASK_QUEUE = "opsdesk"
WORKFLOW = "TaskRun"
WAKE = "wake"  # the signal: "something about the task changed, look at it"


def workflow_id(task_id: str) -> str:
    """One execution per task at a time: Temporal refuses a second one with the same id."""
    return f"task-{task_id}"


@dataclass(frozen=True)
class Ref:
    """The task a run works on. ``run_id`` is the execution's own id: the database refuses a write from an
    execution that no longer owns the task."""

    company_id: str
    task_id: str
    run_id: str = ""


@dataclass(frozen=True)
class View:
    """What the database says about the task. The workflow keeps no position of its own: it reads this
    after everything it does and after every wake, and goes on from what it says."""

    status: str
    # The step that runs now (or the one that failed), and the steps the run is past, oldest first: those that
    # are done, and those that were left out.
    cursor: str | None = None
    done: list[str] = field(default_factory=list)
    # The approval request made at the current step: "pending", "approved", "rejected". None: not asked.
    approval: str | None = None
    # Seconds since that request was made.
    waited: float = 0.0
    # The parts the current step gave out or sent back: "waiting" while one has not reported, "ready" when all
    # have. None: there are none.
    reports: str | None = None
    # Queued, and nothing starts yet: its agent is paused or switched off, or a part it builds on has not reported.
    held: bool = False
    # A person said to go on without the current step: the way out of it to take. None: the step is to be done.
    leave: int | None = None


@dataclass(frozen=True)
class Begun:
    view: View
    plan: Plan
    # Seconds to wait before a step that stands in for real work, so a run can be followed on screen.
    pace: float = 0.0


@dataclass(frozen=True)
class Work:
    ref: Ref
    node: Node


@dataclass(frozen=True)
class Outcome:
    """What doing a step gave."""

    # Shown under the step. None keeps what is there.
    detail: str | None = None
    # A line for the task's log.
    note: str | None = None
    # The branch a condition took. For a handoff step: 0 when it was skipped and the run goes on.
    branch: int | None = None
    # A handoff step: the agent the task goes to, and the note it goes with.
    hand_to: str | None = None
    hand_note: str | None = None
    # What the step found, for the task itself. Rows for its table of fields (``{"label", "value"}``; a row
    # with a label the task has already replaces it), the outcome of a check (``{"ok", "text"}``), and the
    # task's result. None keeps what is there.
    fields: list[dict[str, str]] | None = None
    validation: dict[str, Any] | None = None
    output: str | None = None
    # A message that is sent after approval, written and not yet sent: what the approval request says is
    # waiting. None: there is nothing to approve (no message could be written), and the run goes on.
    # Also what an action step says when the rules stop something it was about to do.
    ask: str | None = None
    # With ``ask``: what the request is about and who decides it (``Hold.as_dict`` in ``runtime/gate.py``).
    gate: dict[str, Any] | None = None
    # An agent that leads others: the parts to give out (``Split.pieces`` in ``runtime/leading.py``) and the
    # reports to send back. The step is not done: it runs again with the reports.
    pieces: list[dict[str, Any]] | None = None
    returns: list[dict[str, str]] | None = None
    # With ``pieces``: how many parts the task had when the agent decided. More now: they were given out already.
    given: int = 0
    # A check of the stages before this one: what is not right with their work and must change. It goes back to
    # the stage the flow names.
    back: str | None = None
    # The step could not be done, and why, as a sentence for people: something it needs is not there. The task
    # stops here and waits for a person, unless the step may be left out. What else the outcome holds (a message
    # that was written and could not be sent) is kept.
    missing: str | None = None
    # With ``missing``: the work of others was sent back as often as an agent may, and is still not right.
    worn_out: bool = False
    # The task goes on without this step.
    skipped: bool = False


@dataclass(frozen=True)
class Move:
    """A step is done: record it and place the task on the next one."""

    done: str | None
    outcome: Outcome
    # The step that starts now. None: nothing is left, the task is finished (or goes to the next agent).
    current: str | None
    # The steps to list after it as still to come.
    ahead: list[str]
    progress: int
    eta_minutes: int | None = None


@dataclass(frozen=True)
class At:
    """Something to do at one step: ask for approval, remind, pass the request up, give up waiting,
    record a failure."""

    ref: Ref
    node: str
    text: str = ""
    # Asking at an approval step: who the step says may decide ("manager", "admin", "owner").
    approver: str = ""
    # Asking for approval, and stopping because something is missing: what the step has done so far, to show
    # while the task waits.
    outcome: Outcome | None = None
