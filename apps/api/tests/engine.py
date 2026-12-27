"""A workflow engine for tests: Temporal's test server (which can skip time), a worker in this process and
the dispatcher, driven by hand so every test decides when things happen."""

import asyncio
from collections.abc import AsyncIterator, Callable, Mapping
from contextlib import asynccontextmanager
from datetime import timedelta
from typing import Any

import sqlalchemy as sa
from temporalio.client import WorkflowExecutionStatus
from temporalio.service import RPCError
from temporalio.testing import WorkflowEnvironment
from temporalio.worker import Worker

from opsdesk_api.core.config import Settings
from opsdesk_api.core.db import Database
from opsdesk_api.engine.activities import Activities
from opsdesk_api.engine.dispatcher import Dispatcher
from opsdesk_api.engine.executors import Executor, executors_with
from opsdesk_api.engine.messages import TASK_QUEUE, workflow_id
from opsdesk_api.engine.workflow import TaskRun
from opsdesk_api.modules.files.storage import Storage
from opsdesk_api.runtime.agent import AgentRuntime
from opsdesk_api.runtime.chat import ChatModel
from opsdesk_api.runtime.connectors import Hands

from .ai import Scripted, assistant, router_with
from .conftest import NO_KEYS, Member, with_keys


class Engine:
    def __init__(self, env: WorkflowEnvironment, db: Database, dsn: str, activities: Activities) -> None:
        self.env = env
        self.db = db
        self.activities = activities
        self.dispatcher = Dispatcher(db, dsn, env.client, task_queue=TASK_QUEUE, sweep_seconds=0.05, clock_seconds=0.05)

    async def task(
        self, member: Member, task_id: str, want: Callable[[dict[str, Any]], bool], **passing: float
    ) -> dict[str, Any]:
        """Deliver notes and read the task until it is as wanted. Fails with the task as it is after 10 seconds.

        ``passing`` (``hours=1``): let this much time pass for the workflows whenever the task is not there
        yet. A workflow may start its timer a moment after the test looked, so one skip is not always enough.
        """
        task: dict[str, Any] = {}
        try:
            async with asyncio.timeout(10):
                while True:
                    await self.dispatcher.deliver()
                    task = await member.get(f"/tasks/{task_id}")
                    if want(task):
                        return task
                    if passing:
                        await self.skip(**passing)
                    await asyncio.sleep(0.02)
        except TimeoutError:
            steps = [(step["label"], step["state"], step["detail"]) for step in task.get("steps", [])]
            raise AssertionError(f"The task stayed {task.get('status')!r}: {steps}") from None

    async def until(self, member: Member, task_id: str, status: str, **passing: float) -> dict[str, Any]:
        return await self.task(member, task_id, lambda task: task["status"] == status, **passing)

    async def skip(self, **duration: float) -> None:
        """Let this much time pass for the workflows."""
        await self.env.sleep(timedelta(**duration))

    async def state(self, task_id: str) -> str:
        """Where the task's workflow believes the task is: the status it last read."""
        state: dict[str, Any] = await self.env.client.get_workflow_handle(workflow_id(task_id)).query("state")
        return str(state["status"])

    async def running(self, task_id: str) -> bool:
        """Whether Temporal has an open execution for the task."""
        try:
            description = await self.env.client.get_workflow_handle(workflow_id(task_id)).describe()
        except RPCError:
            return False
        return description.status is WorkflowExecutionStatus.RUNNING


async def switch_on_every_provider(member: Member) -> None:
    """The demo company keeps Gemini off, and an agent of it stops its tasks for that."""
    settings = await member.get("/settings")
    providers = dict.fromkeys(settings["enabledProviders"], True)
    await member.patch("/settings", {"version": settings["version"], "enabledProviders": providers})


async def forget_engine(admin_db: Database) -> None:
    """As if no worker had ever run: the test database keeps the last heartbeat from one run to the next."""
    async with admin_db.session() as session:
        await session.execute(sa.text("UPDATE engine_status SET seen_at = NULL"))


@asynccontextmanager
async def running_engine(
    db: Database,
    dsn: str,
    *,
    model: ChatModel | None = None,
    replace: Mapping[str, Executor] | None = None,
    pace: float = 0.0,
    storage: Storage | None = None,
    hands: Hands | None = None,
    mail_ready: bool = False,
    accounts: bool = True,
) -> AsyncIterator[Engine]:
    """``model``: what every provider answers with. Without one, a model that does every step in the plainest
    way (``assistant``). ``accounts=False``: the server has no account with any provider, as on a machine
    where nobody added a key, and a step that needs a model stops its task.

    ``replace``: executors of the test's own, by kind of step. ``mail_ready``: as on a server that has a
    mail server, so a notification step may say "by email".
    """
    model = model or (Scripted(assistant) if accounts else None)
    settings = Settings(env="test", _env_file=None, **NO_KEYS)
    if model is not None:
        settings = with_keys(settings)
    runtime = AgentRuntime(db, settings, router_with(db, settings, model), storage, hands)
    async with await WorkflowEnvironment.start_time_skipping() as env:
        activities = Activities(db, executors_with(runtime, mail_ready=mail_ready) | dict(replace or {}), pace=pace)
        worker = Worker(
            env.client,
            task_queue=TASK_QUEUE,
            workflows=[TaskRun],
            activities=activities.all,  # type: ignore[arg-type]
            # A step at work hears at once that its task was cancelled (the worker process: within 5 seconds).
            default_heartbeat_throttle_interval=timedelta(milliseconds=50),
            max_heartbeat_throttle_interval=timedelta(milliseconds=50),
        )
        async with worker:
            yield Engine(env, db, dsn, activities)
    await runtime.close()
