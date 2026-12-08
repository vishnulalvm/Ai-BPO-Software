from dataclasses import dataclass
from uuid import UUID

from .enums import Role
from .models import User
from .permissions import Permission, can


@dataclass(frozen=True)
class CompanyContext:
    """The signed-in user acting in one company. Built once per request by ``deps.get_company_context``."""

    user: User
    company_id: UUID
    role: Role

    def can(self, permission: Permission) -> bool:
        return can(self.role, permission)
