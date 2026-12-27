from datetime import datetime
from typing import Annotated
from uuid import UUID

from pydantic import Field, SecretStr, StringConstraints

from opsdesk_api.core.schemas import ApiInput, ApiModel

from .enums import ServerAccess, ServerStatus, ToolUse

Name = Annotated[str, StringConstraints(min_length=1, max_length=60)]
HeaderName = Annotated[str, StringConstraints(min_length=1, max_length=60, pattern=r"^[A-Za-z0-9-]+$")]


class ServerToolOut(ApiModel):
    # What the server calls it.
    name: str
    title: str
    description: str
    # What the company said about it.
    use: ToolUse
    # The server's own word for it that the tool changes nothing. A hint: a new tool counts as changing
    # something until a person says otherwise.
    reads: bool
    # The server describes the tool otherwise than when a person last said what agents may do with it. It is
    # off until someone says so again.
    changed: bool


class ServerOut(ApiModel):
    id: UUID
    name: str
    # Where it is. Never the whole address, which can hold a key.
    host: str
    access: ServerAccess
    status: ServerStatus
    # Why it needs attention.
    note: str | None
    tools: list[ServerToolOut]
    # Tools the server offers that agents cannot be given, by name. Only in the answer to a look at the server.
    left_out: list[str] = Field(default_factory=list)
    # The agents that have it.
    agent_ids: list[UUID]
    # When someone last looked at what it offers.
    checked_at: datetime | None
    # Goes up with every saved edit. Send it back with PATCH /mcp-servers/{id}.
    version: int


class ServerList(ApiModel):
    items: list[ServerOut]
    # How many servers a company may have, and how many tools of one server agents may be given.
    limit: int
    tools_limit: int


class ServerCreate(ApiInput):
    # The server's web address, as its maker gives it: "https://mcp.example.com/mcp".
    address: Annotated[SecretStr, Field(min_length=1, max_length=2000)]
    # Left out: what the server calls itself.
    name: Name | None = None
    # A key or token, for a server that asks for one. It is encrypted and never shown again.
    key: Annotated[SecretStr, Field(min_length=1, max_length=4000)] | None = None
    # The request header the key goes in. Left out: "Authorization", as a bearer token.
    header: HeaderName | None = None


class ServerUpdate(ApiInput):
    """Only what is sent changes."""

    # The server's version when you read it. 409 when someone saved an edit since.
    version: int
    name: Name | None = None
    # What agents may do with its tools, by the server's names for them. Tools that are not named stay as they are.
    uses: dict[str, ToolUse] | None = Field(default=None, max_length=200)
    # A new key in place of the one before, or in place of a sign-in.
    key: Annotated[SecretStr, Field(min_length=1, max_length=4000)] | None = None
    header: HeaderName | None = None


class SignInOut(ApiModel):
    # The server's sign-in page, for the person to open. It works once, for half an hour.
    url: str
    # Where that page is, for the person to read before they open it.
    host: str


class SignInAnswer(ApiInput):
    # What the sign-in service sent back: the part of the address after "/oauth/mcp/", with everything in it.
    answer: Annotated[SecretStr, Field(min_length=1, max_length=8000)]
