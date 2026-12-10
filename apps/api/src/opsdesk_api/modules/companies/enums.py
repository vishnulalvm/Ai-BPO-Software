from enum import StrEnum


class BillingMode(StrEnum):
    BYOK = "byok"
    MANAGED = "managed"


class AtLimit(StrEnum):
    """What happens when a company has used the actions its plan includes for the month."""

    STOP = "stop"  # agents do no more work until the next month, or until the plan is raised
    CONTINUE = "continue"  # agents go on; the usage screen shows what is above the plan
