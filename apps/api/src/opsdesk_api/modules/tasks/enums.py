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


# A task in one of these states is finished and has ``finished_at`` set.
TERMINAL_STATUSES = frozenset({TaskStatus.COMPLETED, TaskStatus.FAILED, TaskStatus.REJECTED, TaskStatus.CANCELLED})


class Priority(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    URGENT = "urgent"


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


class EventTone(StrEnum):
    INFO = "info"
    SUCCESS = "success"
    WARNING = "warning"
    FAILURE = "failure"


class HandoffBy(StrEnum):
    PERSON = "person"
    AGENT = "agent"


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
