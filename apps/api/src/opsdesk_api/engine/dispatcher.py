"""From the database to Temporal, and the engine's clock.

::

    request tx: change + task_signals row ── commit ──▶ NOTIFY opsdesk_engine      (trigger, migration 0006)
    Dispatcher: claim the notes ──▶ Temporal: start the task's workflow, or wake the one that runs
                                ──▶ delete the notes

The API never calls Temporal. It writes a note in the transaction of the change, so a change and its note
are saved together or not at all, and a request neither waits for Temporal nor fails when it is down: the
notes wait in the table. A note is delivered at least once, and the workflow reads the task itself, so
twice does no harm.

The same loop is the engine's clock (repeating tasks that are due become tasks, and so does mail that
arrived in a connected mailbox: ``watcher``), its postman (the emails that notifications owe go out, and
each company's summary of the day is made) and its heartbeat (the API tells people when no worker is
running).
"""

import asyncio
import contextlib
import time
from uuid import UUID

import asyncpg
import sqlalchemy as sa
import structlog
from temporalio.client import Client
from temporalio.service import RPCError, RPCStatusCode

from opsdesk_api.core.db import Database, set_rls_context
from opsdesk_api.modules.devices.service import Office
from opsdesk_api.modules.files.janitor import FileJanitor
from opsdesk_api.modules.identity.context import EngineContext
from opsdesk_api.modules.notifications.digest import Digests
from opsdesk_api.modules.notifications.postman import Postman
from opsdesk_api.modules.tasks.enums import TERMINAL_STATUSES, TaskStatus
from opsdesk_api.modules.tasks.models import GoneTask
from opsdesk_api.modules.tasks.service import ScheduleService

from .messages import WAKE, WORKFLOW, Ref, workflow_id
from .watcher import Watcher

log = structlog.get_logger("opsdesk.engine")

ENGINE_CHANNEL = "opsdesk_engine"  # a transaction that left notes for the engine has committed
BATCH = 100
LISTENER_NAME = "opsdesk-engine"  # the dispatcher's connection in pg_stat_activity
FINISHED = frozenset(status.value for status in TERMINAL_STATUSES) - {TaskStatus.FAILED.value}


