from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from opsdesk_api.core.errors import ConflictError, NotFoundError
from opsdesk_api.modules.activity.enums import ActivityType
from opsdesk_api.modules.identity.context import CompanyContext
from opsdesk_api.modules.tasks.enums import EventTone, StepState, TaskStatus
from opsdesk_api.modules.tasks.service import TaskChange, TaskService, advance, progress_of
from opsdesk_api.modules.tasks.state import Command, transition

from .enums import ApprovalStatus
from .repository import ApprovalRepository


class AlreadyDecidedError(ConflictError):
    code = "already-decided"

    def __init__(self, status: ApprovalStatus) -> None:
        super().__init__(f"This request was already {status.value}. Nothing was changed.", approvalStatus=status.value)


class ApprovalService:
    def __init__(self, session: AsyncSession, context: CompanyContext) -> None:
        self.context = context
        self.approvals = ApprovalRepository(session)
        self.tasks = TaskService(session, context)

    async def decide(self, approval_id: UUID, *, approve: bool, comment: str | None = None) -> TaskChange:
        """Approve or reject, and move the task on: the decision and the task change are one transaction."""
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

        who = self.tasks.journal.who
        comment = (comment or "").strip() or None
        note = f": “{comment}”" if comment else ""
        status = transition(task.status, Command.APPROVE if approve else Command.REJECT)

        approval.status = ApprovalStatus.APPROVED if approve else ApprovalStatus.REJECTED
        approval.decided_at = self.tasks.now()
        approval.decided_by = self.context.user.id
        approval.comment = comment

        if approve:
            self.tasks.log(task, f"Approved by {who}{note}", EventTone.SUCCESS)
            if advance(task.steps, self.tasks.now()):
                # The approved action was the last step.
                status = transition(status, Command.COMPLETE)
                task.progress, task.eta_minutes = 100, None
                task.output = task.output or "Completed after approval."
                self.tasks.log(task, "Task completed", EventTone.SUCCESS)
            else:
                task.progress, task.eta_minutes = progress_of(task.steps), 3
        else:
            task.eta_minutes = None
            for step in task.steps:
                if step.state is StepState.CURRENT:
                    step.state, step.detail = StepState.FAILED, f"Rejected by {who}"
            self.tasks.log(task, f"Rejected by {who}{note}", EventTone.FAILURE)
        self.tasks.set_status(task, status)

        await self.tasks.journal.record(
            ActivityType.APPROVAL,
            f"{who} {approval.status.value} “{task.title}”",
            topic="approval.decided",
            entity_id=approval.id,
            outcome=EventTone.SUCCESS if approve else EventTone.FAILURE,
            agent_id=approval.agent_id,
            task_id=task.id,
        )
        self.tasks.journal.also("task.updated", task.id)
        assert task.status is not TaskStatus.WAITING_APPROVAL
        return TaskChange(await self.tasks.tasks.reload(task), [approval])
