from enum import StrEnum


class TaskStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    WAITING_APPROVAL = "waiting_approval"
    PAUSED = "paused"
    COMPLETED = "completed"
    FAILED = "failed"
    REJECTED = "rejected"
    CANCELLED = "cancelled"


# A part of a task in one of these states has reported. A failed one has not: a person retries or cancels it.
REPORTED_STATUSES = frozenset({TaskStatus.COMPLETED, TaskStatus.REJECTED, TaskStatus.CANCELLED})

# A task in one of these states is finished and has ``finished_at`` set.
TERMINAL_STATUSES = frozenset({TaskStatus.COMPLETED, TaskStatus.FAILED, TaskStatus.REJECTED, TaskStatus.CANCELLED})


class Priority(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    URGENT = "urgent"


class Difficulty(StrEnum):
    """What a lead says about a part it gives away. It chooses the model (``runtime/economy.py``)."""

    SIMPLE = "simple"
    DIFFICULT = "difficult"


class DraftStatus(StrEnum):
    """Where a message that an agent wrote is."""

    WRITTEN = "written"  # kept with the task only
    SAVED = "saved"  # a draft in the company's mailbox
    SENT = "sent"
    GONE = "gone"  # its draft is no longer in the mailbox: a person sent or deleted it there


class StepState(StrEnum):
    DONE = "done"
    CURRENT = "current"
    PENDING = "pending"
    FAILED = "failed"
    SKIPPED = "skipped"  # the task went on without it: a person said so, or its workflow does


# The task is past a step in one of these states.
PASSED_STATES = frozenset({StepState.DONE, StepState.SKIPPED})


class Stopped(StrEnum):
    """Why a failed task waits for a person, when it is no error."""

    MISSING = "missing"  # a step could not be done: something it needs is not there
    ROUNDS = "rounds"  # work was sent back ``MOST_CORRECTIONS`` times and is still not right


# How often an agent may send the same work back to be corrected. After that a person decides.
MOST_CORRECTIONS = 3


class EventTone(StrEnum):
    INFO = "info"
    SUCCESS = "success"
    WARNING = "warning"
    FAILURE = "failure"


class HandoffBy(StrEnum):
    PERSON = "person"
    AGENT = "agent"  # an agent passed it on. With a stage: its check sent the work back to that stage
    FLOW = "flow"  # a stage of the task's flow is done, and the next one began


class StageState(StrEnum):
    """Where a stage of a task's flow stands. How the work in the current one goes is the task's status."""

    WAITING = "waiting"  # its turn has not come, or comes again after an earlier stage was corrected
    CURRENT = "current"
    DONE = "done"


class RepeatEvery(StrEnum):
    DAY = "day"
    WEEKDAY = "weekday"
    WEEK = "week"
    MONTH = "month"


# What a status is called until a company chooses its own wording (Settings → Task statuses).
DEFAULT_STATUS_LABELS: dict[TaskStatus, str] = {
    TaskStatus.QUEUED: "Queued",
    TaskStatus.RUNNING: "Running",
    TaskStatus.WAITING_APPROVAL: "Waiting for approval",
    TaskStatus.PAUSED: "Paused",
    TaskStatus.COMPLETED: "Completed",
    TaskStatus.FAILED: "Failed",
    TaskStatus.REJECTED: "Rejected",
    TaskStatus.CANCELLED: "Cancelled",
}

# Statuses that still need work or a decision. "failed" is here because a failed task waits for a retry.
OPEN_STATUSES = frozenset(
    {TaskStatus.QUEUED, TaskStatus.RUNNING, TaskStatus.WAITING_APPROVAL, TaskStatus.PAUSED, TaskStatus.FAILED}
)
