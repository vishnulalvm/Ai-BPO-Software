from fastapi import APIRouter

from opsdesk_api.core.pagination import DEFAULT_LIMIT, Cursor, Limit, Page
from opsdesk_api.deps import CompanyContextDep, SessionDep

from .repository import ActivityRepository
from .schemas import ActivityEventOut

router = APIRouter(tags=["activity"])


@router.get("/activity")
async def list_activity(
    context: CompanyContextDep, session: SessionDep, cursor: Cursor = None, limit: Limit = DEFAULT_LIMIT
) -> Page[ActivityEventOut]:
    """What happened in the company, newest first."""
    events, next_cursor = await ActivityRepository(session).page(context.company_id, cursor=cursor, limit=limit)
    return Page(items=[ActivityEventOut.model_validate(event) for event in events], next_cursor=next_cursor)
