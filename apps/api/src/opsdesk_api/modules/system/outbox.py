"""Writing to the outbox. See ``OutboxEvent``."""

from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from .models import OutboxEvent


def emit(session: AsyncSession, company_id: UUID, topic: str, *, only_user: UUID | None = None, **payload: Any) -> None:
    """Queue an event in the current transaction. Values must be JSON: pass ids as strings.

    Nothing is sent here. The row commits or rolls back with the change it describes. Once it is committed,
    the database wakes the relay (a trigger on the table), which numbers it and tells the open streams.

    An event names what changed (``id``) and the streams' readers fetch it through the normal read endpoints,
    so an event never shows anyone more than they could read anyway. ``only_user``: tell just this person.
    """
    session.add(OutboxEvent(company_id=company_id, user_id=only_user, topic=topic, payload=payload))
