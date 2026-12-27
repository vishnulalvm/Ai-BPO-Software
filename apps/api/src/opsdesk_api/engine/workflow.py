"""The workflow that runs one task: a Temporal execution per task, started and woken by the dispatcher.

Temporal replays this code from the run's history after a restart, so it must do the same thing every time:
no clock, no randomness, no database, no network. Everything of that kind is an activity. What it does
itself is decide what comes next and wait, for as long as it takes: a delay step, a person's decision,
a paused task.

The database is the truth about the task. The workflow reads it (``View``) after everything it does and
whenever it is woken, and holds no position of its own. A person's pause or cancel is a change to the
task's row; the wake only says "look again".
"""

import asyncio
import contextlib
import dataclasses
import math
from collections.abc import Callable
from datetime import timedelta
from typing import Any, Optional

from temporalio import workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ActivityError, ApplicationError

with workflow.unsafe.imports_passed_through():
    from .messages import WAKE, WORKFLOW, At, Begun, Move, Outcome, Ref, View, Work
    from .plan import APPROVAL, DELAY, LOOK, PACED, TRIGGER, Node, Walk, patience_of, wait_of

# Nothing is left for this execution to do. A failed task is retried by a person, and the retry starts a
# new execution that goes on from the task's list of steps.
GONE = "gone"  # another execution owns the task, or the task was deleted
OVER = frozenset({"completed", "failed", "rejected", "cancelled", GONE})
# A database write takes milliseconds. One that fails is tried again for as long as it takes: the database
# may be restarting, and giving up would leave the task where nobody moves it.
QUICK_TIMEOUT = timedelta(seconds=30)
QUICK_RETRIES = RetryPolicy(maximum_interval=timedelta(seconds=30))
# A step's own work. Three tries, then the task is marked failed and waits for a person.
STEP_TIMEOUT = timedelta(minutes=10)
STEP_RETRIES = RetryPolicy(maximum_attempts=3, maximum_interval=timedelta(seconds=30))
LOST = "This task's steps do not match its workflow any more. Hand the task to its agent again to start it over."
STEP_ERROR = "This step stopped with an error. Retry the task; if it fails again, check the workflow's settings."


