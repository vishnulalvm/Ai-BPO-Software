from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from opsdesk_api.core.errors import ConflictError, ForbiddenError, NotFoundError
from opsdesk_api.modules.activity.enums import ActivityType
from opsdesk_api.modules.identity.context import CompanyContext
from opsdesk_api.modules.identity.permissions import ROLE_RANK
from opsdesk_api.modules.notifications.service import Notifier
from opsdesk_api.modules.tasks.enums import EventTone, StepState, TaskStatus
from opsdesk_api.modules.tasks.service import TaskChange, TaskService
from opsdesk_api.modules.tasks.signals import wake_engine
from opsdesk_api.modules.tasks.state import Command, transition

from .enums import ApprovalStatus
from .models import ApprovalDecision
from .repository import ApprovalRepository, request_facts
from .rules import ROLE_OF, WHO

# How much of the task's result an audit entry keeps: what the person deciding could read.
SHOWN_CHARS = 4000


class AlreadyDecidedError(ConflictError):
    code = "already-decided"

    def __init__(self, status: ApprovalStatus) -> None:
        super().__init__(f"This request was already {status.value}. Nothing was changed.", approvalStatus=status.value)


class NotYoursToDecideError(ForbiddenError):
    code = "approver-required"


class ApprovalService:
    def __init__(self, session: AsyncSession, context: CompanyContext) -> None:
        self.context = context
        self.approvals = ApprovalRepository(session)
        self.tasks = TaskService(session, context)

    async def decide(self, approval_id: UUID, *, approve: bool, comment: str | None = None) -> TaskChange:
        """Approve or reject. The decision and the task's new status are one transaction.

        A request names the least role that may decide it and how many people must approve. One rejection
        rejects. With the last approval the task is running again, and the workflow engine takes it from the
        step that waited; until then it waits. A rejected task is finished.
        """
        company_id = self.context.company_id
        found = await self.approvals.get(company_id, approval_id)
        if found is None:
            raise NotFoundError("This approval request does not exist.")
        # The task first, then the request: the same order as cancelling a task, so the two cannot deadlock.
        task = await self.tasks.locked(found.task_id)
        approval = await self.approvals.lock(company_id, approval_id)
        if approval is None:  # pragma: no cover (deleted between the two statements)
            raise NotFoundError("This approval request does not exist.")
        if approval.status is not ApprovalStatus.PENDING:
            raise AlreadyDecidedError(approval.status)
        if ROLE_RANK[self.context.role] < ROLE_RANK[ROLE_OF[approval.approver]]:
            raise NotYoursToDecideError(
                f"This request needs {WHO[approval.approver]} to decide. Your role is {self.context.role.value}.",
                approver=approval.approver.value,
            )
        me = self.context.user.id
        mine = next((decision for decision in approval.decisions if decision.user_id == me), None)
        if mine is not None and approve:
            raise ConflictError(
                "You have approved this request already. It needs a second person.", approvalStatus="pending"
            )

        who = self.tasks.journal.who
        comment = (comment or "").strip() or None
        note = f": “{comment}”" if comment else ""
        now = self.tasks.now()
        shown = {
            "request": request_facts(approval),
            "task": {"ref": task.ref, "title": task.title, "result": (task.output or "")[:SHOWN_CHARS] or None},
            "decision": "approved" if approve else "rejected",
            "comment": comment,
        }
        if mine is not None:
            # Someone who approved and now rejects: their one answer changes.
            mine.approved, mine.comment, mine.decided_at = False, comment, now
        else:
            approval.decisions.append(
                ApprovalDecision(
                    company_id=company_id, user_id=me, name=who, approved=approve, comment=comment, decided_at=now
                )
            )
        said_yes = sum(1 for decision in approval.decisions if decision.approved)
        if approve and said_yes < approval.needed:
            # The first of two. The task waits on.
            left = approval.needed - said_yes
            self.tasks.log(
                task,
                f"Approved by {who}{note}. {left} more approval{'' if left == 1 else 's'} needed",
                EventTone.INFO,
            )
            task.updated_at = now
            await self.tasks.journal.record(
                ActivityType.APPROVAL,
                f"{who} approved “{task.title}”. It needs a second person",
                topic="approval.updated",
                entity_id=approval.id,
                agent_id=approval.agent_id,
                task_id=task.id,
                data=shown,
            )
            self.tasks.journal.also("task.updated", task.id)
            await self.tasks.session.flush()
            # The others who may decide hear that it now waits for one of them.
            await Notifier(self.tasks.session, company_id).approval_second(approval, task, who)
            return TaskChange(await self.tasks.tasks.reload(task), [approval])

        status = transition(task.status, Command.APPROVE if approve else Command.REJECT)
        approval.status = ApprovalStatus.APPROVED if approve else ApprovalStatus.REJECTED
        approval.decided_at = now
        approval.decided_by = me
        approval.comment = comment

        task.eta_minutes = None
        waiting = next((step for step in task.steps if step.state is StepState.CURRENT), None)
        people = " and ".join(decision.name for decision in approval.decisions if decision.approved)
        by = people if approve else who
        if waiting is not None:
            # Requests from before the engine name no step: this one is about the step that waited.
            approval.node_id = approval.node_id or waiting.key
            waiting.detail = f"{'Approved' if approve else 'Rejected'} by {by}"
            if not approve:
                waiting.state = StepState.FAILED
        tone = EventTone.SUCCESS if approve else EventTone.FAILURE
        self.tasks.log(task, f"{'Approved' if approve else 'Rejected'} by {who}{note}", tone)
        self.tasks.set_status(task, status)
        wake_engine(self.tasks.session, task)

        await self.tasks.journal.record(
            ActivityType.APPROVAL,
            f"{who} {approval.status.value} “{task.title}”",
            topic="approval.decided",
            entity_id=approval.id,
            outcome=tone,
            agent_id=approval.agent_id,
            task_id=task.id,
            data=shown,
        )
        self.tasks.journal.also("task.updated", task.id)
        # Nobody else needs to look at it now, and an email about it that still waits is not sent.
        await Notifier(self.tasks.session, company_id).settle(approval_id=approval.id)
        assert task.status is not TaskStatus.WAITING_APPROVAL
        return TaskChange(await self.tasks.tasks.reload(task), [approval])
