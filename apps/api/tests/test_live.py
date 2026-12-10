"""Live updates: numbering committed events, the relay, and the stream members read."""

import asyncio
import json
import signal
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
import sqlalchemy as sa
from fastapi import FastAPI

from opsdesk_api.core.config import Settings
from opsdesk_api.core.db import Database, set_rls_context
from opsdesk_api.models import Company, User
from opsdesk_api.modules.identity.enums import Role
from opsdesk_api.modules.system.live import (
    BATCH,
    RELAY_NAME,
    Batch,
    EventReader,
    Hub,
    Relay,
    closing_on_exit_signals,
    follow,
)
from opsdesk_api.modules.system.models import OutboxEvent, OutboxPosition
from opsdesk_api.modules.system.outbox import emit

from .conftest import Member, add_member
from .factories import make_company

pytestmark = pytest.mark.usefixtures("clean_database")


async def publish(db: Database) -> int:
    async with db.session() as session:
        count: int = (await session.scalars(sa.text("SELECT publish_outbox()"))).one()
        return count


async def position(db: Database) -> OutboxPosition:
    """Where the numbering stands, after numbering whatever is committed."""
    await publish(db)
    async with db.session() as session:
        return await session.get_one(OutboxPosition, 1)


async def numbered(db: Database, after: int) -> list[tuple[int, str]]:
    async with db.session() as session:
        rows = await session.execute(
            sa.select(OutboxEvent.seq, OutboxEvent.topic).where(OutboxEvent.seq > after).order_by(OutboxEvent.seq)
        )
        return [(seq or 0, topic) for seq, topic in rows]


async def user_id(db: Database, email: str) -> UUID:
    async with db.session() as session:
        return (await session.scalars(sa.select(User.id).where(User.email == email))).one()


async def until(condition: Any, seconds: float = 3.0) -> None:
    async with asyncio.timeout(seconds):
        while not condition():  # noqa: ASYNC110 (a short wait for another task; nothing to await instead)
            await asyncio.sleep(0.01)


@pytest.fixture
async def company(admin_db: Database, migrated: None) -> Company:
    async with admin_db.session() as session:
        return await make_company(session)


@pytest.fixture
async def relay(app: FastAPI, settings: Settings) -> AsyncIterator[Relay]:
    """The relay the API starts with, running for this test. Tests without it number events themselves."""
    relay = Relay(settings.listen_database_url, app.state.hub, sweep_seconds=30)
    relay.start()
    await until(lambda: relay.connected)
    yield relay
    await relay.stop()


# Numbering


async def test_events_are_numbered_in_the_order_they_became_visible(admin_db: Database, company: Company) -> None:
    start = (await position(admin_db)).last_seq
    slow, fast = admin_db.sessionmaker(), admin_db.sessionmaker()
    try:
        # The slow transaction writes first and commits last.
        emit(slow, company.id, "task.created", id="slow")
        await slow.flush()
        emit(fast, company.id, "task.updated", id="fast")
        await fast.commit()

        assert await publish(admin_db) == 1
        assert await numbered(admin_db, start) == [(start + 1, "task.updated")]

        await slow.commit()
        assert await publish(admin_db) == 1
        # A reader that had already seen start + 1 finds the late event after it, not before.
        assert await numbered(admin_db, start) == [(start + 1, "task.updated"), (start + 2, "task.created")]
    finally:
        await slow.close()
        await fast.close()

    assert await publish(admin_db) == 0
    assert (await position(admin_db)).last_seq == start + 2


async def test_events_of_one_transaction_keep_their_order(admin_db: Database, company: Company) -> None:
    start = (await position(admin_db)).last_seq
    async with admin_db.session() as session:
        for topic in ("task.updated", "approval.decided", "activity.created"):
            emit(session, company.id, topic)
            await session.flush()

    await publish(admin_db)

    assert [topic for _, topic in await numbered(admin_db, start)] == [
        "task.updated",
        "approval.decided",
        "activity.created",
    ]


