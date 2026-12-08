from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends

from opsdesk_api.core.pagination import DEFAULT_LIMIT, Cursor, Limit, Page
from opsdesk_api.deps import CompanyContextDep, SessionDep, require
from opsdesk_api.modules.identity.context import CompanyContext
from opsdesk_api.modules.identity.permissions import Permission
from opsdesk_api.modules.system.idempotency import IdempotencyDep, Reply
from opsdesk_api.modules.tasks.router import task_change_out
from opsdesk_api.modules.tasks.schemas import TaskChangeOut

from .enums import ApprovalStatus
from .repository import ApprovalRepository
from .schemas import ApprovalOut, DecisionIn
from .service import ApprovalService

router = APIRouter(tags=["approvals"])


@router.get("/approvals")
async def list_approvals(
    context: CompanyContextDep,
    session: SessionDep,
    status: ApprovalStatus | None = None,
    cursor: Cursor = None,
    limit: Limit = DEFAULT_LIMIT,
) -> Page[ApprovalOut]:
    """Approval requests, newest first. Reading is open to every member; deciding needs `approvals.decide`."""
    approvals, next_cursor = await ApprovalRepository(session).page(
        context.company_id, status=status, cursor=cursor, limit=limit
    )
    return Page(items=[ApprovalOut.model_validate(approval) for approval in approvals], next_cursor=next_cursor)


@router.post("/approvals/{approval_id}/decision", response_model=TaskChangeOut)
async def decide_approval(
    approval_id: UUID,
    body: DecisionIn,
    context: Annotated[CompanyContext, Depends(require(Permission.APPROVALS_DECIDE))],
    session: SessionDep,
    idempotency: IdempotencyDep,
) -> Reply:
    """Approve or reject a request. The task moves on in the same step: running again, completed or rejected.

    409 when the request was already decided, or its task no longer waits for approval.
    """

    async def work() -> TaskChangeOut:
        change = await ApprovalService(session, context).decide(
            approval_id, approve=body.decision == "approved", comment=body.comment
        )
        return task_change_out(change)

    return await idempotency.run(work)
