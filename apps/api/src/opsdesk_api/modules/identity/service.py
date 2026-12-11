from datetime import timedelta
from typing import Any
from uuid import UUID

import structlog
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from opsdesk_api.core.auth import Principal
from opsdesk_api.core.db import set_rls_context, utcnow
from opsdesk_api.core.errors import ConflictError, ForbiddenError, NotFoundError, UnauthorizedError
from opsdesk_api.core.ids import uuid7
from opsdesk_api.modules.activity.enums import ActivityType
from opsdesk_api.modules.activity.service import Journal
from opsdesk_api.modules.companies.models import Company
from opsdesk_api.modules.system.outbox import emit

from .context import CompanyContext
from .enums import Role
from .models import INVITATION_DAYS, Invitation, Membership, User
from .permissions import outranks
from .repository import MemberRepository, UserRepository

log = structlog.get_logger("opsdesk.identity")


class MissingEmailClaimError(UnauthorizedError):
    code, title = "token-missing-email", "The session token has no email"


class EmailNotVerifiedError(ForbiddenError):
    code, title = "email-not-verified", "Email address is not verified"


class IdentityService:
    """Turns a verified token into a user row, and connects that user to companies."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.users = UserRepository(session)
        self.members = MemberRepository(session)

    async def sign_in(self, principal: Principal) -> User:
        """The user for this token. Created on first sign-in, or linked to a row that was waiting for them.

        A row can exist before its owner ever signs in (the demo owner, for example). It is linked by email,
        and only when the identity provider says the address is verified.
        """
        user = await self.users.get_by_external_auth_id(principal.subject)
        if user is not None:
            if principal.name and principal.name != user.name:
                user.name = principal.name
            changed_email = principal.email and principal.email_verified and principal.email != user.email.lower()
            # The person changed their address at the identity provider. Follow, unless it is taken.
            if changed_email and principal.email and await self.users.get_by_email(principal.email) is None:
                user.email = principal.email
            await self.session.flush()
            return user

        if principal.email is None:
            raise MissingEmailClaimError(
                "Add the email, email_verified and name claims to the Clerk session token (see the README)."
            )
        if not principal.email_verified:
            raise EmailNotVerifiedError("Verify your email address, then sign in again.")

        existing = await self.users.get_by_email(principal.email)
        if existing is not None:
            if existing.external_auth_id is not None:
                # Same address, different account at the identity provider. Never guess: a person decides.
                log.warning("sign_in_email_conflict", user_id=str(existing.id))
                raise ConflictError("This email address belongs to another account. Contact support.")
            existing.external_auth_id = principal.subject
            if principal.name:
                existing.name = principal.name
            await self.session.flush()
            log.info("user_linked", user_id=str(existing.id))
            return existing

        # Two first requests can arrive together (the web app loads several things at once): the loser of the
        # race inserts nothing and reads the winner's row.
        name = principal.name or principal.email.partition("@")[0]
        await self.session.execute(
            insert(User)
            .values(id=uuid7(), external_auth_id=principal.subject, email=principal.email, name=name)
            .on_conflict_do_nothing()
        )
        user = await self.users.get_by_external_auth_id(principal.subject)
        if user is None:
            raise ConflictError("This email address belongs to another account. Contact support.")
        log.info("user_created", user_id=str(user.id))
        return user

    async def local_sign_in(self, principal: Principal) -> User:
        """The user with the development sign-in's email, created when missing.

        The row is found by email and never linked to a provider account, so the same person can sign in
        through the real provider later.
        """
        assert principal.email is not None
        user = await self.users.get_by_email(principal.email)
        if user is None:
            name = principal.name or principal.email.partition("@")[0]
            await self.session.execute(
                insert(User).values(id=uuid7(), email=principal.email, name=name).on_conflict_do_nothing()
            )
            user = await self.users.get_by_email(principal.email)
            assert user is not None
        elif principal.name and user.name != principal.name:
            # The name is a setting here (``OPSDESK_DEV_LOGIN_NAME``), so a changed one is taken.
            user.name = principal.name
            await self.session.flush()
        return user

    async def accept_invitations(self, user: User, principal: Principal) -> int:
        """Join every company that invited this person's verified address. Returns how many were joined."""
        if not (principal.email and principal.email_verified):
            return 0
        now = utcnow()
        invitations = await self.members.open_invitations_for(principal.email, now)
        for invitation in invitations:
            # The invitation is the proof of access to its company: act inside that company to write.
            await set_rls_context(self.session, company_id=invitation.company_id)
            await self.session.execute(
                insert(Membership)
                .values(user_id=user.id, company_id=invitation.company_id, role=invitation.role, title="")
                .on_conflict_do_nothing()
            )
            invitation.accepted_at = now
            invitation.accepted_by = user.id
            emit(self.session, invitation.company_id, "member.joined", id=str(user.id), actor=str(user.id))
            await self.session.flush()
            log.info("invitation_accepted", user_id=str(user.id), company_id=str(invitation.company_id))
        if invitations:
            await set_rls_context(self.session, company_id=None)
        return len(invitations)

    async def companies(self, user: User) -> list[tuple[Membership, Company]]:
        return await self.users.list_companies(user.id)


