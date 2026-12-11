"""The worker process: ``python -m opsdesk_api.engine`` (``just worker``).

Runs the task workflows and their activities, and the dispatcher. Start as many as the load needs: Temporal
shares the work between them, and the dispatchers share the notes.
"""

import asyncio
import signal
from datetime import timedelta

import structlog
from temporalio.client import Client
from temporalio.worker import Worker

from opsdesk_api.core.config import Settings, get_settings
from opsdesk_api.core.db import Database
from opsdesk_api.core.logging import configure_logging
from opsdesk_api.modules.files.janitor import FileJanitor
from opsdesk_api.modules.files.storage import Storage, storage_from
from opsdesk_api.modules.notifications.digest import Digests
from opsdesk_api.modules.notifications.mail import mailer_from
from opsdesk_api.modules.notifications.postman import Postman
from opsdesk_api.runtime.agent import AgentRuntime
from opsdesk_api.runtime.connectors import Hands

from .activities import Activities
from .dispatcher import Dispatcher
from .executors import executors_with
from .watcher import Watcher
from .workflow import TaskRun

log = structlog.get_logger("opsdesk.engine")


async def connect(settings: Settings) -> Client:
    key = settings.temporal_api_key.get_secret_value() if settings.temporal_api_key else None
    return await Client.connect(
        settings.temporal_address, namespace=settings.temporal_namespace, api_key=key, tls=key is not None
    )


def build(
    settings: Settings, db: Database, client: Client, runtime: AgentRuntime, storage: Storage, hands: Hands
) -> tuple[Worker, Dispatcher]:
    activities = Activities(db, executors_with(runtime, mail_ready=settings.mail_ready), pace=settings.step_seconds)
    worker = Worker(
        client,
        task_queue=settings.temporal_task_queue,
        workflows=[TaskRun],
        activities=activities.all,  # type: ignore[arg-type]
        # A step at work reports in every two seconds; pass each report on within five, so a cancelled
        # task's step hears of it that soon. (The default holds reports back for up to thirty.)
        default_heartbeat_throttle_interval=timedelta(seconds=5),
        max_heartbeat_throttle_interval=timedelta(seconds=5),
    )
    dispatcher = Dispatcher(
        db,
        settings.listen_database_url,
        client,
        task_queue=settings.temporal_task_queue,
        sweep_seconds=settings.engine_sweep_seconds,
        clock_seconds=settings.engine_clock_seconds,
        # The worker also takes files out of storage that are no longer kept.
        janitor=FileJanitor(db, storage),
        tidy_seconds=settings.files_tidy_seconds,
        # And it looks into the connected accounts: mail that arrived starts the workflows that wait for it.
        watcher=Watcher(db, hands),
        watch_seconds=settings.engine_watch_seconds,
        # And it notices an office computer that has gone quiet.
        office=hands.office,
        # And it is the postman: the emails that notifications owe, and each company's summary of the day.
        # Without a mail server the postman still runs, and closes what waits with the reason.
        postman=Postman(
            db, mailer_from(settings), web_url=settings.web_url, gap_seconds=settings.notify_email_gap_seconds
        ),
        post_seconds=settings.notify_send_seconds,
        digests=Digests(db, hour=settings.digest_hour),
        digest_seconds=settings.digest_check_seconds,
    )
    return worker, dispatcher


async def main() -> None:
    settings = get_settings()
    configure_logging(settings)
    db = Database(
        settings.database_url.get_secret_value(),
        pool_size=settings.database_pool_size,
        max_overflow=settings.database_max_overflow,
    )
    try:
        client = await connect(settings)
    except RuntimeError as error:
        log.error("engine_cannot_reach_temporal", address=settings.temporal_address, error=str(error))
        raise SystemExit(
            f"Cannot reach Temporal at {settings.temporal_address}. Start it with `just temporal`, then try again."
        ) from None
    storage = storage_from(settings)
    hands = Hands.of(db, settings, storage)
    runtime = AgentRuntime(db, settings, storage=storage, hands=hands)
    worker, dispatcher = build(settings, db, client, runtime, storage, hands)

    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for number in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(number, stop.set)

    log.info("engine_started", temporal=settings.temporal_address, task_queue=settings.temporal_task_queue)
    try:
        async with worker:  # on the way out it lets the steps that are at work finish
            dispatching = asyncio.create_task(dispatcher.run(), name="engine-dispatcher")
            await stop.wait()
            dispatching.cancel()
            await asyncio.gather(dispatching, return_exceptions=True)
    finally:
        for number in (signal.SIGINT, signal.SIGTERM):
            loop.remove_signal_handler(number)
        await runtime.close()
        await hands.close()
        await db.dispose()
    log.info("engine_stopped")


if __name__ == "__main__":
    asyncio.run(main())
