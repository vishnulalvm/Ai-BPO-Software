"""The workflow's activities: everything a run does outside its own deterministic code.

Each opens a short transaction as the API's restricted database role, with the task's company as the
row-level-security context, and hands over to ``RunService``.
"""

from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from uuid import UUID

import structlog
from temporalio import activity
from temporalio.exceptions import ApplicationError

from opsdesk_api.core.db import Database, set_rls_context

from .executors import EXECUTORS, Executor, StepFailedError
from .messages import At, Begun, Move, Outcome, Ref, View, Work
from .runs import RunService

log = structlog.get_logger("opsdesk.engine")

STEP_FAILED = "StepFailed"  # the error type of a step that failed for a reason people can read


class Activities:
    def __init__(self, db: Database, *, pace: float = 0.0, executors: Mapping[str, Executor] = EXECUTORS) -> None:
        self.db = db
        self.pace = pace
        self.executors = dict(executors)

    @asynccontextmanager
    async def _run(self, ref: Ref) -> AsyncIterator[RunService]:
        async with self.db.session() as session:
            await set_rls_context(session, user_id=None, user_email=None, company_id=UUID(ref.company_id))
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
        try:
            async with self._run(work.ref) as run:
                return await run.perform(work, self.executors)
        except StepFailedError as error:
            # Its message is for people, and trying again would give the same answer.
            raise ApplicationError(str(error), type=STEP_FAILED, non_retryable=True) from error
        except Exception:
            log.exception("step_error", task_id=work.ref.task_id, node=work.node.id, kind=work.node.kind)
            raise

    @activity.defn(name="move")
    async def move(self, ref: Ref, move: Move) -> View | None:
        async with self._run(ref) as run:
            return await run.move(move)

    @activity.defn(name="ask")
    async def ask(self, at: At) -> View | None:
        async with self._run(at.ref) as run:
            return await run.ask(at)

    @activity.defn(name="remind")
    async def remind(self, at: At) -> View | None:
        async with self._run(at.ref) as run:
            return await run.remind(at)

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
        return [self.begin, self.look, self.perform, self.move, self.ask, self.remind, self.expire, self.fail]
