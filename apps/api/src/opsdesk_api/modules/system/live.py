"""Live updates: from a committed change to every open stream of its company.

::

    request tx: change + outbox row ── commit ──▶ NOTIFY opsdesk_outbox       (trigger, migration 0005)
    Relay (every API process): publish_outbox() numbers the committed rows ──▶ NOTIFY opsdesk_events <company>
    Relay ──▶ Hub.wake(company) ──▶ each open stream reads "events after N" and sends them

PostgreSQL does the fan-out between API processes (``LISTEN/NOTIFY``), so there is nothing else to run.
A notification only says "look again": what is sent to people is always read from ``outbox_events``. A lost
notification therefore delays events, and never loses them: the relay also looks every few seconds, and
wakes every stream when it has had to reconnect.
"""

import asyncio
import contextlib
import json
import signal
import threading
import time
from collections.abc import AsyncIterator, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import timedelta
from types import FrameType
from typing import Any
from uuid import UUID

import asyncpg
import sqlalchemy as sa
import structlog

from opsdesk_api.core.db import Database, set_rls_context
from opsdesk_api.modules.identity.repository import UserRepository

from .models import OutboxEvent, OutboxPosition

log = structlog.get_logger("opsdesk.live")

OUTBOX_CHANNEL = "opsdesk_outbox"  # a transaction that wrote events has committed
EVENTS_CHANNEL = "opsdesk_events"  # a company has newly numbered events; the payload is its id
BATCH = 200
RELAY_NAME = "opsdesk-relay"  # the relay's connection in pg_stat_activity
TRIM_EVERY_SECONDS = 600.0


class Hub:
    """The open streams of this process, by company. ``wake`` tells them to read again."""

    def __init__(self) -> None:
        self._streams: dict[UUID, set[asyncio.Event]] = {}
        self.closing = False

    def close(self) -> None:
        """The process is stopping: every stream ends now. Their clients connect again, to another process."""
        self.closing = True
        self.wake()

    @contextlib.contextmanager
    def listen(self, company_id: UUID) -> Iterator[asyncio.Event]:
        wake = asyncio.Event()
        self._streams.setdefault(company_id, set()).add(wake)
        try:
            yield wake
        finally:
            streams = self._streams[company_id]
            streams.discard(wake)
            if not streams:
                del self._streams[company_id]

    def wake(self, company_id: UUID | None = None) -> None:
        """Wake one company's streams, or all of them (None)."""
        groups = self._streams.values() if company_id is None else [self._streams.get(company_id, set())]
        for streams in list(groups):
            for wake in streams:
                wake.set()

    @property
    def open_streams(self) -> int:
        return sum(len(streams) for streams in self._streams.values())


@contextlib.contextmanager
def closing_on_exit_signals(*hubs: Hub) -> Iterator[None]:
    """End every stream when the process is told to stop (Ctrl+C, a deploy, a reload in development).

    The server finishes open responses before it shuts down, and a stream is a response that does not finish
    by itself: without this, stopping the API hangs until every browser tab is closed. The handler that was
    installed before (the server's own) runs right after ours.
    """
    if threading.current_thread() is not threading.main_thread():  # signals can only be handled there
        yield
        return
    loop = asyncio.get_running_loop()
    previous: dict[int, Any] = {}

    def handle(signum: int, frame: FrameType | None) -> None:
        for hub in hubs:
            loop.call_soon_threadsafe(hub.close)
        before = previous[signum]
        if callable(before):
            before(signum, frame)
        elif before == signal.SIG_DFL:
            signal.signal(signum, signal.SIG_DFL)
            signal.raise_signal(signum)

    for stop in (signal.SIGINT, signal.SIGTERM):
        previous[stop] = signal.signal(stop, handle)
    try:
        yield
    finally:
        for number, before in previous.items():
            signal.signal(number, before)


class Relay:
    """Listens to PostgreSQL on a connection of its own, numbers committed events and wakes the hub.

    One runs in every API process. Several may call ``publish_outbox()`` at once: the function lets one in at
    a time, and the others find nothing left to do.
    """

    def __init__(
        self,
        dsn: str,
        hub: Hub,
        *,
        sweep_seconds: float = 5.0,
        keep: timedelta = timedelta(hours=24),
        also: Mapping[str, Hub] | None = None,
    ) -> None:
        self.dsn = dsn
        self.hub = hub
        # Other channels this process listens on, each with the hub whose waiters a notice wakes: the
        # payload is the id they wait under. (The office computers' polls: ``modules.devices``.)
        self.also = dict(also or {})
        self.sweep_seconds = sweep_seconds
        self.keep = keep
        self.connected = False
        self._kick = asyncio.Event()
        self._task: asyncio.Task[None] | None = None

    def start(self) -> None:
        self._task = asyncio.create_task(self._run(), name="live-relay")

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None

    def _on_outbox(self, *_: object) -> None:
        self._kick.set()

    def _on_events(self, _connection: object, _pid: int, _channel: str, payload: str) -> None:
        with contextlib.suppress(ValueError):  # not from publish_outbox(): anyone may NOTIFY
            self.hub.wake(UUID(payload))

    def _on_other(self, _connection: object, _pid: int, channel: str, payload: str) -> None:
        with contextlib.suppress(ValueError, KeyError):
            self.also[channel].wake(UUID(payload))

    async def _run(self) -> None:
        delay = 1.0
        while True:
            try:
                connection = await asyncpg.connect(self.dsn, server_settings={"application_name": RELAY_NAME})
            except (OSError, asyncpg.PostgresError, asyncpg.InterfaceError) as error:
                log.warning("live_relay_cannot_connect", error=str(error), retry_in=delay)
                await asyncio.sleep(delay)
                delay = min(delay * 2, 30.0)
                continue
            try:
                await connection.add_listener(EVENTS_CHANNEL, self._on_events)
                await connection.add_listener(OUTBOX_CHANNEL, self._on_outbox)
                for channel in self.also:
                    await connection.add_listener(channel, self._on_other)
                self.connected, delay = True, 1.0
                # Whatever happened while nobody listened: number it, and let every stream look.
                self._kick.set()
                self.hub.wake()
                for other in self.also.values():
                    other.wake()
                await self._work(connection)
            except (OSError, asyncpg.PostgresError, asyncpg.InterfaceError) as error:
                self.connected = False  # at once, not after the wait
                log.warning("live_relay_disconnected", error=str(error))
                await asyncio.sleep(delay)
            finally:
                self.connected = False
                with contextlib.suppress(Exception):
                    await asyncio.shield(connection.close(timeout=2))

    async def _work(self, connection: asyncpg.Connection) -> None:
        next_trim = time.monotonic()
        while True:
            # Woken by a commit; the timeout catches a notification that never arrived and tests the connection.
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._kick.wait(), self.sweep_seconds)
            self._kick.clear()
            await connection.fetchval("SELECT publish_outbox()")
            if time.monotonic() >= next_trim:
                removed = await connection.fetchval("SELECT trim_outbox($1)", self.keep)
                if removed:
                    log.info("live_events_trimmed", removed=removed)
                next_trim = time.monotonic() + TRIM_EVERY_SECONDS


