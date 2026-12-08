from fastapi import APIRouter

from opsdesk_api.core.pagination import DEFAULT_LIMIT, Cursor, Limit, Page
from opsdesk_api.deps import CompanyContextDep, SessionDep

from .enums import ApprovalStatus
from .repository import ApprovalRepository
from .schemas import ApprovalOut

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