async def test_many_callers_at_once_give_every_event_one_number(admin_db: Database, company: Company) -> None:
    start = (await position(admin_db)).last_seq

    async def write(n: int) -> None:
        async with admin_db.session() as session:
            emit(session, company.id, "task.updated", id=str(n))
        await publish(admin_db)

    await asyncio.gather(*(write(n) for n in range(12)))

    assert [seq for seq, _ in await numbered(admin_db, start)] == list(range(start + 1, start + 13))
    assert (await position(admin_db)).last_seq == start + 12


async def test_a_commit_and_a_numbering_each_send_a_notification(
    admin_db: Database, company: Company, settings: Settings
) -> None:
    import asyncpg

    heard: list[tuple[str, str]] = []
    listener = await asyncpg.connect(settings.listen_database_url)
    try:
        for channel in ("opsdesk_outbox", "opsdesk_events"):
            await listener.add_listener(channel, lambda _c, _p, channel, payload: heard.append((channel, payload)))

        async with admin_db.session() as session:
            emit(session, company.id, "task.updated")
            emit(session, company.id, "activity.created")
            await session.flush()
            await asyncio.sleep(0.05)
            assert heard == []  # nothing before the commit
        await until(lambda: heard == [("opsdesk_outbox", "")])  # once, for both rows

        await publish(admin_db)
        await until(lambda: len(heard) == 2)
        assert heard[1] == ("opsdesk_events", str(company.id))
    finally:
        await listener.close()


async def test_the_api_role_may_number_events_but_not_touch_the_position(
    app: FastAPI, company: Company, admin_db: Database
) -> None:
    db: Database = app.state.db
    async with admin_db.session() as session:
        emit(session, company.id, "task.updated")
    before = (await position(admin_db)).last_seq
    async with admin_db.session() as session:
        emit(session, company.id, "task.updated")

    async with db.session() as session:
        assert await session.scalar(sa.text("SELECT publish_outbox()")) == 1
        assert (await session.get_one(OutboxPosition, 1)).last_seq == before + 1
        # Row-level security still hides other companies' events from the role itself.
        assert (await session.scalars(sa.select(OutboxEvent))).all() == []

    with pytest.raises(sa.exc.ProgrammingError, match="permission denied"):
        async with db.session() as session:
            await session.execute(sa.update(OutboxPosition).values(last_seq=0))


async def test_old_events_are_deleted_and_the_position_remembers_up_to_where(
    admin_db: Database, company: Company
) -> None:
    async with admin_db.session() as session:
        for _ in range(3):
            emit(session, company.id, "task.updated")
    last = (await position(admin_db)).last_seq
    async with admin_db.session() as session:
        await session.execute(
            sa.update(OutboxEvent)
            .where(OutboxEvent.seq < last)
            .values(published_at=sa.func.now() - timedelta(hours=25))
        )
        emit(session, company.id, "task.created")  # not numbered yet: never deleted

    async with admin_db.session() as session:
        assert await session.scalar(sa.text("SELECT trim_outbox(interval '24 hours')")) == 2
        assert await session.scalar(sa.text("SELECT trim_outbox(interval '24 hours')")) == 0
        assert (await session.get_one(OutboxPosition, 1)).trimmed_seq == last - 1
        left = (await session.scalars(sa.select(OutboxEvent.topic).order_by(OutboxEvent.created_at))).all()
    assert left == ["task.updated", "task.created"]


# Reading


@pytest.fixture
async def reader(app: FastAPI, demo: Member, admin_db: Database) -> EventReader:
    return EventReader(app.state.db, demo.company_id, await user_id(admin_db, "asha@example.com"))


async def read(reader: EventReader, after: int | None) -> Batch:
    batch = await reader.read(after)
    assert batch is not None, "the reader is no longer a member"
    return batch


async def test_a_reader_gets_its_company_and_its_own_private_events(
    reader: EventReader, demo: Member, company: Company, admin_db: Database
) -> None:
    start = (await position(admin_db)).last_seq
    someone_else = (await add_member(admin_db, demo.company_id, "omar@example.com", Role.OPERATOR)).id
    async with admin_db.session() as session:
        emit(session, demo.company_id, "task.updated", id="for everyone")
        emit(session, demo.company_id, "chat.message", only_user=reader.user_id, id="mine")
        emit(session, demo.company_id, "chat.message", only_user=someone_else, id="not mine")
        emit(session, company.id, "task.updated", id="another company")
    await publish(admin_db)

    batch = await read(reader, start)

    assert sorted(event.payload["id"] for event in batch.events) == ["for everyone", "mine"]
    assert (batch.position, batch.reset, batch.more) == (start + 4, False, False)
    # Nothing new: the position still moves on, past events that were not for this reader.
    again = await read(reader, batch.position)
    assert (list(again.events), again.position) == ([], start + 4)


