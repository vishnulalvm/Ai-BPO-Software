from enum import StrEnum


class PlanStatus(StrEnum):
    # A proposal: the team designer wrote it, and a person may change it. Nothing exists yet.
    DRAFT = "draft"
    # A person approved it and its agents were created. It no longer changes.
    CREATED = "created"
