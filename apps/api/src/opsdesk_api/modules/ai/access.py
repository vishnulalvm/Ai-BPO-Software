"""Whether a company's agents can use a provider right now, and with which key.

A company's AI usage is billed in one of two ways (Settings, "Usage and billing"). "Platform-managed": the
calls are made on Opsdesk's own account with the provider, whose key is in the server's environment. "Bring
your own key": on the key the company saved. A provider can also be switched off for the company.
"""

from dataclasses import dataclass, field
from uuid import UUID

import structlog
from sqlalchemy.ext.asyncio import AsyncSession

from opsdesk_api.core.config import Settings
from opsdesk_api.core.secrets import UnreadableSecretError, Vault
from opsdesk_api.modules.agents.enums import ModelProvider
from opsdesk_api.modules.companies.enums import BillingMode
from opsdesk_api.modules.companies.models import CompanySettings
from opsdesk_api.modules.companies.repository import CompanyRepository
from opsdesk_api.modules.companies.service import PROVIDER_NAME

from .enums import KeySource
from .repository import ProviderKeyRepository

log = structlog.get_logger("opsdesk.ai")


@dataclass(frozen=True)
class Access:
    provider: ModelProvider
    key: str = field(repr=False)  # a secret: never in a log line or an error
    source: KeySource


@dataclass(frozen=True)
class NoAccess:
    """Why the provider cannot be used. Written for people: it ends a step's "Not run: …" line."""

    reason: str


@dataclass(frozen=True)
class OverLimit(NoAccess):
    """The company has used the actions its plan includes for the month, and the plan stops there. Unlike
    a provider that is not set up, this ends the task: a run that went on would finish with nothing done."""


def platform_key(settings: Settings, provider: ModelProvider) -> str | None:
    """Opsdesk's own key for the provider, when this server has one."""
    secret = {
        ModelProvider.CLAUDE: settings.anthropic_api_key,
        ModelProvider.OPENAI: settings.openai_api_key,
        ModelProvider.GEMINI: settings.gemini_api_key,
    }[provider]
    return (secret.get_secret_value().strip() or None) if secret else None


def switched_on(company: CompanySettings, provider: ModelProvider) -> bool:
    # The default provider is on unless the company switched it off.
    return bool(company.enabled_providers.get(provider.value, provider is company.default_provider))


async def access_to(
    session: AsyncSession, company_id: UUID, provider: ModelProvider, *, settings: Settings, vault: Vault
) -> Access | NoAccess:
    name = PROVIDER_NAME[provider]
    company = await CompanyRepository(session).get_settings(company_id)
    if company is None or not switched_on(company, provider):
        return NoAccess(f"{name} is switched off for this company. Switch it on in Settings, AI providers")
    if company.billing_mode is BillingMode.MANAGED:
        key = platform_key(settings, provider)
        if key is None:
            return NoAccess(f"Opsdesk has no {name} account on this server yet")
        return Access(provider, key, KeySource.PLATFORM)
    saved = await ProviderKeyRepository(session).get(company_id, provider)
    if saved is None:
        return NoAccess(f"this company has no {name} API key. Add one in Settings, AI providers")
    try:
        return Access(provider, vault.open(saved.sealed), KeySource.COMPANY)
    except UnreadableSecretError:
        log.error("provider_key_unreadable", company_id=str(company_id), provider=provider.value)
        return NoAccess(f"the saved {name} API key can no longer be read. Save it again in Settings, AI providers")
