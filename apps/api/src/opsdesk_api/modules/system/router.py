from datetime import timedelta
from typing import Annotated

import sqlalchemy as sa
from fastapi import APIRouter, Header, Request
from fastapi.responses import StreamingResponse

from opsdesk_api.core.config import Settings
from opsdesk_api.core.schemas import ApiModel
from opsdesk_api.deps import CompanyContextDep, SessionDep

from .live import EventReader, follow
from .models import EngineStatus, OutboxPosition

router = APIRouter(tags=["live"])


class StreamPosition(ApiModel):
    position: int


class EngineOut(ApiModel):
    # False: no worker is running. Tasks stay where they are until one is started again.
    running: bool


@router.get("/engine", tags=["tasks"])
async def engine_status(request: Request, context: CompanyContextDep, session: SessionDep) -> EngineOut:
    """Whether the workflow engine is running tasks right now. A worker reports in every few seconds."""
    settings: Settings = request.app.state.settings
    alive = sa.select(
        sa.func.coalesce(EngineStatus.seen_at > sa.func.now() - timedelta(seconds=settings.engine_alive_seconds), False)
    ).where(EngineStatus.id == 1)
    return EngineOut(running=bool(await session.scalar(alive)))


@router.get("/stream/position")
async def stream_position(context: CompanyContextDep, session: SessionDep) -> StreamPosition:
    """Where the event stream stands now.

    Read this before loading a company's data, then open `GET /stream` with `Last-Event-ID` set to it.
    A change made while the data was loading is then sent again by the stream, and is never missed.
    """
    return StreamPosition(position=(await session.get_one(OutboxPosition, 1)).last_seq)


@router.get(
    "/stream",
    response_class=StreamingResponse,
    responses={
        200: {"description": "Server-sent events.", "content": {"text/event-stream": {"schema": {"type": "string"}}}}
    },
)
async def stream(
    request: Request,
    context: CompanyContextDep,
    session: SessionDep,
    last_event_id: Annotated[
        int | None,
        Header(alias="Last-Event-ID", ge=0, description="Send what happened after this event. Omit to start from now."),
    ] = None,
) -> StreamingResponse:
    """What changes in the company, as it happens (server-sent events).

    An event names what changed: `{"type": "task.updated", "at": "…", "data": {"id": "…"}}`. Fetch the thing
    itself through its read endpoint. Events about a chat go to the chat's owner only.

    - `ready` follows the events that were missed: the stream is up to date from here on.
    - `reset` means the events after `Last-Event-ID` are no longer kept (they are kept for a day): load the
      company's data again.
    - A comment line (`: ping`) is sent every 15 seconds while nothing happens.
    - The stream ends after a few minutes, when the server restarts and when the person leaves the company.
      Open it again with the `id` of the last event received and a fresh token.
    """
    settings: Settings = request.app.state.settings
    reader = EventReader(request.app.state.db, context.company_id, context.user.id)
    # The request's own session did its work (who is asking, and are they a member). Give its connection
    # back now: this response stays open for minutes.
    await session.commit()
    await session.close()
    body = follow(
        request.app.state.hub,
        reader,
        last_event_id,
        max_seconds=settings.stream_max_seconds,
        ping_seconds=settings.stream_ping_seconds,
    )
    # "no-cache" and no buffering: every proxy on the way must pass each event on as it comes.
    return StreamingResponse(
        body, media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
    )
