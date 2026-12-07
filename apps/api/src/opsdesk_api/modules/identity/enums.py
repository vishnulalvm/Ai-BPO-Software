from enum import StrEnum


class Role(StrEnum):
    """What a member may do in a company. Phase 04 maps roles to permissions."""

    OWNER = "owner"
    ADMIN = "admin"
    MANAGER = "manager"
    OPERATOR = "operator"
    VIEWER = "viewer"
