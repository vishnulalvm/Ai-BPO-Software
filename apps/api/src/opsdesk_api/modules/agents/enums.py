from enum import StrEnum


class ModelProvider(StrEnum):
    CLAUDE = "claude"
    OPENAI = "openai"
    GEMINI = "gemini"


class ApprovalPolicy(StrEnum):
    ALWAYS = "always"
    SELECTED = "selected"
    AUTONOMOUS = "autonomous"


class AgentLevel(StrEnum):
    """Where an agent stands in the hierarchy. An agent reports to one of a higher level, so nobody can end
    up above themselves and a task is passed down twice at most."""

    MANAGER = "manager"
    LEAD = "lead"
    AGENT = "agent"

    @property
    def rank(self) -> int:
        return {AgentLevel.MANAGER: 2, AgentLevel.LEAD: 1, AgentLevel.AGENT: 0}[self]


class AgentStatus(StrEnum):
    """Worked out from the agent's switches and its tasks, never stored, so it cannot disagree with them."""

    WORKING = "working"  # running at least one task
    READY = "ready"  # online, with tasks queued or waiting for a person
    IDLE = "idle"  # online, nothing to do
    PAUSED = "paused"  # paused by a person
    ATTENTION = "attention"  # a task failed and waits for someone
    DISABLED = "disabled"  # switched off
