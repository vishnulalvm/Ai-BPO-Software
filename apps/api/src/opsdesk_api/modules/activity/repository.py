from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import select

from opsdesk_api.core.pagination import paginate
from opsdesk_api.core.repository import Repository

from .models import ActivityEvent


class ActivityRepository(Repository):
    async def page(
        self, company_id: UUID, *, cursor: str | None = None, limit: int = 50
    ) -> tuple[Sequence[ActivityEvent], str | None]:
        """One page of the activity feed, newest first, and the cursor for the next page."""
        query = select(ActivityEvent).where(ActivityEvent.company_id == company_id)
        return await paginate(
            self.session, query, newest_first=ActivityEvent.at, row_id=ActivityEvent.id, cursor=cursor, limit=limit
        )

    async def list_recent(self, company_id: UUID, *, limit: int = 50) -> Sequence[ActivityEvent]:
        """The activity feed, newest first."""
        query = select(ActivityEvent).where(ActivityEvent.company_id == company_id)
        query = query.order_by(ActivityEvent.at.desc(), ActivityEvent.id.desc()).limit(limit)
        return (await self.session.scalars(query)).all()
