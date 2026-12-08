"""Writes that are safe to send twice.

A client that did not get a reply (a dropped connection) sends the request again with the same
``Idempotency-Key`` header. The work happens once: the second request gets the first one's reply.

The key is stored in the same transaction as the work, so there is no window where one is saved without
the other. A second request that arrives while the first is still running waits on the unique index, then
reads the stored reply.
"""

import hashlib
from collections.abc import Awaitable, Callable
from datetime import timedelta
from typing import Annotated, Any

import sqlalchemy as sa
from fastapi import Depends, Header, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy.dialects.postgresql import insert

from opsdesk_api.core.db import utcnow
from opsdesk_api.core.errors import AppError, InvalidError
from opsdesk_api.core.ids import uuid7
from opsdesk_api.deps import CompanyContextDep, SessionDep
from opsdesk_api.modules.identity.context import CompanyContext

from .models import IdempotencyKey

HEADER = "Idempotency-Key"
KEEP_FOR = timedelta(hours=24)
REPLAYED_HEADER = "Idempotent-Replayed"


class Idempotency:
    def __init__(self, request: Request, session: SessionDep, context: CompanyContext, key: str | None) -> None:
        self.request = request
        self.session = session
        self.context = context
        self.key = key

    async def run[T: BaseModel](self, work: Callable[[], Awaitable[T]], *, status_code: int = 200) -> T | JSONResponse:
        """Do the work, or return what it returned the first time this key was used."""
        if self.key is None:
            return await work()

        company_id, user_id = self.context.company_id, self.context.user.id
        body = await self.request.body()
        fingerprint = hashlib.sha256(
            b"\n".join([self.request.method.encode(), self.request.url.path.encode(), body])
        ).hexdigest()

        # Old keys go as new ones come in: no separate clean-up job to run.
        await self.session.execute(
            sa.delete(IdempotencyKey).where(
                IdempotencyKey.company_id == company_id, IdempotencyKey.created_at < utcnow() - KEEP_FOR
            )
        )
        claimed = await self.session.scalar(
            insert(IdempotencyKey)
            .values(id=uuid7(), company_id=company_id, user_id=user_id, key=self.key, request_hash=fingerprint)
            .on_conflict_do_nothing(index_elements=["company_id", "user_id", "key"])
            .returning(IdempotencyKey.id)
        )
        if claimed is None:
            stored = await self.session.scalar(
                sa.select(IdempotencyKey).where(
                    IdempotencyKey.company_id == company_id,
                    IdempotencyKey.user_id == user_id,
                    IdempotencyKey.key == self.key,
                )
            )
            if stored is None or stored.status_code is None:  # pragma: no cover (deleted between the two statements)
                raise AppError("This request could not be matched to its first attempt. Send it again with a new key.")
            if stored.request_hash != fingerprint:
                raise InvalidError(f"This {HEADER} was already used for a different request. Use a new key.")
            return JSONResponse(stored.response, status_code=stored.status_code, headers={REPLAYED_HEADER: "true"})

        result = await work()
        await self.session.execute(
            sa.update(IdempotencyKey)
            .where(IdempotencyKey.id == claimed)
            .values(status_code=status_code, response=result.model_dump(mode="json", by_alias=True))
        )
        return result


async def get_idempotency(
    request: Request,
    session: SessionDep,
    context: CompanyContextDep,
    key: Annotated[
        str | None,
        Header(
            alias=HEADER,
            min_length=8,
            max_length=255,
            description="A value you make up, unique to this action (a UUID). Send the same one when you retry.",
        ),
    ] = None,
) -> Idempotency:
    return Idempotency(request, session, context, key)


IdempotencyDep = Annotated[Idempotency, Depends(get_idempotency)]
Reply = Any  # a handler that goes through ``Idempotency.run`` returns its model, or the stored JSON reply
