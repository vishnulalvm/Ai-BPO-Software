"""The workflow's activities: everything a run does outside its own deterministic code.

Each opens a short transaction as the API's restricted database role, with the task's company as the
row-level-security context, and hands over to ``RunService``.
"""

import asyncio
import contextlib
import dataclasses
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from uuid import UUID

import structlog
from temporalio import activity
from temporalio.exceptions import ApplicationError

from opsdesk_api.core.db import Database

from .executors import Executor, StepFailedError
from .messages import At, Begun, Move, Outcome, Ref, View, Work
from .runs import RunService

log = structlog.get_logger("opsdesk.engine")

STEP_FAILED = "StepFailed"  # the error type of a step that failed for a reason people can read
# How often a step that is at work tells Temporal so. Temporal's answer is how the step hears that its task
# was cancelled: a model call that nobody waits for any more is stopped instead of paid for.
HEARTBEAT_SECONDS = 2.0


class Activities:
    def __init__(self, db: Database, executors: Mapping[str, Executor], *, pace: float = 0.0) -> None:
        self.db = db
        self.pace = pace
        self.executors = dict(executors)

    @asynccontextmanager
    async def _run(self, ref: Ref) -> AsyncIterator[RunService]:
        async with self.db.acting_for(UUID(ref.company_id)) as session:
            yield RunService(session, ref)

    @activity.defn(name="begin")
    async def begin(self, ref: Ref) -> Begun | None:
        async with self._run(ref) as run:
            return await run.begin(self.pace)

    @activity.defn(name="look")
    async def look(self, ref: Ref) -> View | None:
        async with self._run(ref) as run:
            return await run.look()

    @activity.defn(name="perform")
    async def perform(self, work: Work) -> Outcome:
        async with self._run(work.ref) as run:
            job = await run.job(work, self.db)
        if job is None:
            return Outcome()
        doing = activity.info()
        job = dataclasses.replace(job, run=f"{doing.workflow_run_id}:{doing.activity_id}", attempt=doing.attempt)
        executor = self.executors.get(work.node.kind) or self.executors["action"]
        beating = asyncio.create_task(self._heartbeat())
        try:
            return await executor(job)
        except StepFailedError as error:
            # Its message is for people, and trying again would give the same answer.
            raise ApplicationError(str(error), type=STEP_FAILED, non_retryable=True) from error
        except Exception:
            log.exception("step_error", task_id=work.ref.task_id, node=work.node.id, kind=work.node.kind)
            raise
        finally:
            beating.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await beating

    @staticmethod
    async def _heartbeat() -> None:
        while True:
            await asyncio.sleep(HEARTBEAT_SECONDS)
            activity.heartbeat()

    @activity.defn(name="move")
    async def move(self, ref: Ref, move: Move) -> View | None:
        async with self._run(ref) as run:
            return await run.move(move)

    @activity.defn(name="ask")
    async def ask(self, at: At) -> View | None:
        async with self._run(at.ref) as run:
            return await run.ask(at)

    @activity.defn(name="delegate")
    async def delegate(self, at: At) -> View | None:
        async with self._run(at.ref) as run:
            return await run.delegate(at)

    @activity.defn(name="return_to_stage")
    async def return_to_stage(self, at: At) -> View | None:
        async with self._run(at.ref) as run:
            return await run.return_to_stage(at)

    @activity.defn(name="remind")
    async def remind(self, at: At) -> View | None:
        # The reminder's name: tried again after a crash, it reminds nobody twice.
        doing = activity.info() if activity.in_activity() else None
        async with self._run(at.ref) as run:
            return await run.remind(at, doing=f"{doing.workflow_run_id}:{doing.activity_id}" if doing else None)

    @activity.defn(name="escalate")
    async def escalate(self, at: At) -> View | None:
        async with self._run(at.ref) as run:
            return await run.escalate(at)

    @activity.defn(name="expire")
    async def expire(self, at: At) -> View | None:
        async with self._run(at.ref) as run:
            return await run.expire(at)

    @activity.defn(name="fail")
    async def fail(self, at: At) -> View | None:
        async with self._run(at.ref) as run:
            return await run.fail(at)

    @property
    def all(self) -> list[object]:
        return [
            self.begin,
            self.look,
            self.perform,
            self.move,
            self.ask,
            self.delegate,
            self.return_to_stage,
            self.remind,
            self.escalate,
            self.expire,
            self.fail,
        ]
