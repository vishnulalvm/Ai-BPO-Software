from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from .models import Flow


async def standing_flow(session: AsyncSession, company_id: UUID, flow_id: UUID, *, lock: bool = False) -> Flow | None:
    """The flow, unless a person took it away."""
    query = sa.select(Flow).where(Flow.company_id == company_id, Flow.id == flow_id, Flow.removed_at.is_(None))
    if lock:
        query = query.with_for_update().execution_options(populate_existing=True)
    return await session.scalar(query)