class Dispatcher:
    def __init__(
        self,
        db: Database,
        dsn: str,
        client: Client,
        *,
        task_queue: str,
        sweep_seconds: float = 5.0,
        clock_seconds: float = 20.0,
        janitor: FileJanitor | None = None,
        tidy_seconds: float = 900.0,
        watcher: Watcher | None = None,
        watch_seconds: float = 60.0,
        office: Office | None = None,
        postman: Postman | None = None,
        post_seconds: float = 10.0,
        digests: Digests | None = None,
        digest_seconds: float = 300.0,
    ) -> None:
        self.db = db
        self.dsn = dsn
        self.client = client
        self.task_queue = task_queue
        self.sweep_seconds = sweep_seconds
        self.clock_seconds = clock_seconds
        self.janitor = janitor
        self.tidy_seconds = tidy_seconds
        self.watcher = watcher
        self.watch_seconds = watch_seconds
        self.office = office
        self.postman = postman
        self.post_seconds = post_seconds
        self.digests = digests
        self.digest_seconds = digest_seconds
        self._kick = asyncio.Event()

    def _on_notify(self, *_: object) -> None:
        self._kick.set()

    async def run(self) -> None:
        """Until cancelled. Loses its database connection or Temporal: waits and goes on, nothing is lost."""
        delay = 1.0
        while True:
            try:
                connection = await asyncpg.connect(self.dsn, server_settings={"application_name": LISTENER_NAME})
            except (OSError, asyncpg.PostgresError, asyncpg.InterfaceError) as error:
                log.warning("engine_cannot_connect", error=str(error), retry_in=delay)
                await asyncio.sleep(delay)
                delay = min(delay * 2, 30.0)
                continue
            try:
                await connection.add_listener(ENGINE_CHANNEL, self._on_notify)
                self._kick.set()  # whatever was written while nobody listened
                delay = 1.0
                await self._work(connection)
            except (OSError, asyncpg.PostgresError, asyncpg.InterfaceError) as error:
                log.warning("engine_listener_disconnected", error=str(error))
                await asyncio.sleep(delay)
            finally:
                with contextlib.suppress(Exception):
                    await asyncio.shield(connection.close(timeout=2))

    async def _work(self, connection: asyncpg.Connection) -> None:
        next_clock = next_tidy = next_watch = next_post = next_digest = time.monotonic()
        while True:
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._kick.wait(), self.sweep_seconds)
            self._kick.clear()
            await connection.fetchval("SELECT 1")  # a dead connection ends this loop, and ``run`` reconnects
            try:
                while await self.deliver() == BATCH:
                    pass
                while await self.release() == BATCH:
                    pass
                if time.monotonic() >= next_clock:
                    await self.run_due()
                    if self.office is not None:
                        # An office computer that went quiet: its integrations say so.
                        await self.office.sweep()
                    next_clock = time.monotonic() + self.clock_seconds
                await self.beat()
                if self.watcher is not None and time.monotonic() >= next_watch:
                    # Counted from the start: a slow provider must not make the looks come one on another.
                    next_watch = time.monotonic() + self.watch_seconds
                    await self.watch()
                if self.digests is not None and time.monotonic() >= next_digest:
                    next_digest = time.monotonic() + self.digest_seconds
                    await self.summarise()
                if self.postman is not None and time.monotonic() >= next_post:
                    next_post = time.monotonic() + self.post_seconds
                    await self.post()
                if self.janitor is not None and time.monotonic() >= next_tidy:
                    next_tidy = time.monotonic() + self.tidy_seconds
                    await self.tidy()
            except RPCError as error:
                # Temporal is away. The notes stay where they are; the next round tries again.
                log.warning("engine_temporal_unreachable", error=str(error))
            except sa.exc.DBAPIError as error:
                log.warning("engine_database_error", error=str(error))

    async def deliver(self) -> int:
        """Pass the waiting notes on to Temporal. Returns how many notes were cleared."""
        async with self.db.session() as session:
            rows = (await session.execute(sa.text("SELECT * FROM claim_task_signals(:batch)"), {"batch": BATCH})).all()
            if not rows:
                return 0
            tasks = {row.task_id: row for row in rows}  # several notes about one task are one wake
            for row in tasks.values():
                await self._wake(Ref(str(row.company_id), str(row.task_id)), row.status, row.ref)
            await session.execute(sa.text("SELECT delete_task_signals(:ids)"), {"ids": [row.id for row in rows]})
            return len(rows)

    async def release(self) -> int:
        """End the workflows of tasks that were deleted with their company: each is woken, finds its task
        gone and returns. Returns how many tasks were cleared."""
        async with self.db.session() as session:
            taken = sa.select(GoneTask.task_id).limit(BATCH).with_for_update(skip_locked=True)
            ids = list(await session.scalars(taken))
            for task_id in ids:
                try:
                    await self.client.get_workflow_handle(workflow_id(str(task_id))).signal(WAKE)
                except RPCError as error:
                    if error.status is not RPCStatusCode.NOT_FOUND:
                        raise
            if ids:
                await session.execute(sa.delete(GoneTask).where(GoneTask.task_id.in_(ids)))
            return len(ids)

    async def _wake(self, task: Ref, status: str, ref: str) -> None:
        if status in FINISHED:
            # Its workflow, if one still runs, must hear that the task is over. None is started for it.
            try:
                await self.client.get_workflow_handle(workflow_id(task.task_id)).signal(WAKE)
            except RPCError as error:
                if error.status is not RPCStatusCode.NOT_FOUND:
                    raise
            return
        # One call: wake the task's workflow, and start it first when none runs.
        await self.client.start_workflow(
            WORKFLOW,
            task,
            id=workflow_id(task.task_id),
            task_queue=self.task_queue,
            start_signal=WAKE,
            static_summary=ref,
        )

    async def run_due(self) -> int:
        """The clock: every repeating task whose time has come becomes a task. Returns how many were made."""
        async with self.db.session() as session:
            companies = (await session.scalars(sa.text("SELECT * FROM due_schedule_companies()"))).all()
        made = 0
        for company_id in companies:
            async with self.db.session() as session:
                await set_rls_context(session, user_id=None, user_email=None, company_id=UUID(str(company_id)))
                context = EngineContext(UUID(str(company_id)), "its schedule")
                made += len((await ScheduleService(session, context).run_due()).tasks)
        return made

    async def watch(self) -> int:
        """Look into the connected accounts for what arrived: new mail becomes tasks. A provider that does
        not answer is asked again at the next look."""
        assert self.watcher is not None
        try:
            return await self.watcher.watch()
        except sa.exc.DBAPIError:
            raise
        except Exception as error:
            log.warning("engine_watch_failed", error=str(error), kind=type(error).__name__)
            return 0

    async def post(self) -> int:
        """Send the emails that are due. A mail server that does not answer is tried again later, by the
        rows themselves: nothing else the dispatcher does waits for it."""
        assert self.postman is not None
        try:
            return await self.postman.send_due()
        except sa.exc.DBAPIError:
            raise
        except Exception as error:
            log.warning("engine_post_failed", error=str(error), kind=type(error).__name__)
            return 0

    async def summarise(self) -> int:
        """Make the day's summary for every company whose hour has come."""
        assert self.digests is not None
        try:
            return await self.digests.run()
        except sa.exc.DBAPIError:
            raise
        except Exception as error:
            log.warning("engine_digest_failed", error=str(error), kind=type(error).__name__)
            return 0

    async def tidy(self) -> int:
        """Take the files out of storage that are no longer kept. Storage that does not answer is tried
        again at the next round: nothing else the dispatcher does waits for it."""
        assert self.janitor is not None
        try:
            return await self.janitor.tidy()
        except sa.exc.DBAPIError:
            raise
        except Exception as error:
            log.warning("engine_file_tidy_failed", error=str(error), kind=type(error).__name__)
            return 0

    async def beat(self) -> None:
        async with self.db.session() as session:
            await session.execute(sa.text("UPDATE engine_status SET seen_at = now() WHERE id = 1"))
