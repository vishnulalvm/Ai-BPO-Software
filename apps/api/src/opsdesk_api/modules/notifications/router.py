import sqlalchemy as sa
from fastapi import APIRouter, Request
from sqlalchemy.ext.asyncio import AsyncSession

from opsdesk_api.core.errors import InvalidError
from opsdesk_api.core.pagination import Cursor, Limit
from opsdesk_api.deps import CompanyContextDep, SessionDep
from opsdesk_api.modules.companies.models import CompanySettings
from opsdesk_api.modules.companies.schemas import NotificationSettings
from opsdesk_api.modules.identity.context import CompanyContext

from .enums import Channel, Group
from .repository import InboxRepository
from .routing import offered, wants
from .schemas import ChoiceIn, ChoiceOut, NotificationOut, NotificationPage, PreferencesOut, ReadIn, UnreadOut

router = APIRouter(tags=["notifications"])

PAGE = 30


@router.get("/notifications")
async def list_notifications(
    context: CompanyContextDep, session: SessionDep, cursor: Cursor = None, limit: Limit = PAGE
) -> NotificationPage:
    """What the signed-in person was told in this company, newest first, and how much of it is unread."""
    inbox = InboxRepository(session)
    rows, next_cursor = await inbox.page(context.company_id, context.user.id, cursor=cursor, limit=limit)
    return NotificationPage(
        items=[NotificationOut.model_validate(row) for row in rows],
        next_cursor=next_cursor,
        unread=await inbox.unread(context.company_id, context.user.id),
    )


@router.post("/notifications/read")
async def read_notifications(body: ReadIn, context: CompanyContextDep, session: SessionDep) -> UnreadOut:
    """Mark notifications as read: the ones named, or all of them. Marking one twice changes nothing."""
    inbox = InboxRepository(session)
    await inbox.mark_read(context.company_id, context.user.id, body.ids)
    return UnreadOut(unread=await inbox.unread(context.company_id, context.user.id))


async def _preferences(request: Request, context: CompanyContext, session: AsyncSession) -> PreferencesOut:
    stored = await session.scalar(
        sa.select(CompanySettings.notifications).where(CompanySettings.company_id == context.company_id)
    )
    defaults = NotificationSettings.model_validate(stored or {}).model_dump()
    chosen = await InboxRepository(session).choices(context.company_id, context.user.id)
    settings = request.app.state.settings
    return PreferencesOut(
        choices=[
            ChoiceOut(
                group=group,
                app=None if group is Group.DAILY_DIGEST else wants(group, Channel.APP, chosen, defaults),
                email=wants(group, Channel.EMAIL, chosen, defaults),
            )
            for group in offered(context.role)
        ],
        email_ready=settings.mail_ready,
        address=context.user.email,
        digest_hour=settings.digest_hour,
    )


@router.get("/notifications/preferences")
async def get_preferences(request: Request, context: CompanyContextDep, session: SessionDep) -> PreferencesOut:
    """What the signed-in person is told about in this company, in Opsdesk and by email. Where they have
    not chosen, the company's defaults hold."""
    return await _preferences(request, context, session)


@router.put("/notifications/preferences")
async def set_preference(
    body: ChoiceIn, request: Request, context: CompanyContextDep, session: SessionDep
) -> PreferencesOut:
    """Switch one kind of news on or off for yourself, in Opsdesk or by email. Answers with all your choices."""
    if body.group not in offered(context.role):
        raise InvalidError("Your role does not get this kind of notification.", field="group")
    if body.group is Group.DAILY_DIGEST and body.channel is Channel.APP:
        raise InvalidError("The day's summary is an email. It cannot be switched on in Opsdesk.", field="channel")
    await InboxRepository(session).choose(context.company_id, context.user.id, body.group, body.channel, body.on)
    return await _preferences(request, context, session)
