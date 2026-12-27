"""The parts of the worker process around the task workflow: the dispatcher when Temporal or the database
is away, the process itself, the steps' stand-ins, and the workflow's own decisions with scripted answers
in place of the database."""

import asyncio
import os
import signal
from collections.abc import Awaitable, Callable
from types import SimpleNamespace
from typing import Any, cast
from uuid import uuid4

import pytest
import sqlalchemy as sa
from temporalio import activity
from temporalio.client import Client
from temporalio.service import RPCError, RPCStatusCode
from temporalio.testing import WorkflowEnvironment
from temporalio.worker import Worker

import opsdesk_api.engine.__main__ as process
from opsdesk_api.core.config import Settings
from opsdesk_api.core.db import Database
from opsdesk_api.engine.dispatcher import LISTENER_NAME, Dispatcher
from opsdesk_api.engine.executors import Job, hand_over
from opsdesk_api.engine.messages import TASK_QUEUE, WAKE, At, Begun, Move, Outcome, Ref, View, Work, workflow_id
from opsdesk_api.engine.plan import Node, linear_plan
from opsdesk_api.engine.workflow import LOST, TaskRun
from opsdesk_api.models import Agent, Task, TaskSignal

from .conftest import Member
from .engine import forget_engine

TITLE = "Post the invoice"


async def until(read: Callable[[], Awaitable[Any]], want: Any, seconds: float = 5.0) -> None:
    async with asyncio.timeout(seconds):
        while await read() != want:  # noqa: ASYNC110 (waiting for work done in another task)
            await asyncio.sleep(0.02)


async def new_task(member: Member) -> str:
    sales = next(agent for agent in await member.get("/agents") if agent["name"] == "Sales Operations Agent")
    return str((await member.post("/tasks", {"title": TITLE, "agentId": sales["id"]}, expect=201))["id"])


# The dispatcher


class Temporal:
    """Stands in for Temporal's client. It can be away, and it knows of no workflow that runs."""

    def __init__(self) -> None:
        self.down = False
        self.tries = 0
        self.started: list[str] = []
        self.woken: list[str] = []
        self.known: set[str] = set()

    def _reach(self) -> None:
        self.tries += 1
        if self.down:
            raise RPCError("Temporal is away", RPCStatusCode.UNAVAILABLE, b"")

    async def start_workflow(self, workflow: str, task: Ref, *, id: str, **options: Any) -> None:  # noqa: A002
        self._reach()
        self.started.append(id)

    def get_workflow_handle(self, id: str) -> "Temporal.Handle":  # noqa: A002
        return Temporal.Handle(self, id)

    class Handle:
        def __init__(self, temporal: "Temporal", workflow: str) -> None:
            self.temporal, self.workflow = temporal, workflow

        async def signal(self, name: str) -> None:
            self.temporal._reach()
            if self.workflow not in self.temporal.known:
                raise RPCError("No such workflow", RPCStatusCode.NOT_FOUND, b"")
            self.temporal.woken.append(self.workflow)


def dispatcher_for(temporal: Temporal, db: Database, dsn: str) -> Dispatcher:
    return Dispatcher(db, dsn, cast(Client, temporal), task_queue=TASK_QUEUE, sweep_seconds=0.05, clock_seconds=0.05)


def counting_notes(admin_db: Database) -> Callable[[], Awaitable[int]]:
    async def notes() -> int:
        async with admin_db.session() as session:
            return int(await session.scalar(sa.select(sa.func.count()).select_from(TaskSignal)) or 0)

    return notes


@pytest.mark.usefixtures("clean_database")
async def test_notes_wait_while_temporal_is_away(demo: Member, app_db: Database, dsn: str, admin_db: Database) -> None:
    await forget_engine(admin_db)
    notes = counting_notes(admin_db)
    temporal = Temporal()
    temporal.down = True
    dispatcher = dispatcher_for(temporal, app_db, dsn)
    task_id = await new_task(demo)  # saved all the same: the API does not need Temporal
    waiting = await notes()

    with pytest.raises(RPCError):
        await dispatcher.deliver()
    assert await notes() == waiting

    working = asyncio.create_task(dispatcher.run())
    try:
        async with asyncio.timeout(5):
            while temporal.tries < 4:  # noqa: ASYNC110 (it tries again on every round)
                await asyncio.sleep(0.02)
        assert await notes() == waiting
        assert await demo.get("/engine") == {"running": False}  # people are told that agents are not working

        temporal.down = False
        await until(notes, 0)
        assert workflow_id(task_id) in temporal.started
        await until(lambda: demo.get("/engine"), {"running": True})
    finally:
        working.cancel()
        await asyncio.gather(working, return_exceptions=True)


