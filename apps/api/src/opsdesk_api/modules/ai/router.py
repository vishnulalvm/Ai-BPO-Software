from typing import Annotated

from fastapi import APIRouter, Depends, Request

from opsdesk_api.deps import CompanyContextDep, SessionDep, require
from opsdesk_api.modules.agents.enums import ModelProvider
from opsdesk_api.modules.identity.context import CompanyContext
from opsdesk_api.modules.identity.permissions import Permission

from .schemas import ProviderKeyIn, ProviderOut
from .service import ProviderKeyService, providers_out

router = APIRouter(tags=["ai"])

EditsSettings = Annotated[CompanyContext, Depends(require(Permission.SETTINGS_EDIT))]


@router.get("/providers")
async def list_providers(request: Request, context: CompanyContextDep, session: SessionDep) -> list[ProviderOut]:
    """The AI providers, and whether this company's agents can use each one now."""
    return await providers_out(session, context.company_id, request.app.state.settings)


@router.put("/providers/{provider}/key")
async def save_provider_key(
    provider: ModelProvider, body: ProviderKeyIn, request: Request, context: EditsSettings, session: SessionDep
) -> list[ProviderOut]:
    """Save the company's own API key for a provider, in place of the one saved before.

    The key is stored encrypted and no endpoint answers with it. It is used when the company's AI usage is
    billed as "bring your own key".
    """
    await ProviderKeyService(session, context, request.app.state.vault).save(provider, body.key)
    return await providers_out(session, context.company_id, request.app.state.settings)


@router.delete("/providers/{provider}/key")
async def remove_provider_key(
    provider: ModelProvider, request: Request, context: EditsSettings, session: SessionDep
) -> list[ProviderOut]:
    """Remove the company's own API key for a provider. Nothing happens when none is saved."""
    await ProviderKeyService(session, context, request.app.state.vault).remove(provider)
    return await providers_out(session, context.company_id, request.app.state.settings)