async def test_a_new_stream_starts_from_now(reader: EventReader, demo: Member, admin_db: Database) -> None:
    async with admin_db.session() as session:
        emit(session, demo.company_id, "task.updated")
    last = (await position(admin_db)).last_seq

    batch = await read(reader, None)

    assert (list(batch.events), batch.position, batch.reset) == ([], last, False)


async def test_a_long_backlog_comes_in_batches(reader: EventReader, demo: Member, admin_db: Database) -> None:
    start = (await position(admin_db)).last_seq
    async with admin_db.session() as session:
        for _ in range(BATCH + 3):
            emit(session, demo.company_id, "task.updated")
    await publish(admin_db)

    first = await read(reader, start)
    assert (len(first.events), first.position, first.more) == (BATCH, start + BATCH, True)
    rest = await read(reader, first.position)
    assert (len(rest.events), rest.position, rest.more) == (3, start + BATCH + 3, False)


async def test_a_reader_that_fell_too_far_behind_is_told_to_start_over(
    reader: EventReader, demo: Member, admin_db: Database
) -> None:
    async with admin_db.session() as session:
        for _ in range(3):
            emit(session, demo.company_id, "task.updated")
    last = (await position(admin_db)).last_seq
    async with admin_db.session() as session:
        await session.execute(sa.update(OutboxEvent).values(published_at=sa.func.now() - timedelta(hours=25)))
        await session.execute(sa.text("SELECT trim_outbox(interval '24 hours')"))

    behind = await read(reader, last - 2)
    assert (list(behind.events), behind.position, behind.reset) == ([], last, True)
    # Exactly at the last deleted event nothing was missed.
    level = await read(reader, last)
    assert level.reset is False
    # A number this database never gave: the client was talking to another database.
    ahead = await read(reader, last + 1000)
    assert ahead.reset is True


async def test_a_reader_ends_when_the_person_is_no_longer_a_member(reader: EventReader, admin_db: Database) -> None:
    async with admin_db.session() as session:
        await session.execute(sa.text("DELETE FROM memberships WHERE user_id = :id"), {"id": reader.user_id})

    assert await reader.read(None) is None


# The hub and the relay


async def test_the_hub_wakes_the_streams_of_one_company_or_of_all() -> None:
    hub, a, b = Hub(), uuid4(), uuid4()
    with hub.listen(a) as first, hub.listen(a) as second, hub.listen(b) as other:
        assert hub.open_streams == 3
        hub.wake(a)
        assert (first.is_set(), second.is_set(), other.is_set()) == (True, True, False)
        hub.wake()
        assert other.is_set()
        hub.wake(uuid4())  # nobody listens: nothing happens
    assert hub.open_streams == 0


async def test_the_relay_numbers_a_committed_event_and_wakes_its_company(
    relay: Relay, app: FastAPI, company: Company, admin_db: Database
) -> None:
    hub: Hub = app.state.hub
    start = (await position(admin_db)).last_seq
    with hub.listen(company.id) as wake, hub.listen(uuid4()) as other:
        await until(lambda: relay.connected)
        wake.clear()
        other.clear()
        async with admin_db.session() as session:
            emit(session, company.id, "task.updated")

        await asyncio.wait_for(wake.wait(), 3)

        assert not other.is_set()
    assert await numbered(admin_db, start) == [(start + 1, "task.updated")]