def a_role(role: Role) -> str:
    return f"an {role.value}" if role.value[0] in "aeiou" else f"a {role.value}"


class MemberService:
    """Who is in a company, with which role, and who is invited. Callers have checked ``members.manage``."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.members = MemberRepository(session)

    async def change_role(self, context: CompanyContext, user_id: UUID, role: Role) -> tuple[Membership, User]:
        membership, user = await self._editable(context, user_id)
        if outranks(role, context.role):
            raise ForbiddenError("You cannot give a role above your own.")
        if membership.role is Role.OWNER and role is not Role.OWNER:
            await self._keep_an_owner(context.company_id, user_id)
        if membership.role is not role:
            change = {"member": user.email, "before": membership.role.value, "after": role.value}
            membership.role = role
            await self._note(
                context, f"made {user.name or user.email} {a_role(role)}", "member.updated", user.id, change
            )
        await self.session.flush()
        return membership, user

    async def remove(self, context: CompanyContext, user_id: UUID) -> None:
        """Remove a member. Anyone may remove themselves (leave); otherwise it needs ``members.manage``."""
        membership, user = await self._editable(context, user_id, allow_self=True)
        if membership.role is Role.OWNER:
            await self._keep_an_owner(context.company_id, user_id)
        left = user_id == context.user.id
        message = "left the company" if left else f"removed {user.name or user.email} from the company"
        await self._note(
            context, message, "member.removed", user.id, {"member": user.email, "role": membership.role.value}
        )
        await self.session.delete(membership)
        await self.session.flush()

    async def invite(self, context: CompanyContext, email: str, role: Role) -> Invitation:
        """Invite an address, or refresh the open invitation it already has (new role, new expiry)."""
        if outranks(role, context.role):
            raise ForbiddenError("You cannot invite someone with a role above your own.")
        if await self.members.is_member(context.company_id, email):
            raise ConflictError("This person is already a member of the company.")
        now = utcnow()
        expires_at = now + timedelta(days=INVITATION_DAYS)
        invitation = await self.members.get_pending_invitation(context.company_id, email)
        if invitation is not None:
            invitation.role = role
            invitation.expires_at = expires_at
            invitation.invited_by = context.user.id
            await self.session.flush()
            return invitation
        # The address stays out of the feed, which every member reads. The invitation itself records it, and
        # so does the audit log, which admins and owners read.
        await self._note(
            context,
            f"invited someone as {a_role(role)}",
            "invitation.created",
            data={"email": email, "role": role.value},
        )
        return await self.members.add(
            Invitation(
                company_id=context.company_id,
                email=email,
                role=role,
                invited_by=context.user.id,
                created_at=now,
                expires_at=expires_at,
            )
        )

    async def revoke(self, context: CompanyContext, invitation_id: UUID) -> None:
        invitation = await self.members.get_invitation(context.company_id, invitation_id)
        if invitation is None or invitation.accepted_at is not None:
            raise NotFoundError("This invitation does not exist or was already accepted.")
        emit(self.session, context.company_id, "invitation.revoked", id=str(invitation.id), actor=str(context.user.id))
        await self.members.delete(invitation)

    async def _note(
        self,
        context: CompanyContext,
        message: str,
        topic: str,
        entity_id: UUID | None = None,
        data: dict[str, Any] | None = None,
    ) -> None:
        """A line in the company's activity feed: who changed the team, and how."""
        journal = Journal(self.session, context)
        await journal.record(
            ActivityType.SYSTEM, f"{journal.who} {message}", topic=topic, entity_id=entity_id, data=data
        )

    async def _editable(
        self, context: CompanyContext, user_id: UUID, *, allow_self: bool = False
    ) -> tuple[Membership, User]:
        row = await self.members.get(context.company_id, user_id)
        if row is None:
            raise NotFoundError("This person is not a member of the company.")
        if user_id == context.user.id:
            if not allow_self:
                raise ForbiddenError("You cannot change your own role. Ask another owner or admin.")
        elif outranks(row[0].role, context.role):
            raise ForbiddenError("You cannot change a member whose role is above your own.")
        return row

    async def _keep_an_owner(self, company_id: UUID, leaving: UUID) -> None:
        owners = await self.members.lock_owners(company_id)
        if set(owners) <= {leaving}:
            raise ConflictError("A company needs at least one owner. Make someone else an owner first.")
