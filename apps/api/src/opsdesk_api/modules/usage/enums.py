from enum import StrEnum


class UsageKind(StrEnum):
    """What a usage record meters."""

    STEP = "step"  # one doing of a workflow step that called a model
    CHAT = "chat"  # one answer in a chat
    SUMMARY = "summary"  # sample data: a day's total for an agent, with no model behind it