@pytest.mark.usefixtures("clean_database")
async def test_a_task_that_is_over_wakes_its_workflow_and_starts_none(
    demo: Member, app_db: Database, dsn: str, admin_db: Database
) -> None:
    notes = counting_notes(admin_db)
    temporal = Temporal()
    dispatcher = dispatcher_for(temporal, app_db, dsn)
    task_id = await new_task(demo)
    await dispatcher.deliver()
    started = list(temporal.started)

    async def cancel_and_deliver() -> None:
        await demo.post(f"/tasks/{task_id}/actions", {"action": "cancel"})
        await dispatcher.deliver()

    temporal.known.add(workflow_id(task_id))
    await cancel_and_deliver()
    assert (temporal.woken, temporal.started) == ([workflow_id(task_id)], started)

    # No workflow runs for it (it was over before one started, or Temporal has forgotten it): nothing to wake.
    temporal.known.clear()
    async with admin_db.session() as session:
        await session.execute(sa.insert(TaskSignal).values(company_id=demo.company_id, task_id=task_id))
    assert await dispatcher.deliver() == 1
    assert (await notes(), len(temporal.woken)) == (0, 1)

    temporal.down = True
    async with admin_db.session() as session:
        await session.execute(sa.insert(TaskSignal).values(company_id=demo.company_id, task_id=task_id))
    with pytest.raises(RPCError):
        await dispatcher.deliver()
    assert await notes() == 1


async def test_a_dispatcher_that_cannot_reach_the_database_keeps_trying(
    app_db: Database, caplog: pytest.LogCaptureFixture
) -> None:
    dispatcher = dispatcher_for(Temporal(), app_db, "postgresql://nobody@127.0.0.1:1/nowhere")

    working = asyncio.create_task(dispatcher.run())
    await asyncio.sleep(0.2)
    assert not working.done()
    working.cancel()
    await asyncio.gather(working, return_exceptions=True)

    events = [record.msg["event"] for record in caplog.records if isinstance(record.msg, dict)]
    assert events == ["engine_cannot_connect"]  # and the next try comes a second later


@pytest.mark.usefixtures("clean_database")
async def test_a_dispatcher_that_loses_its_connection_listens_again(
    demo: Member, app_db: Database, dsn: str, admin_db: Database
) -> None:
    temporal = Temporal()
    working = asyncio.create_task(dispatcher_for(temporal, app_db, dsn).run())

    async def listeners(end: bool = False) -> int:
        # This database only: a dev server on the same machine has listeners of the same name.
        mine = "FROM pg_stat_activity WHERE application_name = :name AND datname = current_database()"
        ended, there = f"SELECT pg_terminate_backend(pid) {mine}", f"SELECT pid {mine}"
        async with admin_db.session() as session:
            return len((await session.execute(sa.text(ended if end else there), {"name": LISTENER_NAME})).all())

    try:
        await until(listeners, 1)
        assert await listeners(end=True) == 1
        task_id = await new_task(demo)  # written while nobody listens

        async def started() -> bool:
            return workflow_id(task_id) in temporal.started

        await until(started, True)
        assert await listeners() == 1
    finally:
        working.cancel()
        await asyncio.gather(working, return_exceptions=True)


# The process


