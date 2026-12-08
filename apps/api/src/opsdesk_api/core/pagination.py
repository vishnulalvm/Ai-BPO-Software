"""Cursor pagination for lists that grow without limit (tasks, approvals, activity).

A page is "the next ``limit`` rows after this one", not "rows 200 to 250". That stays correct while new rows
arrive, and page 500 costs the same as page 1. The cursor is opaque to clients: they send back what they got.
"""

import base64
import binascii
from collections.abc import Sequence
from datetime import datetime
from typing import Annotated, Any
from uuid import UUID

import sqlalchemy as sa
from fastapi import Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute

from .errors import AppError
from .schemas import ApiModel

DEFAULT_LIMIT = 50
MAX_LIMIT = 200

Limit = Annotated[int, Query(ge=1, le=MAX_LIMIT, description="How many items to return.")]
Cursor = Annotated[
    str | None, Query(max_length=200, description="`nextCursor` from the previous page. Omit for the first page.")
]


class Page[T](ApiModel):
    items: list[T]
    # Send this as `cursor` to get the next page. Null on the last page.
    next_cursor: str | None


class InvalidCursorError(AppError):
    code, title = "invalid-cursor", "Invalid cursor"


def encode_cursor(at: datetime, row_id: UUID) -> str:
    return base64.urlsafe_b64encode(f"{at.isoformat()}|{row_id}".encode()).decode()


def decode_cursor(cursor: str) -> tuple[datetime, UUID]:
    try:
        at, _, row_id = base64.urlsafe_b64decode(cursor.encode()).decode().partition("|")
        return datetime.fromisoformat(at), UUID(row_id)
    except (ValueError, binascii.Error) as error:
        raise InvalidCursorError("This cursor is not valid. Start again from the first page.") from error


async def paginate[M](
    session: AsyncSession,
    query: sa.Select[M],
    *,
    newest_first: InstrumentedAttribute[datetime],
    row_id: InstrumentedAttribute[UUID],
    cursor: str | None,
    limit: int,
) -> tuple[Sequence[M], str | None]:
    """Run ``query`` newest first and return one page plus the cursor for the next.

    The id breaks ties between rows with the same timestamp, so no row is skipped or repeated.
    """
    if cursor is not None:
        at, last_id = decode_cursor(cursor)
        query = query.where(sa.or_(newest_first < at, sa.and_(newest_first == at, row_id < last_id)))
    # One row more than asked for tells us whether another page exists.
    rows = list((await session.scalars(query.order_by(newest_first.desc(), row_id.desc()).limit(limit + 1))).all())
    if len(rows) <= limit:
        return rows, None
    page = rows[:limit]
    last: Any = page[-1]
    return page, encode_cursor(getattr(last, newest_first.key), getattr(last, row_id.key))
