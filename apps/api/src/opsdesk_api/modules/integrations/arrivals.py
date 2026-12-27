"""Something arrived from outside and becomes a task: an email, a row, a file in a shared folder.

Whatever it was, it becomes a task once for an agent. That is written down (``trigger_items``) in the
transaction that creates the task, so a look that is repeated, a second worker or a computer that sends a
file again starts nothing twice.
"""

from collections.abc import Sequence
from dataclasses import replace
from uuid import UUID

import sqlalchemy as sa
import structlog
from sqlalchemy.dialects.postgresql import insert

from opsdesk_api.core.db import Database
from opsdesk_api.core.errors import AppError
from opsdesk_api.core.ids import uuid7
from opsdesk_api.modules.files.keeper import Keeper
from opsdesk_api.modules.files.models import File
from opsdesk_api.modules.flows.repository import flow_for_arrivals
from opsdesk_api.modules.identity.context import EngineContext
from opsdesk_api.modules.tasks.service import NewTask, TaskService

from .models import TriggerItem

log = structlog.get_logger("opsdesk.engine")


class _TakenError(Exception):
    """It already has its task."""


async def seen(db: Database, company_id: UUID, agent_id: UUID, external_id: str) -> bool:
    """Whether this was looked at for the agent before."""
    async with db.acting_for(company_id) as session:
        found = await session.scalar(
            sa.select(TriggerItem.id).where(
                TriggerItem.company_id == company_id,
                TriggerItem.agent_id == agent_id,
                TriggerItem.external_id == external_id,
            )
        )
        return found is not None


async def note(db: Database, company_id: UUID, agent_id: UUID, external_id: str) -> None:
    """It was looked at and starts nothing. Written down, so it is not looked at for ever."""
    async with db.acting_for(company_id) as session:
        await session.execute(
            insert(TriggerItem)
            .values(id=uuid7(), company_id=company_id, agent_id=agent_id, external_id=external_id)
            .on_conflict_do_nothing(index_elements=["agent_id", "external_id"])
        )


async def start(
    db: Database,
    keeper: Keeper,
    company_id: UUID,
    *,
    agent_id: UUID,
    agent: str,
    external_id: str,
    new: NewTask,
    files: Sequence[File],
) -> bool:
    """Create the task of something that arrived, once. True when a task was created. Files that were
    brought in for it and went on nothing are let go.

    The task is the agent's own, or it goes through the flow that takes what arrives for this agent."""
    try:
        async with db.acting_for(company_id) as session:
            item_id = await session.scalar(
                insert(TriggerItem)
                .values(id=uuid7(), company_id=company_id, agent_id=agent_id, external_id=external_id)
                .on_conflict_do_nothing(index_elements=["agent_id", "external_id"])
                .returning(TriggerItem.id)
            )
            if item_id is None:  # it has its task: someone else was here first
                raise _TakenError
            # Waits for somebody who is taking the flow away just now: then the task is the agent's own.
            flow = await flow_for_arrivals(session, company_id, agent_id, lock=True)
            if flow is not None:
                new = replace(new, agent_id=None, flow_id=flow.id)
            task = await TaskService(session, EngineContext(company_id, new.channel)).create(new)
            await session.execute(sa.update(TriggerItem).where(TriggerItem.id == item_id).values(task_id=task.id))
    except (_TakenError, AppError) as error:
        await keeper.drop(company_id, [file.id for file in files])
        if isinstance(error, AppError):
            # The agent cannot take it (it was switched off a moment ago). Noted, so it is not tried for ever.
            log.warning("arrival_refused", company_id=str(company_id), agent=agent, error=str(error))
            await note(db, company_id, agent_id, external_id)
        return False
    return True
