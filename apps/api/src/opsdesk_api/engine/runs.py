"""What the engine writes to a task while it runs it. Each method is one activity of the workflow and one
transaction: it locks the task, checks that the run still owns it and that the task is where the run thinks
it is, changes it, and answers with the task as it now is (``View``).

People change tasks too, at any moment (``TaskService``, ``ApprovalService``). The task's row lock and the
state machine decide between the two: a write that comes too late is not made, and the workflow goes on
from the view it gets back. That is also what makes every method safe to run twice.
"""

from typing import Any
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from opsdesk_api.core.db import Database, utcnow
from opsdesk_api.modules.activity.enums import ActivityType
from opsdesk_api.modules.agents.models import Agent
from opsdesk_api.modules.agents.repository import AgentRepository
from opsdesk_api.modules.approvals.enums import ActionKind, ApprovalStatus, Approver
from opsdesk_api.modules.approvals.models import Approval
from opsdesk_api.modules.approvals.repository import ApprovalRepository, request_facts
from opsdesk_api.modules.approvals.rules import WHO, Covered, above
from opsdesk_api.modules.files.models import File
from opsdesk_api.modules.identity.context import EngineContext
from opsdesk_api.modules.notifications.service import Notifier
from opsdesk_api.modules.tasks.enums import (
    MOST_CORRECTIONS,
    PASSED_STATES,
    REPORTED_STATUSES,
    TERMINAL_STATUSES,
    Difficulty,
    EventTone,
    HandoffBy,
    StepState,
    Stopped,
    TaskStatus,
)
from opsdesk_api.modules.tasks.models import Task, TaskStep, TaskWait
from opsdesk_api.modules.tasks.service import NewTask, TaskService
from opsdesk_api.modules.tasks.state import Command, transition

from .executors import Job
from .messages import At, Begun, Move, Outcome, Ref, View, Work, workflow_id
from .plan import ACTION, CHECKING, CONDITION, LOOK, MESSAGE, STEP, Plan, linear_plan

# Rows a task's table of fields holds at most. A workflow with many actions must not grow it without end.
MAX_FIELDS = 40


