"""The task state machine: which command may move a task from which status to which.

One table, used by every code path that changes a task's status (people now, the workflow engine from
Phase 08). Anything not in the table is refused, so a task cannot reach a status by a route nobody wrote down.

    queued ──start──▶ running ──request_approval──▶ waiting_approval ──approve──▶ running
                        │  ▲                              │
                      pause resume                      reject──▶ rejected
                        ▼  │
                       paused          running ──complete──▶ completed      running ──fail──▶ failed ──retry──▶ running

    skip: like retry, but the failed step is left out and the task goes on with the next.
    cancel: from any status that is not finished.   handoff: from any status except waiting_approval and cancelled.
    redo: a person read a completed or rejected task and asks for it again, from the top.
    send_back: what the stages of a flow left is not right, and it goes back to one of them. A person who looked
    says so, or the agent of a stage that checks (running), or a person who has it corrected once more after that
    agent sent it back as often as it may (failed).
"""

from enum import StrEnum

from opsdesk_api.core.errors import ConflictError

from .enums import TaskStatus

S = TaskStatus


class Command(StrEnum):
    START = "start"
    PAUSE = "pause"
    RESUME = "resume"
    RETRY = "retry"
    SKIP = "skip"
    CANCEL = "cancel"
    REQUEST_APPROVAL = "request_approval"
    APPROVE = "approve"
    REJECT = "reject"
    COMPLETE = "complete"
    FAIL = "fail"
    HANDOFF = "handoff"
    REDO = "redo"
    SEND_BACK = "send_back"


TRANSITIONS: dict[Command, dict[TaskStatus, TaskStatus]] = {
    Command.START: {S.QUEUED: S.RUNNING},
    Command.PAUSE: {S.RUNNING: S.PAUSED},
    Command.RESUME: {S.PAUSED: S.RUNNING},
    Command.RETRY: {S.FAILED: S.RUNNING},
    Command.SKIP: {S.FAILED: S.RUNNING},
    Command.CANCEL: {
        S.QUEUED: S.CANCELLED,
        S.RUNNING: S.CANCELLED,
        S.WAITING_APPROVAL: S.CANCELLED,
        S.PAUSED: S.CANCELLED,
        S.FAILED: S.CANCELLED,
    },
    Command.REQUEST_APPROVAL: {S.RUNNING: S.WAITING_APPROVAL},
    Command.APPROVE: {S.WAITING_APPROVAL: S.RUNNING},
    Command.REJECT: {S.WAITING_APPROVAL: S.REJECTED},
    Command.COMPLETE: {S.RUNNING: S.COMPLETED},
    Command.FAIL: {S.RUNNING: S.FAILED},
    # The next agent starts from the top: a finished or failed task can be passed on too.
    Command.HANDOFF: {
        S.QUEUED: S.QUEUED,
        S.RUNNING: S.QUEUED,
        S.PAUSED: S.QUEUED,
        S.FAILED: S.QUEUED,
        S.COMPLETED: S.QUEUED,
        S.REJECTED: S.QUEUED,
    },
    # Only what a person has read to its end. A failed task is retried, and goes on from the step that failed.
    Command.REDO: {S.COMPLETED: S.QUEUED, S.REJECTED: S.QUEUED},
    Command.SEND_BACK: {S.WAITING_APPROVAL: S.QUEUED, S.RUNNING: S.QUEUED, S.FAILED: S.QUEUED},
}

_IS: dict[TaskStatus, str] = {
    S.QUEUED: "queued",
    S.RUNNING: "running",
    S.WAITING_APPROVAL: "waiting for approval",
    S.PAUSED: "paused",
    S.COMPLETED: "completed",
    S.FAILED: "failed",
    S.REJECTED: "rejected",
    S.CANCELLED: "cancelled",
}
_CANNOT_BE: dict[Command, str] = {
    Command.START: "started",
    Command.PAUSE: "paused",
    Command.RESUME: "resumed",
    Command.RETRY: "retried",
    Command.SKIP: "told to go on without a step",
    Command.CANCEL: "cancelled",
    Command.REQUEST_APPROVAL: "sent for approval",
    Command.APPROVE: "approved",
    Command.REJECT: "rejected",
    Command.COMPLETE: "completed",
    Command.FAIL: "marked as failed",
    Command.HANDOFF: "handed off",
    Command.REDO: "run again",
    Command.SEND_BACK: "sent back",
}


class IllegalTransitionError(ConflictError):
    code = "illegal-transition"

    def __init__(self, status: TaskStatus, command: Command, detail: str | None = None) -> None:
        # ``status`` is the HTTP status of every error, so the task's own status travels as ``taskStatus``.
        super().__init__(
            detail or f"This task is {_IS[status]}, so it cannot be {_CANNOT_BE[command]}.",
            taskStatus=status.value,
            command=command.value,
        )


def transition(status: TaskStatus, command: Command) -> TaskStatus:
    """The status the command leads to. Raises ``IllegalTransitionError`` (409) when it leads nowhere."""
    try:
        return TRANSITIONS[command][status]
    except KeyError:
        if command is Command.HANDOFF and status is S.WAITING_APPROVAL:
            detail = "Approve or reject the pending request before handing this task off."
            raise IllegalTransitionError(status, command, detail) from None
        if command is Command.REDO and status is S.FAILED:
            detail = "This task failed. Retry it: it goes on from the step that failed."
            raise IllegalTransitionError(status, command, detail) from None
        if command is Command.REDO and status not in (S.CANCELLED, S.FAILED):
            detail = f"This task is {_IS[status]}. It can be run again once it is completed or rejected."
            raise IllegalTransitionError(status, command, detail) from None
        raise IllegalTransitionError(status, command) from None
