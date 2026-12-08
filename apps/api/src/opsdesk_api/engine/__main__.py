"""The worker process: ``python -m opsdesk_api.engine`` (``just worker``).

Runs the task workflows and their activities, and the dispatcher. Start as many as the load needs: Temporal
shares the work between them, and the dispatchers share the notes.
"""

import asyncio
import signal

import structlog
from temporalio.client import Client
from temporalio.worker import Worker

from opsdesk_api.core.config import Settings, get_settings
from opsdesk_api.core.db import Database
from opsdesk_api.core.logging import configure_logging

from .activities import Activities
from .dispatcher import Dispatcher
from .workflow import TaskRun

log = structlog.get_logger("opsdesk.engine")


async def connect(settings: Settings) -> Client:
    key = settings.temporal_api_key.get_secret_value() if settings.temporal_api_key else None
    return await Client.connect(
        settings.temporal_address, namespace=settings.temporal_namespace, api_key=key, tls=key is not None
    )


def build(settings: Settings, db: Database, client: Client) -> tuple[Worker, Dispatcher]:
    activities = Activities(db, pace=settings.step_seconds)
    worker = Worker(
        client,
        task_queue=settings.temporal_task_queue,
        workflows=[TaskRun],
        activities=activities.all,  # type: ignore[arg-type]
    )
    dispatcher = Dispatcher(
        db,
        settings.listen_database_url,
        client,
        task_queue=settings.temporal_task_queue,
        sweep_seconds=settings.engine_sweep_seconds,
        clock_seconds=settings.engine_clock_seconds,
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
    worker, dispatcher = build(settings, db, client)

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
        await db.dispose()
    log.info("engine_stopped")


if __name__ == "__main__":
    asyncio.run(main())
