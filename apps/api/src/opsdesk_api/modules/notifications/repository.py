from collections.abc import Sequence
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert

from opsdesk_api.core.db import utcnow
from opsdesk_api.core.pagination import paginate
from opsdesk_api.core.repository import Repository
from opsdesk_api.modules.system.outbox import emit

from .enums import Channel, Group
from .models import Notification, NotificationPreference


class InboxRepository(Repository):
    """One person's notifications in one company. Every query names the person: nobody reads another's."""

    def _mine(self, company_id: UUID, user_id: UUID) -> list[sa.ColumnElement[bool]]:
        return [Notification.company_id == company_id, Notification.user_id == user_id, Notification.in_app.is_(True)]

    async def page(
        self, company_id: UUID, user_id: UUID, *, cursor: str | None = None, limit: int = 30
    ) -> tuple[Sequence[Notification], str | None]:
        """Newest first, and the cursor for the next page."""
        return await paginate(
            self.session,
            sa.select(Notification).where(*self._mine(company_id, user_id)),
            newest_first=Notification.created_at,
            row_id=Notification.id,
            cursor=cursor,
            limit=limit,
        )

    async def unread(self, company_id: UUID, user_id: UUID) -> int:
        count = await self.session.scalar(
            sa.select(sa.func.count())
            .select_from(Notification)
            .where(*self._mine(company_id, user_id), Notification.read_at.is_(None))
        )
        return int(count or 0)

    async def mark_read(self, company_id: UUID, user_id: UUID, ids: Sequence[UUID] | None) -> int:
        """These, or with None all of them, are read. Tells the person's other windows. Returns how many
        were unread until now."""
        which = [*self._mine(company_id, user_id), Notification.read_at.is_(None)]
        if ids is not None:
            which.append(Notification.id.in_(ids))
        changed = (
            await self.session.scalars(
                sa.update(Notification).where(*which).values(read_at=utcnow()).returning(Notification.id)
            )
        ).all()
        if changed:
            emit(self.session, company_id, "notification.read", only_user=user_id, id=None)
        return len(changed)

    async def choices(self, company_id: UUID, user_id: UUID) -> dict[tuple[Group, Channel], bool]:
        rows = await self.session.scalars(
            sa.select(NotificationPreference).where(
                NotificationPreference.company_id == company_id, NotificationPreference.user_id == user_id
            )
        )
        return {(Group(row.topic), Channel(row.channel)): row.enabled for row in rows}

    async def choose(self, company_id: UUID, user_id: UUID, group: Group, channel: Channel, on: bool) -> None:
        """Keep the person's choice. Chosen again, it replaces the earlier one."""
        await self.session.execute(
            insert(NotificationPreference)
            .values(company_id=company_id, user_id=user_id, topic=group, channel=channel, enabled=on)
            .on_conflict_do_update(
                index_elements=["company_id", "user_id", "topic", "channel"],
                set_={"enabled": on, "updated_at": utcnow()},
            )
        )