@dataclass(frozen=True)
class Batch:
    events: Sequence[OutboxEvent]
    position: int
    """Everything up to this number has been read. The next read starts after it."""
    reset: bool = False
    """The events after the reader's number are gone. The client must load its data again."""
    more: bool = False


class EventReader:
    """Reads one person's events of one company, in short transactions of its own.

    A stream stays open for minutes and must not hold a database connection while it waits.
    """

    def __init__(self, db: Database, company_id: UUID, user_id: UUID) -> None:
        self.db = db
        self.company_id = company_id
        self.user_id = user_id

    async def read(self, after: int | None) -> Batch | None:
        """Events numbered after ``after``; none when ``after`` is None (a new stream starts from now).

        None when the person is no longer a member of the company: the stream ends.
        """
        async with self.db.session() as session:
            await set_rls_context(session, user_id=self.user_id, user_email=None, company_id=self.company_id)
            if await UserRepository(session).get_membership(self.user_id, self.company_id) is None:
                return None
            position = await session.get_one(OutboxPosition, 1)
            last = position.last_seq
            if after is None:
                return Batch((), last)
            if after < position.trimmed_seq or after > last:
                # Too old (events after it were deleted), or from another database (a restore).
                return Batch((), last, reset=True)
            # Up to `last` and no further: a number given after the position was read may not be visible
            # to this query in full, and the next read starts from `last`.
            events = (
                await session.scalars(
                    sa.select(OutboxEvent)
                    .where(
                        OutboxEvent.company_id == self.company_id,
                        OutboxEvent.seq > after,
                        OutboxEvent.seq <= last,
                        sa.or_(OutboxEvent.user_id.is_(None), OutboxEvent.user_id == self.user_id),
                    )
                    .order_by(OutboxEvent.seq)
                    .limit(BATCH + 1)
                )
            ).all()
            if len(events) > BATCH:
                events = events[:BATCH]
                return Batch(events, events[-1].seq or last, more=True)
            return Batch(events, last)


PING = b": ping\n\n"


def frame(event: str, number: int, data: dict[str, Any] | None = None) -> bytes:
    """One server-sent event. JSON has no line breaks, so the data is always a single line."""
    return f"event: {event}\nid: {number}\ndata: {json.dumps(data or {}, separators=(',', ':'))}\n\n".encode()


def event_frame(event: OutboxEvent) -> bytes:
    at = event.created_at.isoformat().replace("+00:00", "Z")  # as every other timestamp of the API
    return frame(event.topic, event.seq or 0, {"type": event.topic, "at": at, "data": event.payload})


async def follow(
    hub: Hub, reader: EventReader, after: int | None, *, max_seconds: float, ping_seconds: float
) -> AsyncIterator[bytes]:
    """The body of one stream: what was missed, ``ready``, then every event as it is numbered.

    Ends after ``max_seconds``, when the process stops and when the reader is no longer a member. When the
    browser goes away the server stops iterating, and the ``with`` below takes the stream off the hub.
    """
    ends_at = time.monotonic() + max_seconds
    ready = False
    with hub.listen(reader.company_id) as wake:
        while not hub.closing:
            wake.clear()  # before reading: an event numbered during the read wakes the stream again
            # Shielded: a browser that leaves during the read must not interrupt it halfway. The read is
            # short, and this way its connection goes back to the pool in order.
            batch = await asyncio.shield(reader.read(after))
            if batch is None:
                return
            if batch.reset:
                yield frame("reset", batch.position)
            for event in batch.events:
                yield event_frame(event)
            after = batch.position
            if batch.more:
                continue
            if not ready:
                # Also moves the client's Last-Event-ID forward when nothing was missed.
                yield frame("ready", after)
                ready = True
            while not wake.is_set():
                left = ends_at - time.monotonic()
                if left <= 0:
                    return
                try:
                    await asyncio.wait_for(wake.wait(), min(left, ping_seconds))
                except TimeoutError:
                    if time.monotonic() < ends_at:
                        yield PING
