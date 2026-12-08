from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from opsdesk_api.core.config import Settings
from opsdesk_api.core.errors import NotFoundError
from opsdesk_api.core.secrets import Vault
from opsdesk_api.modules.activity.enums import ActivityType
from opsdesk_api.modules.activity.service import Journal
from opsdesk_api.modules.agents.enums import ModelProvider
from opsdesk_api.modules.companies.enums import BillingMode
from opsdesk_api.modules.companies.repository import CompanyRepository
from opsdesk_api.modules.companies.service import PROVIDER_NAME
from opsdesk_api.modules.identity.context import CompanyContext

from .access import platform_key, switched_on
from .models import ProviderKey
from .repository import ProviderKeyRepository
from .schemas import ProviderOut

HINT_LENGTH = 4


async def providers_out(session: AsyncSession, company_id: UUID, settings: Settings) -> list[ProviderOut]:
    """Every provider, with whether this company's agents can use it now."""
    company = await CompanyRepository(session).get_settings(company_id)
    if company is None:  # created together with the company
        raise NotFoundError("This company has no settings.")
    saved = {key.provider: key for key in await ProviderKeyRepository(session).list(company_id)}
    out = []
    for provider in ModelProvider:
        key, name = saved.get(provider), PROVIDER_NAME[provider]
        if not switched_on(company, provider):
            problem = f"{name} is switched off."
        elif company.billing_mode is BillingMode.MANAGED and platform_key(settings, provider) is None:
            problem = f"Opsdesk has no {name} account on this server yet."
        elif company.billing_mode is BillingMode.BYOK and key is None:
            problem = f"Add your {name} API key."
        else:
            problem = None
        out.append(
            ProviderOut(
                provider=provider,
                has_key=key is not None,
                key_hint=key.hint if key else None,
                key_saved_at=key.updated_at if key else None,
                ready=problem is None,
                problem=problem,
            )
        )
    return out


class ProviderKeyService:
    """Saving and removing a company's own API keys. Callers have checked ``settings.edit``."""

    def __init__(self, session: AsyncSession, context: CompanyContext, vault: Vault) -> None:
        self.session = session
        self.context = context
        self.vault = vault
        self.keys = ProviderKeyRepository(session)
        self.journal = Journal(session, context)

    async def _note(self, message: str) -> None:
        # The settings screen shows the keys: its topic makes other open windows read them again.
        await self.journal.record(
            ActivityType.SYSTEM,
            f"{self.journal.who} {message}",
            topic="settings.updated",
            entity_id=self.context.company_id,
        )

    async def save(self, provider: ModelProvider, key: str) -> None:
        sealed, hint = self.vault.seal(key), key[-HINT_LENGTH:]
        row = await self.keys.get(self.context.company_id, provider, lock=True)
        if row is None:
            await self.keys.add(
                ProviderKey(
                    company_id=self.context.company_id,
                    provider=provider,
                    sealed=sealed,
                    hint=hint,
                    saved_by=self.context.user.id,
                )
            )
            await self._note(f"saved an API key for {PROVIDER_NAME[provider]}")
        else:
            row.sealed, row.hint, row.saved_by = sealed, hint, self.context.user.id
            await self._note(f"replaced the API key for {PROVIDER_NAME[provider]}")

    async def remove(self, provider: ModelProvider) -> None:
        row = await self.keys.get(self.context.company_id, provider, lock=True)
        if row is not None:
            await self.keys.delete(row)
            await self._note(f"removed the API key for {PROVIDER_NAME[provider]}")