class RunService:
    def __init__(self, session: AsyncSession, ref: Ref) -> None:
        self.session = session
        self.ref = ref
        self.company_id = UUID(ref.company_id)
        self.task_id = UUID(ref.task_id)
        self.agents = AgentRepository(session)
        self.approvals = ApprovalRepository(session)
        # Who is told about what the run writes, in the same transaction.
        self.notifier = Notifier(session, self.company_id)
        self._tasks: TaskService | None = None

    # Reading

    async def _task(self, *, claim: bool = False, lock: bool = True) -> tuple[Task, Agent] | None:
        """The task, locked, with its agent. None when it is gone or another execution owns it."""
        tasks = TaskService(self.session, EngineContext(self.company_id, "The agent"))
        read = tasks.tasks.lock if lock else tasks.tasks.get
        task = await read(self.company_id, self.task_id)
        if task is None:
            return None
        if claim:
            task.temporal_workflow_id, task.temporal_run_id = workflow_id(self.ref.task_id), self.ref.run_id
        elif task.temporal_run_id != self.ref.run_id:
            return None
        agent = await self.agents.get(self.company_id, task.agent_id)
        assert agent is not None  # an agent with tasks cannot be deleted
        # From here on the logs name the agent.
        self._tasks = TaskService(self.session, EngineContext(self.company_id, agent.name))
        return task, agent

    @property
    def tasks(self) -> TaskService:
        assert self._tasks is not None
        return self._tasks

    @staticmethod
    def _cursor(task: Task) -> TaskStep | None:
        """The step that runs now, or the one that failed."""
        for state in (StepState.CURRENT, StepState.FAILED):
            for step in task.steps:
                if step.state is state:
                    return step
        return None

    async def _view(self, task: Task, agent: Agent) -> View:
        task = await self.tasks.tasks.reload(task)
        cursor = self._cursor(task)
        request = await self.approvals.latest_for_step(task, cursor.key) if cursor else None
        return View(
            status=task.status.value,
            cursor=cursor.key if cursor else None,
            done=[step.key for step in task.steps if step.state in PASSED_STATES],
            approval=request.status.value if request else None,
            waited=max((utcnow() - request.requested_at).total_seconds(), 0.0) if request else 0.0,
            reports=await self._reports(cursor) if cursor and task.status is TaskStatus.RUNNING else None,
            held=task.status is TaskStatus.QUEUED and await self._held(task, agent),
            leave=cursor.leave if cursor else None,
        )

    async def _held(self, task: Task, agent: Agent) -> bool:
        """Whether a task in the queue cannot start yet: its agent does not work now, or a part that this one
        builds on has not reported."""
        if not agent.enabled or agent.paused:
            return True
        if task.parent_id is None:
            return False
        open_yet = (
            sa.select(Task.id)
            .join(TaskWait, TaskWait.on_id == Task.id)
            .where(TaskWait.task_id == task.id, Task.status.not_in(REPORTED_STATUSES))
        )
        return await self.session.scalar(open_yet.limit(1)) is not None

    async def _reports(self, step: TaskStep) -> str | None:
        """Whether the parts this step gave out or sent back have all reported (``View.reports``)."""
        query = sa.select(Task.status).where(Task.company_id == self.company_id, Task.parent_step == step.id)
        parts = (await self.session.scalars(query)).all()
        if not parts:
            return None
        return "ready" if all(status in REPORTED_STATUSES for status in parts) else "waiting"

    async def _plan(self, task: Task) -> Plan:
        """The plan of a task that is under way: what its list of steps was made from."""
        plan = await self.tasks.plan_of(task)
        if task.steps and all(step.node_id in plan.nodes for step in task.steps):
            return plan
        # Listed before the engine existed (or its plan is gone): go down the list as it stands. A step is
        # an approval when a request was made at it.
        asked = await self.approvals.asked_steps(self.company_id, task.id)
        return linear_plan([(step.key, step.label, step.key in asked) for step in task.steps])

    # Activities

    async def begin(self, pace: float) -> Begun | None:
        """Take the task for this execution, and start it if it waits in the queue.

        None: there is nothing to run (the task is finished or gone). A view with ``held``: it cannot start
        yet, call again after the next wake.
        """
        found = await self._task(claim=True)
        if found is None or found[0].status in TERMINAL_STATUSES:
            return None
        task, agent = found
        if task.status is not TaskStatus.QUEUED:
            return Begun(await self._view(task, agent), await self._adopt(task), pace)
        if await self._held(task, agent):
            return Begun(await self._view(task, agent), Plan(None), pace)

        if task.waits:
            await self.tasks.bring(task)
        self.tasks.set_status(task, transition(task.status, Command.START))
        came_from = task.steps[0].detail if task.steps and task.steps[0].node_id else None
        plan = await self.tasks.list_steps(task, agent, origin=came_from, started=True)
        task.progress, task.eta_minutes, task.failure = 0, None, None
        if task.stage is not None:
            task.stage.started_at = self.tasks.now()
        self.tasks.log(task, f"Started by {agent.name}")
        self.tasks.journal.also("task.updated", task.id)
        return Begun(await self._view(task, agent), plan, pace)

    async def _adopt(self, task: Task) -> Plan:
        """A task that is under way and has no execution: one from before the engine, or one whose
        execution was lost. Go on from its list of steps."""
        cursor = self._cursor(task)
        if cursor is not None and task.status is TaskStatus.WAITING_APPROVAL:
            # Requests from before the engine name no step: they are about the step that waits.
            for approval in await self.approvals.lock_pending_for_task(self.company_id, task.id):
                approval.node_id = approval.node_id or cursor.key
            await self.session.flush()
        return await self._plan(task)

    async def look(self) -> View | None:
        found = await self._task()
        return await self._view(*found) if found else None

    async def job(self, work: Work, db: Database) -> Job | None:
        """The step to do, with the task and its agent as they are now. None: the task is not this run's.

        Doing the step changes nothing on the task itself: ``move`` records what it gave. The task is not
        locked meanwhile. A step may take minutes, and a person must be able to pause or cancel the task
        while it works; ``move`` then finds the task changed and writes nothing.
        """
        found = await self._task(lock=False)
        if found is None:
            return None
        task, agent = found
        covered = await self._covered(task, work.node.id)
        return Job(db, task, agent, work.node, approved=bool(covered), covered=covered)

    async def _covered(self, task: Task, node_id: str) -> tuple[Covered, ...]:
        """What people said yes to for this step in this round: every approved request made at the step itself
        (a message that waits to be sent, an action the rules held back), and a yes at the approval step that
        the run passed right before it, which is a yes to the step as a whole."""
        here = await self.approvals.approved_at_step(task, node_id)
        covered = [
            Covered(request.kind, request.amount_minor, request.counterparty, request.action, request.call)
            for request in here
        ]
        passed = [step.key for step in task.steps if step.state in PASSED_STATES]
        for step in passed[-1:]:
            request = await self.approvals.latest_for_step(task, step)
            # Only a request an approval step made, which names no action. A yes to one email or one entry
            # at the step before is not a yes to what this step does.
            if request is not None and request.status is ApprovalStatus.APPROVED and request.kind is None:
                covered.append(Covered(None, None, None))
        return tuple(covered)

    async def move(self, move: Move) -> View | None:
        """The current step is done: write it down and start the next, finish the task, or pass it on.

        A task that was paused while the step worked keeps what the step did, and stops there: the next step
        is listed and not started. Its last step done, it is finished (or passed on) when it is resumed.
        """
        found = await self._task()
        if found is None:
            return None
        task, agent = found
        cursor = self._cursor(task)
        at_step = cursor.key if cursor and cursor.state is StepState.CURRENT else None
        paused = task.status is TaskStatus.PAUSED
        # A paused task goes nowhere: the step that hands it to another agent is done again after the resume.
        kept = paused and move.done is not None and not move.outcome.hand_to
        if not (task.status is TaskStatus.RUNNING or kept) or at_step != move.done:
            # Cancelled or handed off meanwhile, or this move was made already: nothing to write.
            return await self._view(task, agent)

        if cursor is not None and move.done is not None:
            cursor.state = StepState.SKIPPED if move.outcome.skipped else StepState.DONE
            cursor.at, cursor.doing, cursor.leave = self.tasks.now(), None, None
            if move.outcome.detail is not None:
                cursor.detail = move.outcome.detail
            self._keep(task, move.outcome)
            if move.done == CHECKING and task.stage is not None:
                task.stage.wrong = None  # it is right now, or a person let it through
            if move.outcome.skipped and move.outcome.detail is not None:
                # Its workflow says it may be left out. When a person said so, the log has their name already.
                self.tasks.log(task, f"“{cursor.label}” was left out. {move.outcome.detail}", EventTone.WARNING)
        if move.outcome.note:
            self.tasks.log(task, move.outcome.note)

        if paused and move.current is None:
            task.progress, task.eta_minutes = 100, None
            self.tasks.journal.also("task.updated", task.id)
            return await self._view(task, agent)
        to = await self._next_agent(task, move) if move.current is None and not task.stages else None
        if move.current is None and task.stages:
            await self._next_stage(task, agent)
        elif to is not None:
            await self.tasks.pass_on(task, to, by=HandoffBy.AGENT, note=move.outcome.hand_note)
        elif move.current is None:
            await self._complete(task, agent)
        else:
            plan = await self._plan(task)
            rows = {step.key: step for step in task.steps}
            position = max((step.position for step in task.steps), default=-1)
            for node_id in (move.current, *move.ahead):
                if node_id not in rows and node_id in plan.nodes:
                    position += 1
                    rows[node_id] = TaskStep(
                        company_id=task.company_id,
                        task_id=task.id,
                        position=position,
                        node_id=node_id,
                        label=plan.nodes[node_id].label,
                    )
                    self.session.add(rows[node_id])
            if move.current in rows:
                rows[move.current].state = StepState.CURRENT
            task.progress, task.eta_minutes = move.progress, move.eta_minutes
            self.tasks.journal.also("task.updated", task.id)
        return await self._view(task, agent)

    @staticmethod
    def _keep(task: Task, outcome: Outcome) -> None:
        """What the step found goes on the task: fields, the outcome of a check, the result."""
        if outcome.fields:
            # JSONB values are replaced whole. A row with a label the task has takes that row's place.
            rows = {str(row.get("label")): row for row in task.fields}
            rows.update({row["label"]: {**rows.get(row["label"], {}), **row} for row in outcome.fields})
            task.fields = list(rows.values())[:MAX_FIELDS]
        if outcome.validation is not None:
            task.validation = outcome.validation
        if outcome.output is not None:
            task.output = outcome.output

    async def _next_stage(self, task: Task, agent: Agent) -> None:
        """The agent's part is over, and with it a stage of the flow: the next one begins, or the task is
        finished. Nobody is passed over: the task goes to an agent that is switched off too, and waits there."""
        following = task.next_stage
        task.output = self._left_by(task, await self._plan(task))
        self.tasks.close_stage(task)
        if following is None:
            await self._complete(task, agent)
            return
        to = await self.agents.get(self.company_id, following.agent_id)
        assert to is not None  # agents are switched off, never deleted
        await self.tasks.pass_on(task, to, by=HandoffBy.FLOW, stage=following)

    @staticmethod
    def _left_by(task: Task, plan: Plan) -> str | None:
        """What the agent's steps gave, in one text: the result, or what its last step of work says it did."""
        if task.output and task.output.strip():
            return task.output
        worked = {node.id for node in plan.nodes.values() if node.kind in (ACTION, STEP, MESSAGE, CONDITION)}
        said = [step.detail for step in task.steps if step.state is StepState.DONE and step.key in worked]
        return next((detail for detail in reversed(said) if detail), None)

    async def _next_agent(self, task: Task, move: Move) -> Agent | None:
        """Who the task goes to now that this agent's part is over. None: nobody, the task is finished."""
        if move.outcome.hand_to:
            to = await self.agents.get(self.company_id, UUID(move.outcome.hand_to))
            if to is not None and to.enabled and to.id != task.agent_id:
                return to
        # The chain that was planned for the task. An agent that was switched off since is passed over.
        for agent_id in task.route:
            to = await self.agents.get(self.company_id, agent_id)
            if to is not None and to.enabled and to.id != task.agent_id:
                return to
            if to is not None and not to.enabled:
                self.tasks.log(task, f"{to.name} is switched off, so the task did not go there", EventTone.WARNING)
        return None

    async def _complete(self, task: Task, agent: Agent) -> None:
        self.tasks.set_status(task, transition(task.status, Command.COMPLETE))
        # Before the files go up: that reads the task above again, and this one's steps are not read with it.
        left_out = sum(step.state is StepState.SKIPPED for step in task.steps)
        await self.tasks.pass_up(task)
        task.progress, task.eta_minutes, task.route = 100, None, []
        without = f" without {left_out} of its steps" if left_out else ""
        self.tasks.log(task, f"Task completed{without}", EventTone.SUCCESS)
        await self.tasks.journal.record(
            ActivityType.TASK,
            f"{agent.name} completed “{task.title}”{without}",
            topic="task.updated",
            entity_id=task.id,
            outcome=EventTone.SUCCESS,
            agent_id=agent.id,
            task_id=task.id,
        )

    async def ask(self, at: At) -> View | None:
        """The current step needs a person's yes: make the request and wait. ``at.text``: what is asked.

        A step that was approved and now wants to do something the yes did not cover (``at.outcome.gate``)
        asks again: one request per thing that is approved.
        """
        found = await self._task()
        if found is None:
            return None
        task, agent = found
        cursor = self._cursor(task)
        if task.status is TaskStatus.RUNNING and cursor is not None and cursor.key == at.node:
            request = await self.approvals.latest_for_step(task, at.node)
            gate = (at.outcome.gate if at.outcome is not None else None) or {}
            again = request is not None and request.status is ApprovalStatus.APPROVED and bool(gate)
            if request is None or again:
                action = at.text or cursor.label
                stage = task.stage if at.node == LOOK else None
                asks = f"{agent.name}'s workflow asks for a person here."
                if stage is not None and task.flow is not None:
                    asks = f"In the flow “{task.flow.name}” a person looks at what “{stage.name}” left."
                    task.output = self._left_by(task, await self._plan(task))
                reasons = [str(reason) for reason in gate.get("reasons") or []] or [asks]
                self.tasks.set_status(task, transition(task.status, Command.REQUEST_APPROVAL))
                task.eta_minutes = None
                approval = Approval(
                    company_id=self.company_id,
                    ref=await self.approvals.next_ref(self.company_id),
                    task_id=task.id,
                    agent_id=agent.id,
                    node_id=at.node,
                    round=task.round,
                    action=action,
                    reason=reasons[0],
                    reasons=reasons,
                    amount_minor=gate.get("amount_minor"),
                    kind=ActionKind(gate["kind"]) if gate.get("kind") else None,
                    counterparty=gate.get("counterparty"),
                    call=gate.get("call"),
                    approver=Approver(gate.get("approver") or at.approver or Approver.MANAGER),
                    needed=2 if gate.get("needed") == 2 else 1,
                    requested_at=self.tasks.now(),
                )
                await self.approvals.add(approval)
                cursor.detail, cursor.doing = "Waiting for a decision", None
                if at.outcome is not None:
                    # What the step has so far (a message that was written): the person reads it on the task.
                    cursor.detail = at.outcome.detail or cursor.detail
                    self._keep(task, at.outcome)
                self.tasks.log(task, f"Waiting for approval: {action}", EventTone.WARNING)
                await self.tasks.journal.record(
                    ActivityType.APPROVAL,
                    f"{agent.name} asks for approval: “{task.title}”",
                    topic="approval.requested",
                    entity_id=approval.id,
                    outcome=EventTone.WARNING,
                    agent_id=agent.id,
                    task_id=task.id,
                    data={"request": request_facts(approval), "task": {"ref": task.ref, "title": task.title}},
                )
                self.tasks.journal.also("task.updated", task.id)
                await self.notifier.approval_requested(approval, task, agent.name)
        return await self._view(task, agent)

    async def delegate(self, at: At) -> View | None:
        """The agent leads others and gave parts of the work away, or sent reports back, or both: new parts
        become tasks, and the step waits for the reports (``View.reports``). All of it or nothing.

        A task that was paused while the step worked gives nothing out: the step runs again after the resume.
        """
        found = await self._task()
        if found is None:
            return None
        task, agent = found
        cursor = self._cursor(task)
        here = task.status is TaskStatus.RUNNING and cursor is not None and cursor.key == at.node
        if not here or cursor is None or at.outcome is None:
            return await self._view(task, agent)
        pieces, returns = at.outcome.pieces or [], at.outcome.returns or []
        parts = await self._parts(task)
        if await self._reports(cursor) == "waiting" or (pieces and len(parts) > at.outcome.given):
            return await self._view(task, agent)  # this was done already
        # Read before the parts are locked: that reads this task again, without what hangs on it.
        files = list(task.files)
        takers = await self._takers(agent, pieces, set(parts))
        if isinstance(takers, str):
            return await self.fail(At(at.ref, at.node, takers))
        said: list[str] = []
        if returns:
            back = await self._send_back(task, cursor, returns, parts)
            if back is None:
                changed = "The parts of this task changed while their reports were read. Retry the task."
                return await self.fail(At(at.ref, at.node, changed))
            said.append(back)
        if takers:
            said.append(await self._give_out(task, agent, cursor, list(zip(pieces, takers, strict=True)), files))
        cursor.detail, cursor.doing = ". ".join(said), None
        self.tasks.journal.also("task.updated", task.id)
        return await self._view(task, agent)

    async def _parts(self, task: Task) -> dict[UUID, str]:
        """The parts that were given out since the task's steps began, with their references. Those from
        before it was run again belong to no step of it any more."""
        steps = [step.id for step in task.steps]
        query = sa.select(Task.id, Task.ref).where(Task.company_id == self.company_id, Task.parent_step.in_(steps))
        return {row.id: row.ref for row in (await self.session.execute(query)).all()}

    async def _takers(self, agent: Agent, pieces: list[dict[str, Any]], parts: set[UUID]) -> list[Agent] | str:
        """Who does each new part, or why it cannot be given out, as a sentence. Nothing is made yet."""
        takers: list[Agent] = []
        for piece in pieces:
            to = await self.agents.get(self.company_id, UUID(piece["agent"]))
            if to is None or not to.enabled or to.manager_id != agent.id:
                return f"{piece['name']} can no longer be given work by {agent.name}. Retry the task."
            if not {UUID(part) for part in piece.get("after", [])} <= parts:
                return "The parts of this task changed while their reports were read. Retry the task."
            takers.append(to)
        return takers

    async def _give_out(
        self, task: Task, agent: Agent, step: TaskStep, given: list[tuple[dict[str, Any], Agent]], files: list[File]
    ) -> str:
        """Make the parts, and write down which of them wait for which. Answers with a line for the step."""
        made: list[Task] = []
        for piece, to in given:
            part = await self.tasks.create(
                NewTask(
                    title=piece["title"],
                    description=piece["instructions"],
                    agent_id=to.id,
                    priority=task.priority,
                    channel="Hierarchy",
                    category=f"Part of {task.ref}",
                    found=files,
                    parent=task,
                    parent_step=step.id,
                    difficulty=Difficulty(piece["difficulty"]),
                )
            )
            made.append(part)
            self.tasks.log(task, f"{agent.name} gave {to.name} a part: {part.ref} “{part.title}”")
        refs = await self._parts(await self.tasks.tasks.reload(task))
        for (piece, _), part in zip(given, made, strict=True):
            after = [made[index].id for index in piece.get("with", [])] + [UUID(on) for on in piece.get("after", [])]
            for on in dict.fromkeys(after):
                self.session.add(TaskWait(company_id=self.company_id, task_id=part.id, on_id=on))
            if after:
                self.tasks.log(part, f"It builds on {', '.join(refs[on] for on in dict.fromkeys(after))}")
        names = ", ".join(dict.fromkeys(to.name for _, to in given))
        count = f"{len(made)} part{'' if len(made) == 1 else 's'}"
        return f"Split into {count}, for {names}" if len(refs) == len(made) else f"Gave out {count} more, for {names}"

    async def _send_back(
        self, task: Task, step: TaskStep, returns: list[dict[str, str]], parts: dict[UUID, str]
    ) -> str | None:
        """Give parts back to their agents. ``times`` is how often the lead had sent a part back when it read
        the report. A part that a person ended meanwhile stays as it is. What builds on a part that goes back is
        done again after it. Answers with a line for the step, or None when nothing could go back."""
        corrected: list[UUID] = []
        before: list[UUID] = []
        for back in returns:
            part_id = UUID(back["task"])
            part = await self.tasks.tasks.lock(self.company_id, part_id) if part_id in parts else None
            if part is None:
                continue
            if part.sent_back > int(back.get("times", 0)):  # this was done already, and the new report is in
                before.append(part.id)
                continue
            if part.status is not TaskStatus.COMPLETED or part.sent_back >= MOST_CORRECTIONS:
                continue
            to = await self.agents.get(self.company_id, part.agent_id)
            assert to is not None
            part.sent_back += 1
            part.parent_step = step.id  # it may be an earlier step that gave it out: this one waits for it now
            # It was harder than the lead thought: the larger model does it this time.
            part.difficulty = Difficulty.DIFFICULT
            await self.tasks.pass_on(part, to, by=HandoffBy.AGENT, note=back["note"], command=Command.REDO)
            self.tasks.log(
                task,
                f"{part.ref} was sent back to {to.name} ({part.sent_back} of {MOST_CORRECTIONS}): “{back['note']}”",
                EventTone.WARNING,
            )
            corrected.append(part.id)
        if not corrected and not before:
            return None
        said = f"Sent back: {', '.join(parts[part] for part in [*before, *corrected])}"
        again = await self._do_again(task, step, corrected)
        if again:
            said += f". Done again after that: {', '.join(parts[part] for part in again)}"
        return said

    async def _do_again(self, task: Task, step: TaskStep, corrected: list[UUID]) -> list[UUID]:
        """What was built on a part that is being corrected is no longer right to rely on: those parts are
        done again when it has reported, and what builds on them after that. It does not count as a correction
        of theirs. One that a person ended stays as it is."""
        waits = sa.select(TaskWait.on_id, TaskWait.task_id).join(Task, Task.id == TaskWait.task_id)
        rows = (await self.session.execute(waits.where(Task.parent_id == task.id).order_by(TaskWait.task_id))).all()
        again: list[UUID] = []
        reached = list(corrected)
        for on in reached:  # grows while it is gone through
            for part_id in [row.task_id for row in rows if row.on_id == on and row.task_id not in reached]:
                part = await self.tasks.tasks.lock(self.company_id, part_id)
                if part is None or part.status is not TaskStatus.COMPLETED:
                    continue
                to = await self.agents.get(self.company_id, part.agent_id)
                assert to is not None
                part.parent_step = step.id
                await self.tasks.pass_on(part, to, by=HandoffBy.AGENT, command=Command.REDO)
                reached.append(part_id)
                again.append(part_id)
        return again

    async def return_to_stage(self, at: At) -> View | None:
        """The agent of the stage the task is in checked the work of those before it, and it is not right
        (``at.text`` says what must change): it goes back to the stage the flow names. After ``MOST_CORRECTIONS``
        times the task stops instead, and a person decides.

        Done twice it sends back once: the task waits in the queue then. A task that was paused while its agent
        checked stays where it is, and is checked again after the resume.
        """
        found = await self._task()
        if found is None:
            return None
        task, agent = found
        cursor, check = self._cursor(task), task.stage
        here = task.status is TaskStatus.RUNNING and cursor is not None and cursor.key == at.node
        if not here or check is None or check.back_to is None:
            return await self._view(task, agent)
        check.wrong = at.text
        if check.sent_back >= MOST_CORRECTIONS:
            text = f"Still not right after {MOST_CORRECTIONS} corrections. {at.text}"
            return await self.fail(At(at.ref, at.node, text, outcome=Outcome(missing=text, worn_out=True)))
        check.sent_back += 1
        await self.tasks.back_from_check(task, by=HandoffBy.AGENT, note=at.text)
        return await self._view(task, agent)

    async def escalate(self, at: At) -> View | None:
        """Nobody answered the request at this step in the time the step gives: it goes one level up, once."""
        found = await self._task()
        if found is None:
            return None
        task, agent = found
        request = await self.approvals.latest_for_step(task, at.node)
        waits = task.status is TaskStatus.WAITING_APPROVAL and request and request.status is ApprovalStatus.PENDING
        if waits and request is not None and request.escalated_at is None:
            request.escalated_at = self.tasks.now()
            before, request.approver = request.approver, above(request.approver)
            said = (
                f"Nobody answered in 1 day: the request now needs {WHO[request.approver]}"
                if request.approver is not before
                else "Nobody answered in 1 day, and nobody is above the owner: the request still waits"
            )
            self.tasks.log(task, said, EventTone.WARNING)
            await self.tasks.journal.record(
                ActivityType.APPROVAL,
                f"“{task.title}” waited 1 day for approval: {said[said.index(':') + 2 :]}",
                topic="approval.escalated",
                entity_id=request.id,
                outcome=EventTone.WARNING,
                agent_id=agent.id,
                task_id=task.id,
                data={"request": request_facts(request), "before": before.value, "after": request.approver.value},
            )
            self.tasks.journal.also("task.updated", task.id)
            if request.approver is not before:
                await self.notifier.approval_escalated(request, task)
        return await self._view(task, agent)

    async def remind(self, at: At, *, doing: str | None = None) -> View | None:
        """Nobody has answered the request at this step for a while: say so where people look, and tell
        the people who may decide. ``doing`` names this reminder, so each is told once."""
        found = await self._task()
        if found is None:
            return None
        task, agent = found
        request = await self.approvals.latest_for_step(task, at.node)
        if task.status is TaskStatus.WAITING_APPROVAL and request and request.status is ApprovalStatus.PENDING:
            self.tasks.log(task, f"Still waiting for approval: {request.action}", EventTone.WARNING)
            await self.tasks.journal.record(
                ActivityType.APPROVAL,
                f"“{task.title}” still waits for approval",
                topic="task.updated",
                entity_id=task.id,
                outcome=EventTone.WARNING,
                agent_id=agent.id,
                task_id=task.id,
            )
            hours = max(round((self.tasks.now() - request.requested_at).total_seconds() / 3600), 1)
            await self.notifier.approval_reminder(request, task, hours, doing=doing)
        return await self._view(task, agent)

    async def expire(self, at: At) -> View | None:
        """Nobody answered in the time the workflow gives: the request is rejected, and so is the task."""
        found = await self._task()
        if found is None:
            return None
        task, agent = found
        if task.status is TaskStatus.WAITING_APPROVAL:
            reason = at.text or "Nobody answered in time."
            self.tasks.set_status(task, transition(task.status, Command.REJECT))
            for approval in await self.approvals.lock_pending_for_task(self.company_id, task.id):
                approval.status, approval.decided_at = ApprovalStatus.REJECTED, self.tasks.now()
                approval.comment = reason
                self.tasks.journal.also("approval.decided", approval.id)
                await self.notifier.settle(approval_id=approval.id)
            cursor = self._cursor(task)
            if cursor is not None:
                cursor.state, cursor.detail = StepState.FAILED, f"Rejected: {reason[:1].lower()}{reason[1:]}"
            self.tasks.log(task, f"Rejected: {reason[:1].lower()}{reason[1:]}", EventTone.FAILURE)
            await self.tasks.journal.record(
                ActivityType.APPROVAL,
                f"“{task.title}” was rejected: nobody answered in time",
                topic="task.updated",
                entity_id=task.id,
                outcome=EventTone.FAILURE,
                agent_id=agent.id,
                task_id=task.id,
            )
        return await self._view(task, agent)

    async def fail(self, at: At) -> View | None:
        """The current step could not be done. The task waits for a person: to retry it, to go on without the
        step, or to cancel it. ``at.outcome``: nothing broke, but something the step needs is missing."""
        found = await self._task()
        if found is None:
            return None
        task, agent = found
        cursor = self._cursor(task)
        if task.status is TaskStatus.RUNNING and cursor is not None and cursor.key == at.node:
            missing = at.outcome is not None and at.outcome.missing is not None
            self.tasks.set_status(task, transition(task.status, Command.FAIL))
            cursor.state, cursor.detail, cursor.doing = StepState.FAILED, at.text, None
            node = (await self._plan(task)).nodes.get(cursor.key)
            # A person can answer a decision the agent could not make, from the same answers.
            cursor.choices = (node.branches or None) if node is not None and node.kind == CONDITION else None
            task.failure, task.eta_minutes = at.text, None
            if missing:
                worn_out = at.outcome is not None and at.outcome.worn_out
                task.stopped = Stopped.ROUNDS if worn_out else Stopped.MISSING
            if at.outcome is not None:
                self._keep(task, at.outcome)
            tone = EventTone.WARNING if missing else EventTone.FAILURE
            self.tasks.log(task, f"{'Stopped' if missing else 'Failed'} at “{cursor.label}”: {at.text}", tone)
            await self.tasks.journal.record(
                ActivityType.TASK,
                f"{agent.name} needs you for “{task.title}”"
                if missing
                else f"{agent.name} could not finish “{task.title}”",
                topic="task.updated",
                entity_id=task.id,
                outcome=tone,
                agent_id=agent.id,
                task_id=task.id,
            )
            await self.notifier.task_failed(task, agent.name, at.text)
        return await self._view(task, agent)
