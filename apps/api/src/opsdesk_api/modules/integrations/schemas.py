from datetime import datetime
from uuid import UUID

from opsdesk_api.core.schemas import ApiModel

from .enums import IntegrationKind, IntegrationStatus


class IntegrationOut(ApiModel):
    id: UUID
    kind: IntegrationKind
    name: str
    description: str
    status: IntegrationStatus
    # The connected account, e.g. a mailbox address. Never a credential.
    account: str | None
    last_sync_at: datetime | None
    note: str | None
    # What the connection may do, in words.
    permissions: list[str]
