from enum import StrEnum


class AfterFix(StrEnum):
    """The way back to a check that sent work to an earlier stage, once that stage has corrected it."""

    AGAIN = "again"  # through the stages in between: their work was built on what was wrong
    STRAIGHT = "straight"  # they stay as they are