@workflow.defn(name=WORKFLOW)
class TaskRun:
    def __init__(self) -> None:
        self._wakes = 0  # how often the run was told to look again
        self._seen = 0  # the count when it last looked
        self._due: dict[str, float] = {}  # delay steps under way: when each is over (seconds of workflow time)
        self._patience: dict[str, float] = {}  # approval steps: when the next reminder, or the end, is due
        self._status = "starting"
        self._cursor: str | None = None

    @workflow.signal(name=WAKE)
    def wake(self) -> None:
        self._wakes += 1

    @workflow.query
    def state(self) -> dict[str, Any]:
        """For debugging, in the Temporal UI: where the run believes the task is."""
        return {"status": self._status, "step": self._cursor, "wakes": self._wakes}

    # Talking to the database

    async def _call(self, name: str, *args: Any, returns: Any) -> Any:
        """Run an activity that reads the task. A wake that arrives from now on is news the answer may not hold."""
        self._seen = self._wakes
        return await workflow.execute_activity(
            name, args=args, result_type=returns, start_to_close_timeout=QUICK_TIMEOUT, retry_policy=QUICK_RETRIES
        )

    async def _do(self, name: str, *args: Any) -> View | None:
        """Run an activity that answers with the task as it now is. None: the task is not this run's any more."""
        view: View | None = await self._call(name, *args, returns=Optional[View])  # noqa: UP045 (a runtime type)
        if view is not None:
            self._status, self._cursor = view.status, view.cursor
        return view

    def _news(self) -> bool:
        return self._wakes > self._seen

    async def _woken(self, within: float | None = None) -> bool:
        """Wait until the run is told to look again. False when ``within`` seconds passed first."""
        try:
            await workflow.wait_condition(self._news, timeout=within)
        except TimeoutError:
            return False
        return True

    # The run

    @workflow.run
    async def run(self, task: Ref) -> str:
        me = Ref(task.company_id, task.task_id, workflow.info().run_id)
        while True:
            begun: Begun | None = await self._call("begin", me, returns=Optional[Begun])  # noqa: UP045
            if begun is None:
                return "nothing to run"
            if not begun.view.held:
                break
            self._status = "held"
            await self._woken()  # the agent is paused or switched off

        plan = begun.plan
        view: View | None = begun.view
        self._status, self._cursor = begun.view.status, begun.view.cursor
        before: tuple[Any, ...] | None = None
        while True:
            if view is None:
                return GONE
            if view.status in OVER:
                return view.status
            here = (view.status, view.cursor, len(view.done), view.approval, view.reports)
            if view.status == "running" and view.reports != "waiting" and here == before:
                # The last thing this run did changed nothing. Whatever the reason, do not try again at
                # once and for ever: wait until something about the task changes.
                await self._woken()
                view, before = await self._do("look", me), None
                continue
            before = here
            if view.status == "queued":
                # Handed to another agent: its workflow starts from the top, in a fresh execution.
                workflow.continue_as_new(task)
            walk = Walk.resume(plan, view.done, view.cursor)
            node = walk.node
            if view.status == "paused":
                await self._woken()
                view = await self._do("look", me)
            elif view.status == "waiting_approval":
                view = await self._await_decision(me, node, view)
            elif view.status == "running" and view.reports == "waiting":
                # The step was split. Each part that ends wakes this run.
                await self._woken()
                view = await self._do("look", me)
            elif node is None and view.cursor is not None:
                view = await self._do("fail", At(me, view.cursor, LOST))
            elif node is not None and view.leave is not None:
                # It could not be done, and a person said to go on without it.
                view = await self._onward(me, walk, node, Outcome(branch=view.leave, skipped=True))
            elif node is None:
                view = await self._do("move", me, Move(None, Outcome(), None, [], 100))
            elif node.kind == APPROVAL and view.approval != "approved":
                view = await self._do("ask", At(me, node.id, self._asking(walk), approver=node.approver))
            else:
                view = await self._step(me, walk, node, begun.pace)

    @staticmethod
    def _asking(walk: Walk) -> str:
        """What an approval request says is waiting: the step the approval guards."""
        node = walk.node
        assert node is not None
        if node.id == LOOK:
            return node.config["asks"]  # the end of a stage: what follows is not in this agent's workflow
        after = walk.copy()
        following = after.finish()
        return after.plan.nodes[following].label if following else node.label

    async def _await_decision(self, me: Ref, node: Node | None, view: View) -> View | None:
        what, period = patience_of(node) if node is not None else ("wait", 0.0)
        if what == "wait":
            await self._woken()
            return await self._do("look", me)
        assert node is not None
        now = workflow.time()
        due = self._patience.get(node.id)
        if due is None:
            # A request this run did not see being made (it took over from a run that was lost) has
            # waited already: count that time in.
            waited = view.waited % period if what == "remind" else view.waited
            due = self._patience[node.id] = now + period - waited
        if due == math.inf:
            await self._woken()
            return await self._do("look", me)
        if due > now and await self._woken(due - now):
            return await self._do("look", me)
        if what == "remind":
            self._patience[node.id] = workflow.time() + period
            return await self._do("remind", At(me, node.id))
        if what == "escalate":
            # Once. From then on the request waits for the people above, for as long as it takes.
            self._patience[node.id] = math.inf
            return await self._do("escalate", At(me, node.id))
        return await self._do("expire", At(me, node.id, "Nobody answered in 1 day."))

    async def _step(self, me: Ref, walk: Walk, node: Node, pace: float) -> View | None:
        """Do the current step and move on. Gives up half-way when the task stops being ours to run.

        A pause stops the task after the step that is at work, not in the middle of it: the step's work may
        have changed something outside, and doing it again after the resume would change it twice.
        """
        outcome = Outcome()
        if node.kind == DELAY:
            now = workflow.time()
            over = self._due.setdefault(node.id, now + wait_of(node))  # a pause does not stop the clock
            stopped = await self._rest(me, over - now, self._ours)
            if stopped is not None:
                return stopped
            self._due.pop(node.id, None)
        elif node.kind not in (TRIGGER, APPROVAL):
            done = await self._work(me, node, pace)
            if isinstance(done, View) or done is None:
                return done
            if done.ask is not None:
                # The step stopped before something that needs a person's yes: a message that is written
                # and not sent, or an action the company's rules hold back. The request shows what the
                # step has so far, and the same step runs again when it is approved.
                return await self._do("ask", At(me, node.id, done.ask, outcome=done))
            if done.pieces or done.returns:
                # An agent that leads others gave parts of the step away, or sent reports back.
                return await self._do("delegate", At(me, node.id, outcome=done))
            if done.back is not None:
                # The agent checked the work of the stages before it: one of them does it again.
                return await self._do("return_to_stage", At(me, node.id, done.back))
            if done.missing is not None and not node.may_be_left_out:
                return await self._do("fail", At(me, node.id, done.missing, outcome=done))
            outcome = done if done.missing is None else self._left_out(done, done.missing)
        return await self._onward(me, walk, node, outcome)

    @staticmethod
    def _left_out(outcome: Outcome, reason: str) -> Outcome:
        """What a step that may be left out leaves behind when it could not be done."""
        return dataclasses.replace(outcome, detail=f"Left out: {reason}", missing=None, skipped=True, branch=0)

    async def _work(self, me: Ref, node: Node, pace: float) -> Outcome | View | None:
        """Do the step's own work. An outcome: it is done. A view or None: the task stopped being ours to
        run meanwhile, or the step failed and the task says so."""
        if pace > 0 and node.kind in PACED:
            stopped = await self._rest(me, pace, self._at_work)  # stands in for the time the work will take
            if stopped is not None:
                return stopped
        try:
            return await self._perform(me, node)
        except ActivityError as error:
            cause = error.cause
            known = isinstance(cause, ApplicationError) and cause.type == "StepFailed"
            reason = cause.message if isinstance(cause, ApplicationError) and known else STEP_ERROR
            if node.may_be_left_out:
                return self._left_out(Outcome(), reason)
            return await self._do("fail", At(me, node.id, reason))

    async def _onward(self, me: Ref, walk: Walk, node: Node, outcome: Outcome) -> View | None:
        """The step is done: record what it gave and place the task on the next one."""
        after = walk.copy()
        following = None if outcome.hand_to else after.finish(outcome.branch)
        ahead = after.ahead() if following else []
        coming = after.node
        # The one wait whose length is known beforehand.
        eta = math.ceil(wait_of(coming) / 60) if coming is not None and coming.kind == DELAY else None
        return await self._do("move", me, Move(node.id, outcome, following, ahead, after.progress(), eta))

    @staticmethod
    def _ours(view: View | None) -> bool:
        return view is not None and view.status == "running"

    @staticmethod
    def _at_work(view: View | None) -> bool:
        """Whether a step that is under way goes on to its end: it does when the task was only paused."""
        return view is not None and view.status in ("running", "paused")

    async def _rest(self, me: Ref, seconds: float, goes_on: Callable[[View | None], bool]) -> View | None:
        """Wait. None: the time is up. A view: the task was stopped or taken away meanwhile."""
        over = workflow.time() + seconds
        while True:
            left = over - workflow.time()
            if left <= 0 or not await self._woken(left):
                return None
            view = await self._do("look", me)
            if not goes_on(view):
                return view if view is not None else View(GONE)

    async def _perform(self, me: Ref, node: Node) -> Outcome | View | None:
        """Run the step's activity. Stops waiting for it when the task is cancelled or taken away."""
        work = workflow.start_activity(
            "perform",
            Work(me, node),
            result_type=Outcome,
            start_to_close_timeout=STEP_TIMEOUT,
            retry_policy=STEP_RETRIES,
        )
        while True:
            news = asyncio.ensure_future(self._woken())
            await workflow.wait([work, news], return_when=asyncio.FIRST_COMPLETED)
            news.cancel()
            if work.done():
                outcome: Outcome = work.result()
                return outcome
            view = await self._do("look", me)
            if not self._at_work(view):
                work.cancel()
                with contextlib.suppress(ActivityError):
                    await work
                return view if view is not None else View(GONE)