async def test_the_relay_comes_back_after_losing_its_connection(
    relay: Relay, app: FastAPI, company: Company, admin_db: Database
) -> None:
    hub: Hub = app.state.hub
    with hub.listen(company.id) as wake:
        wake.clear()
        async with admin_db.session() as session:
            killed = await session.scalars(
                sa.text(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                    "WHERE application_name = :name AND datname = current_database()"
                ),
                {"name": RELAY_NAME},
            )
            assert list(killed) == [True]
            # Written while nobody listens.
            emit(session, company.id, "task.updated")
        start = (await position(admin_db)).last_seq
        relay._kick.set()  # the relay notices on its next look (every few seconds in production)

        await until(lambda: not relay.connected)
        await until(lambda: relay.connected, seconds=5)
        # Reconnecting wakes every stream: whatever was missed is read from the table.
        await asyncio.wait_for(wake.wait(), 3)

        wake.clear()
        async with admin_db.session() as session:
            emit(session, company.id, "task.created")
        await asyncio.wait_for(wake.wait(), 3)
    assert await numbered(admin_db, start) == [(start + 1, "task.created")]


async def test_the_relay_deletes_old_events_when_it_starts(
    app: FastAPI, settings: Settings, company: Company, admin_db: Database
) -> None:
    async with admin_db.session() as session:
        emit(session, company.id, "task.updated")
    await publish(admin_db)
    async with admin_db.session() as session:
        await session.execute(sa.update(OutboxEvent).values(published_at=sa.func.now() - timedelta(hours=2)))

    relay = Relay(settings.listen_database_url, app.state.hub, keep=timedelta(hours=1))
    relay.start()
    try:

        async def left() -> int:
            async with admin_db.session() as session:
                return (await session.scalars(sa.select(sa.func.count()).select_from(OutboxEvent))).one()

        async with asyncio.timeout(3):
            while await left():  # noqa: ASYNC110
                await asyncio.sleep(0.02)
    finally:
        await relay.stop()


async def test_the_relay_keeps_trying_when_the_database_is_not_there(app: FastAPI) -> None:
    relay = Relay("postgresql://nobody@127.0.0.1:1/nothing", app.state.hub)
    relay.start()
    await asyncio.sleep(0.1)
    assert relay.connected is False
    await relay.stop()
    await relay.stop()  # stopping twice is fine


async def test_streams_end_when_the_process_is_told_to_stop() -> None:
    hub, calls = Hub(), []
    before = signal.signal(signal.SIGTERM, lambda signum, _frame: calls.append(signum))  # stands in for the server's
    try:
        with hub.listen(uuid4()) as wake, closing_on_exit_signals(hub):
            signal.raise_signal(signal.SIGTERM)
            await asyncio.wait_for(wake.wait(), 1)
            assert hub.closing is True
            assert calls == [signal.SIGTERM]  # the server's own handler still ran
        # Leaving puts the earlier handler back.
        signal.raise_signal(signal.SIGTERM)
        assert calls == [signal.SIGTERM, signal.SIGTERM]
    finally:
        signal.signal(signal.SIGTERM, before)


async def test_app_startup_runs_the_relay_and_shutdown_stops_it(app: FastAPI) -> None:
    async with app.router.lifespan_context(app):
        await until(lambda: app.state.relay.connected)
        assert signal.getsignal(signal.SIGTERM) is not signal.SIG_DFL
    assert app.state.relay.connected is False


@pytest.mark.usefixtures("short_streams")
async def test_a_stream_ends_at_once_when_the_hub_closes(demo: Member, app: FastAPI) -> None:
    app.state.settings = app.state.settings.model_copy(update={"stream_max_seconds": 30})

    async def stop() -> None:
        await until(lambda: app.state.hub.open_streams == 1)
        app.state.hub.close()

    events, _ = await asyncio.wait_for(asyncio.gather(listen(demo), stop()), 5)

    assert kinds(events) == ["ready"]
    # A stream opened while the process stops ends without sending anything.
    assert await listen(demo) == []


# The stream, over HTTP


def parse(body: str) -> list[tuple[str, str | None, Any]]:
    """The events of a server-sent event stream: (event, id, data)."""
    events = []
    for block in body.replace("\r\n", "\n").strip().split("\n\n"):
        fields: dict[str, str] = {}
        for line in block.split("\n"):
            if line and not line.startswith(":"):
                name, _, value = line.partition(": ")
                fields[name] = value
        if fields:
            events.append((fields.get("event", "message"), fields.get("id"), json.loads(fields.get("data", "null"))))
    return events


