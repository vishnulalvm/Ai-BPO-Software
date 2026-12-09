from enum import StrEnum


class CommandStatus(StrEnum):
    # Asked, and the office computer has not collected it yet.
    WAITING = "waiting"
    # Collected. Its answer has not come back.
    SENT = "sent"
    DONE = "done"
    FAILED = "failed"
    # Given up before the office computer collected it: it will not be done.
    CANCELLED = "cancelled"
