"""What each role may do. The API enforces this; the web app only uses it to hide controls.

Reading the company's data needs no permission: every member may read.
"""

from enum import StrEnum

from .enums import Role


class Permission(StrEnum):
    TASKS_CREATE = "tasks.create"
    TASKS_MANAGE = "tasks.manage"  # pause, resume, retry, cancel, hand off
    CHAT_USE = "chat.use"
    FILES_ADD = "files.add"  # upload a file, for a task or a chat message
    SCHEDULES_MANAGE = "schedules.manage"
    APPROVALS_DECIDE = "approvals.decide"
    AGENTS_EDIT = "agents.edit"
    INTEGRATIONS_MANAGE = "integrations.manage"
    SETTINGS_EDIT = "settings.edit"
    MEMBERS_MANAGE = "members.manage"
    AUDIT_READ = "audit.read"  # read, check and export the audit log
    BILLING_MANAGE = "billing.manage"
    COMPANY_DELETE = "company.delete"


_OPERATOR = frozenset(
    {
        Permission.TASKS_CREATE,
        Permission.TASKS_MANAGE,
        Permission.CHAT_USE,
        Permission.FILES_ADD,
        Permission.SCHEDULES_MANAGE,
    }
)
_MANAGER = _OPERATOR | {Permission.APPROVALS_DECIDE}
_ADMIN = _MANAGER | {
    Permission.AGENTS_EDIT,
    Permission.INTEGRATIONS_MANAGE,
    Permission.SETTINGS_EDIT,
    Permission.MEMBERS_MANAGE,
    Permission.AUDIT_READ,
}
_OWNER = _ADMIN | {Permission.BILLING_MANAGE, Permission.COMPANY_DELETE}

ROLE_PERMISSIONS: dict[Role, frozenset[Permission]] = {
    Role.VIEWER: frozenset(),
    Role.OPERATOR: _OPERATOR,
    Role.MANAGER: _MANAGER,
    Role.ADMIN: _ADMIN,
    Role.OWNER: _OWNER,
}

# Higher outranks lower. A member cannot grant, change or remove a role above their own.
ROLE_RANK: dict[Role, int] = {Role.VIEWER: 0, Role.OPERATOR: 1, Role.MANAGER: 2, Role.ADMIN: 3, Role.OWNER: 4}


def can(role: Role, permission: Permission) -> bool:
    return permission in ROLE_PERMISSIONS[role]


def outranks(role: Role, other: Role) -> bool:
    return ROLE_RANK[role] > ROLE_RANK[other]