@pytest.mark.usefixtures("short_streams")
async def test_a_quiet_stream_sends_pings(demo: Member, app: FastAPI) -> None:
    app.state.settings = app.state.settings.model_copy(update={"stream_ping_seconds": 0.1})

    response = await demo.client.get("/api/v1/stream", headers=demo.headers)

    assert response.headers["x-accel-buffering"] == "no"
    assert response.text.count(": ping\n\n") >= 3
    # A ping is a comment, not an event.
    assert kinds(parse(response.text)) == ["ready"]


async def test_a_stream_whose_browser_left_is_taken_off_the_hub(reader: EventReader, app: FastAPI) -> None:
    hub: Hub = app.state.hub
    received: list[bytes] = []

    async def browser() -> None:
        async for chunk in follow(hub, reader, None, max_seconds=30, ping_seconds=30):
            received.append(chunk)

    open_stream = asyncio.create_task(browser())
    await until(lambda: len(received) == 1)
    assert hub.open_streams == 1

    open_stream.cancel()  # what the server does to a response when its client disconnects
    with pytest.raises(asyncio.CancelledError):
        await open_stream

    assert hub.open_streams == 0
    assert kinds(parse(received[0].decode())) == ["ready"]


async def test_a_read_is_finished_when_the_browser_leaves_in_the_middle_of_it(
    reader: EventReader, app: FastAPI
) -> None:
    started, finish = asyncio.Event(), asyncio.Event()
    finished = False

    class SlowReader(EventReader):
        async def read(self, after: int | None) -> Batch | None:
            nonlocal finished
            started.set()
            await finish.wait()
            batch = await super().read(after)
            finished = True
            return batch

    slow = SlowReader(reader.db, reader.company_id, reader.user_id)

    async def browser() -> None:
        async for _ in follow(app.state.hub, slow, None, max_seconds=30, ping_seconds=30):
            pass

    open_stream = asyncio.create_task(browser())
    await started.wait()
    open_stream.cancel()
    with pytest.raises(asyncio.CancelledError):
        await open_stream
    assert app.state.hub.open_streams == 0

    finish.set()
    await until(lambda: finished)
    # Its connection went back to the pool.
    await until(lambda: app.state.db.engine.pool.checkedout() == 0)


@pytest.fixture
def short_streams(app: FastAPI, settings: Settings) -> None:
    """The test client hands a response over when it is complete, so streams here end after a moment."""
    app.state.settings = settings.model_copy(update={"stream_max_seconds": 0.6})


async def listen(member: Member, after: int | None = None, expect: int = 200) -> list[tuple[str, str | None, Any]]:
    headers = member.headers | ({"Last-Event-ID": str(after)} if after is not None else {})
    response = await member.client.get("/api/v1/stream", headers=headers)
    assert response.status_code == expect, response.text
    if expect != 200:
        return []
    assert response.headers["content-type"].startswith("text/event-stream")
    assert response.headers["cache-control"] == "no-cache"
    return parse(response.text)


def kinds(events: list[tuple[str, str | None, Any]]) -> list[str]:
    return [event for event, _, _ in events]


async def waiting_approval(member: Member) -> dict[str, Any]:
    page = await member.get("/approvals", status="pending")
    return next(a for a in page["items"] if a["taskId"])


@pytest.mark.usefixtures("short_streams")
async def test_a_stream_sends_what_was_missed_then_says_it_is_up_to_date(demo: Member, admin_db: Database) -> None:
    start = (await demo.get("/stream/position"))["position"]
    approval = await waiting_approval(demo)
    await demo.post(f"/approvals/{approval['id']}/decision", {"decision": "approved"})
    await publish(admin_db)

    events = await listen(demo, after=start)

    assert kinds(events) == ["approval.decided", "activity.created", "task.updated", "ready"]
    assert [int(number or 0) for _, number, _ in events] == [start + 1, start + 2, start + 3, start + 3]
    decided, line, task, _ = (data for _, _, data in events)
    assert decided["type"] == "approval.decided"
    assert decided["data"]["id"] == approval["id"]
    assert decided["data"]["taskId"] == task["data"]["id"] == approval["taskId"]
    assert decided["at"].endswith("Z")
    # The activity line comes whole, as the feed's read endpoint gives it.
    assert line["data"]["activity"] == (await demo.get("/activity"))["items"][0]


