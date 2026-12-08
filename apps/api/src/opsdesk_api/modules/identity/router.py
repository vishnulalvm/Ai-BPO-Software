from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response, status

from opsdesk_api.core.db import utcnow
from opsdesk_api.core.errors import ForbiddenError
from opsdesk_api.deps import CompanyContextDep, CurrentUser, PrincipalDep, SessionDep, require
from opsdesk_api.modules.companies.models import Company
from opsdesk_api.modules.companies.schemas import CompanyOut

from .context import CompanyContext
from .invitation_email import InvitationMailer
from .models import Invitation, Membership, User
from .permissions import ROLE_PERMISSIONS, Permission
from .repository import MemberRepository
from .schemas import (
    InvitationCreate,
    InvitationCreated,
    InvitationOut,
    MemberOut,
    MembershipOut,
    MemberUpdate,
    MeOut,
    UserOut,
)
from .service import IdentityService, MemberService

router = APIRouter(tags=["identity"])
ManagesMembers = Annotated[CompanyContext, Depends(require(Permission.MEMBERS_MANAGE))]


def membership_out(membership: Membership, company: Company) -> MembershipOut:
    return MembershipOut(
        company=CompanyOut.model_validate(company),
        role=membership.role,
        title=membership.title,
        permissions=sorted(ROLE_PERMISSIONS[membership.role]),
    )


def member_out(membership: Membership, user: User) -> MemberOut:
    return MemberOut(
        user_id=user.id,
        name=user.name,
        email=user.email,
        role=membership.role,
        title=membership.title,
        joined_at=membership.created_at,
    )


def invitation_fields(invitation: Invitation) -> dict[str, object]:
    return {
        "id": invitation.id,
        "email": invitation.email,
        "role": invitation.role,
        "created_at": invitation.created_at,
        "expires_at": invitation.expires_at,
        "expired": invitation.expires_at <= utcnow(),
    }


@router.get("/me")
async def me(user: CurrentUser, principal: PrincipalDep, session: SessionDep) -> MeOut:
    """The signed-in user and their companies. The web app calls this first, after every sign-in.

    Open invitations for the user's verified email are accepted here, so an invited person is in as soon
    as they sign up.
    """
    identity = IdentityService(session)
    await identity.accept_invitations(user, principal)
    companies = await identity.companies(user)
    return MeOut(
        user=UserOut.model_validate(user),
        memberships=[membership_out(membership, company) for membership, company in companies],
    )


@router.get("/members")
async def list_members(context: CompanyContextDep, session: SessionDep) -> list[MemberOut]:
    rows = await MemberRepository(session).list(context.company_id)
    return [member_out(membership, user) for membership, user in rows]


@router.patch("/members/{user_id}")
async def change_member_role(
    user_id: UUID, body: MemberUpdate, context: ManagesMembers, session: SessionDep
) -> MemberOut:
    membership, user = await MemberService(session).change_role(context, user_id, body.role)
    return member_out(membership, user)


@router.delete("/members/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_member(user_id: UUID, context: CompanyContextDep, session: SessionDep) -> Response:
    """Remove a member. Members may remove themselves (leave the company)."""
    if user_id != context.user.id and not context.can(Permission.MEMBERS_MANAGE):
        raise ForbiddenError("Your role does not allow this.", permission=Permission.MEMBERS_MANAGE.value)
    await MemberService(session).remove(context, user_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/invitations")
async def list_invitations(context: ManagesMembers, session: SessionDep) -> list[InvitationOut]:
    invitations = await MemberRepository(session).list_invitations(context.company_id)
    return [InvitationOut(**invitation_fields(invitation)) for invitation in invitations]


@router.post("/invitations", status_code=status.HTTP_201_CREATED)
async def invite_member(
    body: InvitationCreate, context: ManagesMembers, session: SessionDep, request: Request
) -> InvitationCreated:
    """Invite an email address. Inviting the same address again renews the invitation."""
    invitation = await MemberService(session).invite(context, body.email, body.role)
    mailer: InvitationMailer = request.app.state.invitation_mailer
    email_sent = await mailer.send(invitation.email)
    return InvitationCreated(**invitation_fields(invitation), email_sent=email_sent)


@router.delete("/invitations/{invitation_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_invitation(invitation_id: UUID, context: ManagesMembers, session: SessionDep) -> Response:
    await MemberService(session).revoke(context, invitation_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
