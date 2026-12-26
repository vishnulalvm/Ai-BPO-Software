from datetime import datetime
from typing import Any
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from opsdesk_api.core.db import Base, IdMixin, TenantMixin, TimestampMixin, VersionMixin, enum_column

from .enums import ServerAccess, ServerStatus


class McpServer(IdMixin, TenantMixin, TimestampMixin, VersionMixin, Base):
    """An MCP server the company added: another system's own set of tools for AI agents, at a web address.

    ``address`` and ``secret`` are encrypted (``core.secrets.Vault``): an address can hold a key, and no
    endpoint answers with either. People see the ``host``.

    ``tools`` is what the server offered when a person last looked, as ``Offered`` rows
    (``modules/mcp/offered.py``), each with what the company said about it (``ToolUse``). Agents are given
    these and nothing else: a tool that the server adds or changes later is not theirs until a person has
    looked again.
    """

    __tablename__ = "mcp_servers"
    __table_args__ = (sa.UniqueConstraint("company_id", "name"), sa.UniqueConstraint("company_id", "prefix"))

    name: Mapped[str]
    # What its tools' names begin with where a model sees them: "linear". It never changes.
    prefix: Mapped[str] = mapped_column(sa.String(24))
    host: Mapped[str]
    address: Mapped[str] = mapped_column(deferred=True, deferred_raiseload=True)
    access: Mapped[ServerAccess] = mapped_column(enum_column(ServerAccess, "access"))
    # With a key: the request header it goes in, and the header's whole value, encrypted.
    header: Mapped[str | None]
    secret: Mapped[str | None] = mapped_column(deferred=True, deferred_raiseload=True)
    status: Mapped[ServerStatus] = mapped_column(enum_column(ServerStatus, "status"))
    # Why it needs attention, in words for people.
    note: Mapped[str | None]
    tools: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, default=list, server_default="[]", deferred=True, deferred_raiseload=True
    )
    checked_at: Mapped[datetime | None]
    created_by_id: Mapped[UUID | None] = mapped_column(sa.ForeignKey("users.id", ondelete="SET NULL"))


class McpSignIn(IdMixin, TenantMixin, Base):
    """What the MCP library keeps about signing in at a company's servers: tokens, Opsdesk's registration
    with a server's sign-in service, and sign-ins that are under way (``modules/mcp/signins.py``).

    ``value`` is encrypted. The library names the rows (``key``) and says when one is over.
    """

    __tablename__ = "mcp_sign_ins"
    __table_args__ = (sa.UniqueConstraint("company_id", "key"),)

    # NULL for a sign-in that is under way: the library does not say which server it is for.
    server_id: Mapped[UUID | None] = mapped_column(sa.ForeignKey("mcp_servers.id", ondelete="CASCADE"), index=True)
    key: Mapped[str] = mapped_column(sa.String(200))
    value: Mapped[str]
    expires_at: Mapped[datetime | None]