@pytest.mark.usefixtures("short_streams")
async def test_a_stream_without_a_starting_point_begins_now(demo: Member, admin_db: Database) -> None:
    approval = await waiting_approval(demo)
    await demo.post(f"/approvals/{approval['id']}/decision", {"decision": "approved"})
    last = (await position(admin_db)).last_seq

    assert await listen(demo) == [("ready", str(last), {})]
    assert (await demo.get("/stream/position"))["position"] == last


@pytest.mark.usefixtures("short_streams", "relay")
async def test_a_change_reaches_an_open_stream_and_only_its_own_company(
    demo: Member, acme: Member, app: FastAPI
) -> None:
    hub: Hub = app.state.hub
    approval = await waiting_approval(demo)

    async def act() -> None:
        await until(lambda: hub.open_streams == 2)
        # Once they have read where they start, open streams hold no database connection.
        await until(lambda: app.state.db.engine.pool.checkedout() == 0)
        await demo.post(f"/approvals/{approval['id']}/decision", {"decision": "rejected"})

    mine, theirs, _ = await asyncio.gather(listen(demo), listen(acme), act())

    assert kinds(mine) == ["ready", "approval.decided", "activity.created", "task.updated"]
    assert kinds(theirs) == ["ready"]
    assert hub.open_streams == 0


@pytest.mark.usefixtures("short_streams", "relay")
async def test_a_chat_reaches_only_the_person_it_belongs_to(demo: Member, admin_db: Database, app: FastAPI) -> None:
    await add_member(admin_db, demo.company_id, "omar@example.com", Role.OPERATOR)
    omar = demo.as_("omar")
    agent = (await demo.get("/agents"))[0]

    async def act() -> dict[str, Any]:
        await until(lambda: app.state.hub.open_streams == 2)
        sent: dict[str, Any] = await demo.post(
            "/chats", {"text": "Chase the overdue invoices", "agentIds": [agent["id"]]}, expect=201
        )
        return sent

    mine, his, sent = await asyncio.gather(listen(demo), listen(omar), act())

    # The chat is Asha's: her message, and the agent's answer when it ends (here it fails: no provider is set up).
    assert kinds(his) == ["ready"]
    assert kinds(mine)[:2] == ["ready", "chat.message"]
    assert set(kinds(mine)[2:]) <= {"chat.message"}
    assert mine[-1][2]["data"]["id"] == sent["chat"]["id"]
    await app.state.replies.settled()

    async def delete() -> None:
        await until(lambda: app.state.hub.open_streams == 2)
        await demo.delete(f"/chats/{sent['chat']['id']}")

    mine, his, _ = await asyncio.gather(listen(demo), listen(omar), delete())
    assert (kinds(mine), kinds(his)) == (["ready", "chat.deleted"], ["ready"])


@pytest.mark.usefixtures("short_streams", "relay")
async def test_a_stream_ends_when_its_reader_is_removed_from_the_company(
    demo: Member, admin_db: Database, app: FastAPI
) -> None:
    omar_id = (await add_member(admin_db, demo.company_id, "omar@example.com", Role.OPERATOR)).id
    app.state.settings = app.state.settings.model_copy(update={"stream_max_seconds": 30})

    async def act() -> None:
        await until(lambda: app.state.hub.open_streams == 1)
        await demo.delete(f"/members/{omar_id}")

    events, _ = await asyncio.wait_for(asyncio.gather(listen(demo.as_("omar")), act()), 5)

    assert kinds(events) == ["ready"]  # ended at once, without the events of a company he has left


@pytest.mark.usefixtures("short_streams")
async def test_a_stream_too_far_behind_is_reset(demo: Member, admin_db: Database) -> None:
    last = (await position(admin_db)).last_seq

    assert await listen(demo, after=last + 50) == [("reset", str(last), {}), ("ready", str(last), {})]


