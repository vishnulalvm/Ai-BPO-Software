from enum import StrEnum


class ChatRole(StrEnum):
    USER = "user"
    AGENT = "agent"


class ChatState(StrEnum):
    """Where a message is. A person's message is done when it is saved; an agent's answer takes time."""

    DONE = "done"
    WRITING = "writing"  # the agent is answering: the text grows
    STOPPED = "stopped"  # the person stopped the answer; what was written stays
    FAILED = "failed"  # no answer came; the text says why
