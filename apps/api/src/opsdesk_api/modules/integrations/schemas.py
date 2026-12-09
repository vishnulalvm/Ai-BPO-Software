from datetime import datetime
from typing import Literal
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
    # Whether it can be connected from here: Opsdesk has a connector for it, and this server is registered
    # with its provider. When not, ``setup`` says why, in a sentence.
    connectable: bool = False
    setup: str | None = None
    # How it is connected: "account" (a person signs in at the provider), "computer" (the company's office
    # computer brings it, see GET /devices), or null when Opsdesk has no connector for it yet.
    way: Literal["account", "computer"] | None = None


class ConnectOut(ApiModel):
    # Send the person's browser here: the provider's own sign-in. They come back to Settings.
    url: str
