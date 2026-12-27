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


async def is_called(session: AsyncSession, company_id: UUID, name: str, but: UUID | None = None) -> bool:
    """Whether another flow of the company already has this name, in whatever capitals."""
    query = sa.select(Flow.id).where(
        Flow.company_id == company_id, Flow.removed_at.is_(None), sa.func.lower(Flow.name) == name.lower()
    )
    if but is not None:
        query = query.where(Flow.id != but)
    return await session.scalar(query.limit(1)) is not None


async def flow_for_arrivals(
    session: AsyncSession, company_id: UUID, agent_id: UUID, *, lock: bool = False
) -> Flow | None:
    """The flow that takes what arrives for this agent, when one does. Otherwise the agent takes it alone.

    With ``lock``, somebody who is changing it or taking it away at this moment is waited for, and it stays as
    it is until the caller has saved."""
    query = sa.select(Flow).where(
        Flow.company_id == company_id, Flow.arrivals_for == agent_id, Flow.removed_at.is_(None)
    )
    if lock:
        query = query.with_for_update(read=True, key_share=True)
    return await session.scalar(query)
