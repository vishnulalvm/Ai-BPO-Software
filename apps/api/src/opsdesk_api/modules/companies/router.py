from fastapi import APIRouter, status

from opsdesk_api.core.errors import NotFoundError
from opsdesk_api.deps import CompanyContextDep, CurrentUser, SessionDep
from opsdesk_api.modules.identity.router import membership_out
from opsdesk_api.modules.identity.schemas import MembershipOut

from .repository import CompanyRepository
from .schemas import CompanyCreate, CompanyOut
from .service import CompanyService

router = APIRouter(tags=["companies"])


@router.post("/companies", status_code=status.HTTP_201_CREATED)
async def create_company(body: CompanyCreate, user: CurrentUser, session: SessionDep) -> MembershipOut:
    """Create a company. The signed-in user becomes its owner."""
    membership, company = await CompanyService(session).create(user, body.name)
    return membership_out(membership, company)


@router.get("/company")
async def get_company(context: CompanyContextDep, session: SessionDep) -> CompanyOut:
    """The company named by the X-Company-ID header."""
    company = await CompanyRepository(session).get(context.company_id)
    if company is None:  # the membership check passed, so this cannot happen short of a race with deletion
        raise NotFoundError("This company does not exist.")
    return CompanyOut.model_validate(company)
