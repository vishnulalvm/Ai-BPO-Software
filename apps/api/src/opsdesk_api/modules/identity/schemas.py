from datetime import datetime
from typing import Annotated
from uuid import UUID

from pydantic import StringConstraints

from opsdesk_api.core.schemas import ApiModel
from opsdesk_api.modules.companies.schemas import CompanyOut

from .enums import Role
from .permissions import Permission

Email = Annotated[
    str, StringConstraints(strip_whitespace=True, to_lower=True, max_length=254, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
]


class UserOut(ApiModel):
    id: UUID
    email: str
    name: str


class MembershipOut(ApiModel):
    company: CompanyOut
    role: Role
    title: str
    # What this role may do, so the web app can hide controls. The API checks again on every request.
    permissions: list[Permission]


class MeOut(ApiModel):
    user: UserOut
    memberships: list[MembershipOut]


class MemberOut(ApiModel):
    user_id: UUID
    name: str
    email: str
    role: Role
    title: str
    joined_at: datetime


class MemberUpdate(ApiModel):
    role: Role


class InvitationCreate(ApiModel):
    email: Email
    role: Role = Role.OPERATOR


class InvitationOut(ApiModel):
    id: UUID
    email: str
    role: Role
    created_at: datetime
    expires_at: datetime
    expired: bool


class InvitationCreated(InvitationOut):
    # False: no email went out. Ask the person to sign up with this address at the app's URL.
    email_sent: bool
