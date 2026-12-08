"""Writing to the outbox. See ``OutboxEvent``."""

from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from .models import OutboxEvent


def emit(session: AsyncSession, company_id: UUID, topic: str, **payload: Any) -> None:
    """Queue an event in the current transaction. Values must be JSON: pass ids as strings.

    Nothing is sent here. The row commits or rolls back with the change it describes.
    """
    session.add(OutboxEvent(company_id=company_id, topic=topic, payload=payload))
