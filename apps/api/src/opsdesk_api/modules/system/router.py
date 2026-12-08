import asyncio
import time
from collections.abc import AsyncIterable
from typing import Annotated

from fastapi import APIRouter, Header, Request
from fastapi.sse import EventSourceResponse, ServerSentEvent

from opsdesk_api.core.config import Settings
from opsdesk_api.core.schemas import ApiModel
from opsdesk_api.deps import CompanyContextDep, SessionDep

from .live import EventReader, Hub
from .models import OutboxEvent, OutboxPosition

router = APIRouter(tags=["live"])


class StreamPosition(ApiModel):
    position: int


@router.get("/stream/position")
async def stream_position(context: CompanyContextDep, session: SessionDep) -> StreamPosition:
    """Where the event stream stands now.

    Read this before loading a company's data, then open `GET /stream` with `Last-Event-ID` set to it.
    A change made while the data was loading is then sent again by the stream, and is never missed.
    """
    return StreamPosition(position=(await session.get_one(OutboxPosition, 1)).last_seq)


def _sse(event: OutboxEvent) -> ServerSentEvent:
    at = event.created_at.isoformat().replace("+00:00", "Z")  # as every other timestamp of the API
    data = {"type": event.topic, "at": at, "data": event.payload}
    return ServerSentEvent(event=event.topic, id=str(event.seq), data=data)


@router.get("/stream", response_class=EventSourceResponse)
async def stream(
    request: Request,
    context: CompanyContextDep,
    session: SessionDep,
    last_event_id: Annotated[
        int | None,
        Header(alias="Last-Event-ID", ge=0, description="Send what happened after this event. Omit to start from now."),
    ] = None,
) -> AsyncIterable[ServerSentEvent]:
    """What changes in the company, as it happens (server-sent events).

    An event names what changed: `{"type": "task.updated", "at": "…", "data": {"id": "…"}}`. Fetch the thing
    itself through its read endpoint. Events about a chat go to the chat's owner only.

    - `ready` follows the events that were missed: the stream is up to date from here on.
    - `reset` means the events after `Last-Event-ID` are no longer kept (they are kept for a day): load the
      company's data again.
    - The stream ends after a few minutes, when the server restarts and when the person leaves the company.
      Open it again with the `id` of the last event received and a fresh token.
    """
    settings: Settings = request.app.state.settings
    hub: Hub = request.app.state.hub
    reader = EventReader(request.app.state.db, context.company_id, context.user.id)
    # The request's own session did its work (who is asking, and are they a member). Give its connection
    # back now: this response stays open for minutes.
    await session.commit()
    await session.close()

    ends_at = time.monotonic() + settings.stream_max_seconds
    after, ready = last_event_id, False
    with hub.listen(context.company_id) as wake:
        while not hub.closing:
            wake.clear()  # before reading: an event numbered during the read wakes the stream again
            batch = await reader.read(after)
            if batch is None:
                return
            if batch.reset:
                yield ServerSentEvent(event="reset", id=str(batch.position), data={})
            for event in batch.events:
                yield _sse(event)
            after = batch.position
            if batch.more:
                continue
            if not ready:
                # Also moves the client's Last-Event-ID forward when nothing was missed.
                yield ServerSentEvent(event="ready", id=str(after), data={})
                ready = True
            try:
                await asyncio.wait_for(wake.wait(), max(ends_at - time.monotonic(), 0))
            except TimeoutError:
                return