async def test_a_stream_needs_a_member_of_the_company(demo: Member, acme: Member, client: Any) -> None:
    outsider = Member(demo.client, demo.signer, demo.company_id, who="zoya")
    await listen(outsider, expect=403)
    assert (await client.get("/api/v1/stream")).status_code == 401
    assert (await client.get("/api/v1/stream", headers=demo.headers | {"Last-Event-ID": "soon"})).status_code == 422
    await outsider.get("/stream/position", expect=403)


# Every action names what it changed


async def topics_of(db: Database, after: int) -> list[str]:
    await publish(db)
    return [topic for _, topic in await numbered(db, after)]


async def test_actions_name_every_thing_they_change(
    demo: Member, admin_db: Database, run_due: Callable[[], Awaitable[int]]
) -> None:
    async def start() -> int:
        return (await position(admin_db)).last_seq

    # Cancelling a task that waits for approval also closes its request.
    approval = await waiting_approval(demo)
    at = await start()
    await demo.post(f"/tasks/{approval['taskId']}/actions", {"action": "cancel"})
    assert await topics_of(admin_db, at) == ["task.updated", "activity.created", "approval.decided"]

    # Running a repeating task makes a task and moves the schedule on.
    agent = (await demo.get("/agents"))[0]
    body = {"title": "Send the cash report", "agentId": agent["id"], "repeat": {"every": "day", "time": "09:00"}}
    schedule = (await demo.post("/schedules", body, expect=201))["schedules"][0]
    at = await start()
    await demo.post(f"/schedules/{schedule['id']}/run")
    assert await topics_of(admin_db, at) == ["task.created", "activity.created", "schedule.updated"]

    async with admin_db.session() as session:
        await session.execute(sa.text("UPDATE schedules SET next_run_at = now() - interval '1 minute'"))
    at = await start()
    await run_due()
    assert await topics_of(admin_db, at) == ["schedule.updated", "task.created", "activity.created"]


async def test_team_changes_are_told_to_the_company(demo: Member, admin_db: Database, client: Any, signer: Any) -> None:
    at = (await position(admin_db)).last_seq
    invitation = await demo.post("/invitations", {"email": "nila@example.com", "role": "operator"}, expect=201)
    await demo.delete(f"/invitations/{invitation['id']}")
    await demo.post("/invitations", {"email": "omar@example.com", "role": "operator"}, expect=201)
    # Omar signs in for the first time: the invitation makes him a member.
    assert (await client.get("/api/v1/me", headers=signer.headers("user_omar"))).status_code == 200

    assert await topics_of(admin_db, at) == [
        "invitation.created",
        "activity.created",
        "invitation.revoked",
        "invitation.created",
        "activity.created",
        "member.joined",
    ]
    async with admin_db.session() as session:
        await set_rls_context(session, company_id=demo.company_id)
        joined = (await session.scalars(sa.select(OutboxEvent).where(OutboxEvent.topic == "member.joined"))).one()
    assert joined.payload["id"] == str(await user_id(admin_db, "omar@example.com"))


# The reads a client needs to follow an event


async def test_one_approval_and_the_approvals_of_one_task_can_be_read(demo: Member, acme: Member) -> None:
    approval = await waiting_approval(demo)

    assert await demo.get(f"/approvals/{approval['id']}") == approval
    assert (await demo.get("/approvals", taskId=approval["taskId"]))["items"] == [approval]
    assert (await demo.get("/approvals", taskId=str(uuid4())))["items"] == []
    # Another company's request does not exist for this one.
    detail = (await acme.get(f"/approvals/{approval['id']}", expect=404))["detail"]
    assert detail == "This approval request does not exist."


async def test_the_task_summary_counts_by_agent_and_status(demo: Member, acme: Member) -> None:
    summary = (await demo.get("/tasks/summary"))["counts"]
    tasks = [task for page in await demo.all_pages("/tasks", limit=100) for task in page]

    assert sum(row["count"] for row in summary) == len(tasks)
    for row in summary:
        matching = [t for t in tasks if t["agentId"] == row["agentId"] and t["status"] == row["status"]]
        assert row["count"] == len(matching) > 0
    assert (await acme.get("/tasks/summary"))["counts"] == []
