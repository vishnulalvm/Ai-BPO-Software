from typing import Annotated
from urllib.parse import urlencode
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse

from opsdesk_api.deps import CompanyContextDep, SessionDep, require
from opsdesk_api.modules.identity.context import CompanyContext
from opsdesk_api.modules.identity.permissions import Permission

from .connectors import way_of
from .models import Integration
from .repository import IntegrationRepository
from .schemas import ConnectOut, IntegrationOut
from .service import Connections

router = APIRouter(tags=["integrations"])

ManagesIntegrations = Annotated[CompanyContext, Depends(require(Permission.INTEGRATIONS_MANAGE))]


def connections(request: Request) -> Connections:
    found: Connections = request.app.state.connections
    return found


Connects = Annotated[Connections, Depends(connections)]


def out(integration: Integration, connects: Connections) -> IntegrationOut:
    setup = connects.setup_problem(integration)
    return IntegrationOut.model_validate(integration).model_copy(
        update={"connectable": setup is None, "setup": setup, "way": way_of(integration.kind)}
    )


@router.get("/integrations")
async def list_integrations(
    context: CompanyContextDep, session: SessionDep, connects: Connects
) -> list[IntegrationOut]:
    integrations = await IntegrationRepository(session).list(context.company_id)
    return [out(integration, connects) for integration in integrations]


@router.post("/integrations/{integration_id}/connect")
async def connect_integration(
    integration_id: UUID, context: ManagesIntegrations, session: SessionDep, connects: Connects
) -> ConnectOut:
    """Begin connecting, or connecting again. The answer is the provider's sign-in address: send the
    person's browser there. They come back to Settings, which then shows how it ended. 409 when this kind
    cannot be connected on this server (``setup`` of the integration says why)."""
    return ConnectOut(url=await connects.start(session, context, integration_id))


@router.post("/integrations/{integration_id}/disconnect")
async def disconnect_integration(
    integration_id: UUID, context: ManagesIntegrations, session: SessionDep, connects: Connects
) -> IntegrationOut:
    """End the connection. Its tokens are deleted and the provider is told to forget them. Agents that use
    it say so in their next step that needs it."""
    return out(await connects.disconnect(session, context, integration_id), connects)


@router.get("/oauth/callback", include_in_schema=False)
async def oauth_callback(
    request: Request, connects: Connects, state: str = "", code: str = "", error: str = ""
) -> RedirectResponse:
    """Where a provider sends a person back after its sign-in. It carries no session: ``state`` says who
    began, and only this server could have made it. The person lands in Settings, with how it ended."""
    finished = await connects.finish(state=state, code=code, error=error)
    query = {"section": "integrations", "connect": finished.result}
    if finished.integration_id is not None:
        query["integration"] = str(finished.integration_id)
    return RedirectResponse(f"{connects.settings.web_url}/#/settings?{urlencode(query)}", status_code=303)
