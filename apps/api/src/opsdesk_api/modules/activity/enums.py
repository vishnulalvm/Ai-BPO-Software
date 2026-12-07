from enum import StrEnum


class ActivityType(StrEnum):
    TASK = "task"
    APPROVAL = "approval"
    AGENT = "agent"
    INTEGRATION = "integration"
    SYSTEM = "system"
