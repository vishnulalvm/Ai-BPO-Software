from typing import Annotated
from uuid import UUID

from pydantic import StringConstraints

from opsdesk_api.core.schemas import ApiModel


class CompanyOut(ApiModel):
    id: UUID
    slug: str
    name: str
    industry: str
    location: str
    timezone: str
    currency: str
    locale: str


class CompanyCreate(ApiModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=120)]
