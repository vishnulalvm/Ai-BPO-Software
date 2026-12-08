import re
import secrets

import structlog
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from opsdesk_api.core.db import set_rls_context
from opsdesk_api.core.errors import ConflictError
from opsdesk_api.core.ids import uuid7
from opsdesk_api.modules.agents.enums import ModelProvider
from opsdesk_api.modules.identity.enums import Role
from opsdesk_api.modules.identity.models import Membership, User

from .enums import BillingMode
from .models import Company, CompanySettings

log = structlog.get_logger("opsdesk.companies")
_SLUG_ATTEMPTS = 4


def slugify(name: str) -> str:
    """ "Om Sai Hardware Pvt. Ltd." → "om-sai-hardware-pvt-ltd". Names without Latin letters give "company"."""
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:48].strip("-") or "company"


class CompanyService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create(self, user: User, name: str) -> tuple[Membership, Company]:
        """Create a company with default settings and make the user its owner."""
        base = slugify(name)
        for attempt in range(_SLUG_ATTEMPTS):
            # Other companies' slugs are invisible to this user, so uniqueness is found out by trying.
            slug = base if attempt == 0 else f"{base}-{secrets.token_hex(2)}"
            company = Company(id=uuid7(), slug=slug, name=name)
            # Rows may only be written for the company in the request context. A new company starts as its own.
            await set_rls_context(self.session, company_id=company.id)
            try:
                async with self.session.begin_nested():
                    self.session.add(company)
                    await self.session.flush()
            except IntegrityError as error:
                if "uq_companies_slug" not in str(error.orig):
                    raise
                continue
            membership = Membership(user_id=user.id, company_id=company.id, role=Role.OWNER)
            settings = CompanySettings(
                company_id=company.id, default_provider=ModelProvider.CLAUDE, billing_mode=BillingMode.MANAGED
            )
            self.session.add_all([membership, settings])
            await self.session.flush()
            log.info("company_created", company_id=str(company.id), user_id=str(user.id))
            return membership, company
        raise ConflictError("Could not find a free address for this company name. Try a different name.")