@pytest.mark.usefixtures("clean_database")
async def test_the_worker_process_runs_tasks_until_it_is_told_to_stop(
    demo: Member, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with await WorkflowEnvironment.start_time_skipping() as env:
        address = env.client.service_client.config.target_host
        mine = settings.model_copy(update={"temporal_address": address, "engine_sweep_seconds": 0.05})
        monkeypatch.setattr(process, "get_settings", lambda: mine)
        before = signal.getsignal(signal.SIGTERM)
        running = asyncio.create_task(process.main())
        try:
            task_id = await new_task(demo)

            async def status() -> str:
                return str((await demo.get(f"/tasks/{task_id}"))["status"])

            # This server has no account with a provider: the task is run, and stops for that.
            await until(status, "failed", seconds=15)
            assert await demo.get("/engine") == {"running": True}
            os.kill(os.getpid(), signal.SIGTERM)
            await asyncio.wait_for(running, 15)
        finally:
            running.cancel()
            await asyncio.gather(running, return_exceptions=True)
        assert signal.getsignal(signal.SIGTERM) is before


async def test_the_worker_process_says_what_to_do_when_temporal_is_not_running(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    nowhere = settings.model_copy(update={"temporal_address": "127.0.0.1:1"})
    monkeypatch.setattr(process, "get_settings", lambda: nowhere)

    with pytest.raises(SystemExit, match=r"Cannot reach Temporal at 127\.0\.0\.1:1\. Start it with `just temporal`"):
        await process.main()


def test_steps_are_paced_on_a_developers_machine_only() -> None:
    def pace(**values: Any) -> float:
        return Settings(database_url="postgresql+asyncpg://localhost/x", _env_file=None, **values).step_seconds

    assert pace(env="local") == 2.0
    assert pace(env="test") == 0.0
    assert pace(env="local", engine_step_seconds=0) == 0.0
    assert pace(env="test", engine_step_seconds=1.5) == 1.5


# The steps' stand-ins


async def test_a_handoff_that_cannot_be_made_says_what_is_missing(app_db: Database) -> None:
    task = cast(Task, SimpleNamespace(company_id=uuid4(), agent_id=uuid4(), handoffs=[], stages=[]))

    def job(node: Node) -> Job:
        return Job(app_db, task, cast(Agent, None), node)

    assert await hand_over(job(Node("h", "handoff"))) == Outcome(
        missing="No agent is chosen for this handoff. Choose one in the agent's workflow."
    )
    assert await hand_over(job(Node("h", "handoff", config={"agent": str(uuid4())}))) == Outcome(
        missing="The agent this handoff names is not in the company any more. Choose another one in the workflow."
    )


# The workflow's own decisions


class Script:
    """The workflow's activities, answering from a list in place of the database."""

    def __init__(self, begun: Begun | None, *views: View | None) -> None:
        self.begun = begun
        self.views = list(views)
        self.calls: list[str] = []
        self.said: list[str] = []

    def _answer(self, name: str) -> View | None:
        self.calls.append(name)
        return self.views.pop(0) if self.views else None

    @activity.defn(name="begin")
    async def begin(self, ref: Ref) -> Begun | None:
        self.calls.append("begin")
        return self.begun

    @activity.defn(name="look")
    async def look(self, ref: Ref) -> View | None:
        return self._answer("look")

    @activity.defn(name="perform")
    async def perform(self, work: Work) -> Outcome:
        self.calls.append("perform")
        return Outcome()

    @activity.defn(name="move")
    async def move(self, ref: Ref, move: Move) -> View | None:
        return self._answer("move")

    @activity.defn(name="fail")
    async def fail(self, at: At) -> View | None:
        self.said.append(at.text)
        return self._answer("fail")


PLAN = linear_plan([("t", "Task received", False), ("a", "Do the work", False)])
AT_WORK = View("running", "a", ["t"])


async def run(script: Script, then: Callable[[Any, WorkflowEnvironment], Awaitable[None]] | None = None) -> str:
    async with await WorkflowEnvironment.start_time_skipping() as env:
        activities: list[Callable[..., Any]] = [script.begin, script.look, script.perform, script.move, script.fail]
        async with Worker(env.client, task_queue="scripted", workflows=[TaskRun], activities=activities):
            handle = await env.client.start_workflow(
                TaskRun.run, Ref("a-company", "a-task"), id=f"scripted-{uuid4()}", task_queue="scripted"
            )
            if then is not None:
                await then(handle, env)
            return str(await handle.result())


async def test_a_run_with_nothing_to_run_ends_at_once() -> None:
    script = Script(None)

    assert await run(script) == "nothing to run"
    assert script.calls == ["begin"]


async def test_a_run_whose_write_changed_nothing_waits_instead_of_trying_for_ever() -> None:
    # The step was done, and the database did not take it: the task still stands where it stood.
    script = Script(Begun(AT_WORK, PLAN, 0.0), AT_WORK)

    async def later(handle: Any, env: WorkflowEnvironment) -> None:
        async with asyncio.timeout(5):
            while script.calls != ["begin", "perform", "move"]:  # noqa: ASYNC110
                await asyncio.sleep(0.02)
        await env.sleep(3600)
        assert script.calls == ["begin", "perform", "move"]
        assert await handle.query(TaskRun.state) == {"status": "running", "step": "a", "wakes": 0}
        await handle.signal(WAKE)  # something about the task changed: here, another run took it

    assert await run(script, later) == "gone"
    assert script.calls == ["begin", "perform", "move", "look"]


async def test_a_task_that_stands_at_a_step_its_plan_does_not_have_fails_with_the_reason() -> None:
    script = Script(Begun(View("running", "somewhere else", ["t"]), PLAN, 0.0), View("failed", "somewhere else"))

    assert await run(script) == "failed"
    assert (script.calls, script.said) == (["begin", "fail"], [LOST])


async def test_a_task_with_every_step_done_is_finished() -> None:
    script = Script(Begun(View("running", None, ["t", "a"]), PLAN, 0.0), View("completed", None, ["t", "a"]))

    assert await run(script) == "completed"
    assert script.calls == ["begin", "move"]
