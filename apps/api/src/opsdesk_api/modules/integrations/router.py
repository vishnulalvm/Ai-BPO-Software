from fastapi import APIRouter

from opsdesk_api.deps import CompanyContextDep, SessionDep

from .repository import IntegrationRepository
from .schemas import IntegrationOut

router = APIRouter(tags=["integrations"])


@router.get("/integrations")
async def list_integrations(context: CompanyContextDep, session: SessionDep) -> list[IntegrationOut]:
    integrations = await IntegrationRepository(session).list(context.company_id)
    return [IntegrationOut.model_validate(integration) for integration in integrations]
