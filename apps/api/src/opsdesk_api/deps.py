"""FastAPI dependencies shared by routers.

A request that needs a company goes through four steps, each a dependency of the next::

    get_session → get_principal (verify the token) → get_current_user (find or create the user)
                → get_company_context (check membership of X-Company-ID) → require(permission)

The database learns who is asking at steps 3 and 4 (``set_rls_context``), so row-level security filters
every query that follows.
"""

from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Annotated
from uuid import UUID

import structlog
from fastapi import Depends, Header, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from .core.auth import Principal, TokenVerifier
from .core.config import Settings
from .core.db import Database, set_rls_context
from .core.errors import AppError, ForbiddenError, UnauthorizedError
from .modules.identity.context import CompanyContext
from .modules.identity.models import User
from .modules.identity.permissions import Permission
from .modules.identity.repository import UserRepository
from .modules.identity.service import IdentityService

COMPANY_HEADER = "X-Company-ID"
_bearer = HTTPBearer(auto_error=False, description="The session token from the identity provider (Clerk).")


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    """One session and one transaction per request: committed when the handler returns, rolled back when it raises."""
    db: Database = request.app.state.db
    async with db.session() as session:
        yield session


SessionDep = Annotated[AsyncSession, Depends(get_session)]


async def get_principal(
    request: Request, credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)]
) -> Principal:
    if credentials is None:
        settings: Settings = request.app.state.settings
        if settings.dev_login_email:
            # Local development without an identity provider (the setting is refused anywhere else).
            email = settings.dev_login_email.strip().lower()
            name = (settings.dev_login_name or "").strip() or None
            return Principal(subject=f"local|{email}", email=email, email_verified=True, name=name, local=True)
        raise UnauthorizedError("Sign in to continue.")
    verifier: TokenVerifier = request.app.state.token_verifier
    return await verifier.verify(credentials.credentials)


PrincipalDep = Annotated[Principal, Depends(get_principal)]


async def get_current_user(principal: PrincipalDep, session: SessionDep) -> User:
    identity = IdentityService(session)
    user = await (identity.local_sign_in(principal) if principal.local else identity.sign_in(principal))
    await set_rls_context(
        session, user_id=user.id, user_email=principal.email if principal.email_verified else None, company_id=None
    )
    structlog.contextvars.bind_contextvars(user_id=str(user.id))
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]


async def get_company_context(
    user: CurrentUser,
    session: SessionDep,
    company_id: Annotated[
        UUID | None, Header(alias=COMPANY_HEADER, description="The company to act in. From GET /api/v1/me.")
    ] = None,
) -> CompanyContext:
    if company_id is None:
        raise AppError(f"The {COMPANY_HEADER} header is required.")
    membership = await UserRepository(session).get_membership(user.id, company_id)
    if membership is None:
        # The same answer for "no such company" and "not your company": outsiders learn nothing.
        raise ForbiddenError("You are not a member of this company.")
    await set_rls_context(session, company_id=company_id)
    structlog.contextvars.bind_contextvars(company_id=str(company_id))
    return CompanyContext(user=user, company_id=company_id, role=membership.role)


CompanyContextDep = Annotated[CompanyContext, Depends(get_company_context)]


def require(permission: Permission) -> Callable[[CompanyContext], Awaitable[CompanyContext]]:
    """A dependency that lets the request through only when the member's role has the permission.

    Use it as ``context: Annotated[CompanyContext, Depends(require(Permission.AGENTS_EDIT))]``.
    """

    async def dependency(context: CompanyContextDep) -> CompanyContext:
        if not context.can(permission):
            raise ForbiddenError("Your role does not allow this.", permission=permission.value)
        return context

    return dependency
