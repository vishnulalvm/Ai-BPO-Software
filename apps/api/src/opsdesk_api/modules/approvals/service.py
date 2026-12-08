from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from opsdesk_api.core.errors import ConflictError, NotFoundError
from opsdesk_api.modules.activity.enums import ActivityType
from opsdesk_api.modules.identity.context import CompanyContext
from opsdesk_api.modules.tasks.enums import EventTone, StepState, TaskStatus
from opsdesk_api.modules.tasks.service import TaskChange, TaskService
from opsdesk_api.modules.tasks.signals import wake_engine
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
        """Approve or reject. The decision and the task's new status are one transaction.

        An approved task is running again, and the workflow engine takes it from the step that waited. A
        rejected task is finished.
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

        who = self.tasks.journal.who
        comment = (comment or "").strip() or None
        note = f": “{comment}”" if comment else ""
        status = transition(task.status, Command.APPROVE if approve else Command.REJECT)

        approval.status = ApprovalStatus.APPROVED if approve else ApprovalStatus.REJECTED
        approval.decided_at = self.tasks.now()
        approval.decided_by = self.context.user.id
        approval.comment = comment

        task.eta_minutes = None
        waiting = next((step for step in task.steps if step.state is StepState.CURRENT), None)
        if waiting is not None:
            # Requests from before the engine name no step: this one is about the step that waited.
            approval.node_id = approval.node_id or waiting.key
            waiting.detail = f"{'Approved' if approve else 'Rejected'} by {who}"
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
        )
        self.tasks.journal.also("task.updated", task.id)
        assert task.status is not TaskStatus.WAITING_APPROVAL
        return TaskChange(await self.tasks.tasks.reload(task), [approval])
