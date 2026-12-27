"""The MCP servers a company added: adding one, saying what agents may do with it, signing in, removing it.

An MCP server is somebody else's program at a web address, with tools made for AI agents. Opsdesk connects
to servers over the web only. It starts none: a server that runs as a command would run on Opsdesk's own
machine, with whatever that machine may do.

``Servers`` is made once per process and is what the runtime uses (``runtime/servers.py``): it opens the
sealed address, shows the server who is asking, and says so when a server stops accepting that.
``ServerService`` is a person's side. Callers have checked ``integrations.manage``. Nothing is asked of a
server while a transaction is open: a slow one would hold a connection to the database, and the sign-in
store writes in transactions of its own.
"""

import builtins
import contextlib
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID

import httpx2
import sqlalchemy as sa
import structlog
from mcp.client.oauth import (
    AuthorizationFailedError,
    OAuthError,
    OAuthUnavailableError,
    PreRegistrationRequiredError,
)
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import undefer

from opsdesk_api.core.config import Settings
from opsdesk_api.core.db import Database, check_version, utcnow
from opsdesk_api.core.errors import ConflictError, InvalidError, NotFoundError, UnavailableError
from opsdesk_api.core.ids import uuid7
from opsdesk_api.core.secrets import UnreadableSecretError, Vault
from opsdesk_api.modules.activity.enums import ActivityType
from opsdesk_api.modules.activity.service import Journal
from opsdesk_api.modules.agents.models import AgentServer
from opsdesk_api.modules.identity.context import CompanyContext, EngineContext
from opsdesk_api.modules.notifications.service import Notifier
from opsdesk_api.modules.tasks.enums import EventTone

from .calls import Calls, DeclinedError, Found, Said, ServerCallError, SignInNeededError, Target, UnreachableError
from .enums import ServerAccess, ServerStatus, ToolUse
from .models import McpServer
from .net import Way
from .offered import ON_AT_MOST, Offered, offer, prefix_of
from .schemas import ServerCreate, ServerOut, ServerToolOut, ServerUpdate, SignInOut
from .signins import SignIns

log = structlog.get_logger("opsdesk.mcp")

MAX_SERVERS = 20
_SCHEME = re.compile(r"(?i)(bearer|basic|token|apikey|key)\s+\S")
# Headers that are the connection's own business. A key does not go there.
_NOT_FOR_KEYS = re.compile(r"(?i)host|connection|content-.*|transfer-.*|accept.*|cookie|mcp-.*|user-agent|te|upgrade")
_LOST = "{name} does not accept Opsdesk's sign-in any more. Sign in again, or give it a new key."


def tools_of(server: McpServer) -> list[Offered]:
    return [Offered.model_validate(tool) for tool in server.tools]


async def servers_of(session: AsyncSession, company_id: UUID, agent_id: UUID) -> Sequence[McpServer]:
    """The servers an agent has, with what they offer, always in the same order."""
    query = (
        sa.select(McpServer)
        .join(AgentServer, AgentServer.server_id == McpServer.id)
        .where(McpServer.company_id == company_id, AgentServer.agent_id == agent_id)
        .options(undefer(McpServer.tools))
        .order_by(McpServer.prefix)
    )
    return (await session.scalars(query)).all()


@dataclass(frozen=True)
class Address:
    """A server's web address, checked."""

    whole: str
    host: str

    @classmethod
    def of(cls, text: str, *, anywhere: bool) -> "Address":
        """``anywhere``: local development, where a server may be on this computer, without encryption."""

        def wrong(why: str) -> InvalidError:
            return InvalidError(why, field="address")

        text = text.strip()
        try:
            parts, url = urlsplit(text), httpx2.URL(text)
            port = parts.port
        except (ValueError, httpx2.InvalidURL):
            raise wrong("This is not a web address.") from None
        if parts.scheme not in ("https", "http") or not parts.hostname or re.search(r"[\s\\]", text):
            raise wrong("Give the server's web address, which begins with https://.")
        if parts.scheme == "http" and not anywhere:
            raise wrong("The address must begin with https://: over http:// anybody on the way could read along.")
        if "@" in parts.netloc or parts.fragment:
            raise wrong("Leave names, passwords and # out of the address. A key has a box of its own.")
        return cls(str(url), f"{url.host}:{port}" if port else url.host)


def header_for(key: str, header: str | None) -> tuple[str, str]:
    """The request header a key goes in, and the whole value."""
    key = key.strip()
    if not key or not key.isascii() or not key.isprintable():
        raise InvalidError("This key has characters a key cannot have. Copy it again.", field="key")
    if header is None or header.lower() == "authorization":
        return "Authorization", key if _SCHEME.match(key) else f"Bearer {key}"
    if _NOT_FOR_KEYS.fullmatch(header):
        raise InvalidError("A key cannot go in this header. The server's guide names the right one.", field="header")
    return header, key


class Servers:
    def __init__(self, db: Database, settings: Settings, vault: Vault, way: Way | None = None) -> None:
        self.db, self.settings, self.vault = db, settings, vault
        self.calls = Calls(settings, way)
        self.signins = SignIns(db, vault, settings.web_url, self.calls.http)

    def target(self, server: McpServer) -> Target:
        """How to reach a server that was read with its secrets."""
        try:
            address = self.vault.open(server.address)
            secret = self.vault.open(server.secret) if server.secret else None
        except UnreadableSecretError:
            raise SignInNeededError(
                f"What Opsdesk kept to reach {server.name} cannot be read any more. Remove the server and add it again."
            ) from None
        if server.access is ServerAccess.KEY and secret is not None:
            return Target(server.name, address, headers={server.header or "Authorization": secret})
        if server.access is ServerAccess.SIGN_IN:
            return Target(server.name, address, auth=self.signins.auth(server.company_id, server.id, address))
        return Target(server.name, address)

    async def call(self, company_id: UUID, server_id: UUID, tool: str, args: Mapping[str, Any]) -> Said:
        """One call of one tool, for an agent. Raises ``ServerCallError``."""
        async with self.db.acting_for(company_id) as session:
            server = await session.scalar(_with_secrets(company_id, server_id))
        if server is None:
            raise UnreachableError("The company removed this server.")
        try:
            return await self.calls.call(self.target(server), tool, args)
        except SignInNeededError:
            note = _LOST.format(name=server.name)
            await self.needs_attention(company_id, server_id, note)
            raise SignInNeededError(note) from None

    async def needs_attention(self, company_id: UUID, server_id: UUID, note: str) -> None:
        """Say on the server that it stopped working, once, where the people who can put it right see it."""
        async with self.db.acting_for(company_id) as session:
            server = await session.scalar(
                sa.select(McpServer)
                .where(McpServer.company_id == company_id, McpServer.id == server_id)
                .with_for_update(key_share=True)
            )
            if server is None or (server.status is ServerStatus.ATTENTION and server.note == note):
                return
            server.status, server.note = ServerStatus.ATTENTION, note
            await Journal(session, EngineContext(company_id=company_id, name="Opsdesk")).record(
                ActivityType.INTEGRATION,
                note,
                topic="server.attention",
                entity_id=server.id,
                outcome=EventTone.WARNING,
            )
            await Notifier(session, company_id).server_attention(
                server.id, f"{server.name} needs attention", note, day=utcnow().date()
            )


def _with_secrets(company_id: UUID, server_id: UUID) -> sa.Select[McpServer]:
    return (
        sa.select(McpServer)
        .where(McpServer.company_id == company_id, McpServer.id == server_id)
        .options(undefer(McpServer.address), undefer(McpServer.secret), undefer(McpServer.tools))
        .execution_options(populate_existing=True)
    )


class ServerService:
    def __init__(self, session: AsyncSession, context: CompanyContext, servers: Servers) -> None:
        self.session = session
        self.context = context
        self.company_id = context.company_id
        self.servers = servers
        self.journal = Journal(session, context)

    # Reading

    async def list(self) -> list[ServerOut]:
        query = (
            sa.select(McpServer)
            .where(McpServer.company_id == self.company_id)
            .options(undefer(McpServer.tools))
            .order_by(sa.func.lower(McpServer.name), McpServer.id)
        )
        servers = (await self.session.scalars(query)).all()
        given = await self._given()
        return [_out(server, given.get(server.id, [])) for server in servers]

    async def _given(self) -> dict[UUID, builtins.list[UUID]]:
        """Which agents have which server."""
        query = sa.select(AgentServer.server_id, AgentServer.agent_id).where(AgentServer.company_id == self.company_id)
        given: dict[UUID, builtins.list[UUID]] = {}
        for server_id, agent_id in (await self.session.execute(query.order_by(AgentServer.agent_id))).all():
            given.setdefault(server_id, []).append(agent_id)
        return given

    async def _answer(self, server: McpServer, left_out: "Sequence[str]" = ()) -> ServerOut:
        return _out(server, (await self._given()).get(server.id, []), left_out)

    async def _server(self, server_id: UUID, *, lock: bool = False) -> McpServer:
        query = _with_secrets(self.company_id, server_id)
        # ``key_share``: the sign-in store adds rows that point here, in transactions of its own.
        server = await self.session.scalar(query.with_for_update(key_share=True) if lock else query)
        if server is None:
            raise NotFoundError("This MCP server is not here any more.")
        return server

    # Adding

    async def create(self, data: ServerCreate) -> ServerOut:
        """Look at the server, then keep it with what it offers. One that wants a sign-in is kept too, and
        waits for it. One that cannot be used is not kept: the person is told why."""
        address = Address.of(data.address.get_secret_value(), anywhere=self.servers.settings.mcp_anywhere)
        header, secret = header_for(data.key.get_secret_value(), data.header) if data.key else (None, None)
        names = await self._names()
        if len(names) >= MAX_SERVERS:
            raise ConflictError(f"A company has {MAX_SERVERS} MCP servers at most. Remove one first.")
        if data.name is not None:
            self._check_name(data.name, names)
        await self.session.commit()

        server_id = uuid7()
        called = data.name or address.host
        found: Found | None = None
        try:
            found = await self.servers.calls.look(
                Target(called, address.whole, headers={header: secret} if header and secret else {})
            )
        except SignInNeededError as error:
            if secret is not None:
                raise InvalidError(f"{called} does not accept this key.", field="key") from error
            if not await self._signs_in(server_id, address.whole):
                raise InvalidError(
                    f"{called} asks for a key. Make one in your account there and paste it here.", field="key"
                ) from error
        except ServerCallError as error:
            raise InvalidError(str(error), field="address") from error

        names = await self._names()
        taken = {row.prefix for row in names}
        name = data.name or _free(" ".join(((found.name if found else None) or address.host).split())[:60], names)
        prefix = prefix_of(name, taken)
        tools, left_out = offer(found.tools, prefix) if found else ([], [])
        server = McpServer(
            id=server_id,
            company_id=self.company_id,
            name=name,
            prefix=prefix,
            host=address.host,
            address=self.servers.vault.seal(address.whole),
            access=ServerAccess.KEY if secret else ServerAccess.NONE if found else ServerAccess.SIGN_IN,
            header=header,
            secret=self.servers.vault.seal(secret) if secret else None,
            status=ServerStatus.CONNECTED if found else ServerStatus.SIGN_IN,
            note=None,
            tools=[tool.model_dump(mode="json") for tool in tools],
            checked_at=utcnow() if found else None,
            created_by_id=self.context.user.id,
        )
        self.session.add(server)
        await self.session.flush()
        await self._record(f"added the MCP server “{name}” ({address.host})", "server.created", server, _facts(server))
        return await self._answer(server, left_out)

    async def _signs_in(self, server_id: UUID, address: str) -> bool:
        """Whether a person can sign in at this server through Opsdesk: it says where, and lets a program
        register itself there. A server that says nothing about signing in may still have its sign-in at the
        places the first version of the protocol fixed, and the library then assumes it does; so those are
        tried. Without that, one that only takes a key would send people to a page that is not there."""
        try:
            found = await self.servers.signins.auth(self.company_id, server_id, address).discover()
        except OAuthUnavailableError as error:
            raise UnavailableError("The server's sign-in does not answer right now. Try again in a minute.") from error
        except OAuthError:
            return False
        register = found.authorization_server.registration_endpoint
        if register is None:
            return False
        url = httpx2.URL(address)
        if register != str(url.copy_with(raw_path=b"/register")):
            return True
        try:
            async with self.servers.calls.http() as http, http.stream("POST", register, json={}) as answer:
                kind = answer.headers.get("Content-Type", "")
                return answer.status_code not in (404, 405) and "json" in kind
        except httpx2.HTTPError:
            return False

    async def _names(self) -> "Sequence[Any]":
        query = sa.select(McpServer.id, McpServer.name, McpServer.prefix)
        return (await self.session.execute(query.where(McpServer.company_id == self.company_id))).all()

    @staticmethod
    def _check_name(name: str, names: "Sequence[Any]", *, except_id: UUID | None = None) -> None:
        if any(row.name.casefold() == name.casefold() and row.id != except_id for row in names):
            raise InvalidError(f"Another MCP server is already called {name}. Choose a different name.", field="name")

    async def _record(self, did: str, topic: str, server: McpServer, data: dict[str, Any] | None = None) -> None:
        await self.journal.record(
            ActivityType.INTEGRATION, f"{self.journal.who} {did}", topic=topic, entity_id=server.id, data=data
        )

    # Looking again

    async def check(self, server_id: UUID) -> ServerOut:
        """Look at what the server offers now. New tools appear, and those that are gone disappear."""
        server = await self._server(server_id)
        await self.session.commit()
        try:
            found = await self.servers.calls.look(self.servers.target(server))
        except SignInNeededError as error:
            await self.servers.needs_attention(self.company_id, server_id, _LOST.format(name=server.name))
            if server.access is ServerAccess.NONE and await self._signs_in(server_id, self._address(server)):
                # It asked for nothing before and has a sign-in now.
                (await self._server(server_id, lock=True)).access = ServerAccess.SIGN_IN
                return await self._answer(await self._server(server_id))
            raise ConflictError(str(error)) from error
        except ServerCallError as error:
            raise UnavailableError(str(error)) from error
        return await self._keep(server_id, found, f"looked again at what the MCP server “{server.name}” offers")

    def _address(self, server: McpServer) -> str:
        return self.servers.vault.open(server.address)

    async def _keep(self, server_id: UUID, found: Found, did: str, **changes: Any) -> ServerOut:
        """What a look gave becomes what agents are given."""
        server = await self._server(server_id, lock=True)
        before = _facts(server)
        for name, value in changes.items():
            setattr(server, name, value)
        tools, left_out = offer(found.tools, server.prefix, tools_of(server))
        server.tools = [tool.model_dump(mode="json") for tool in tools]
        server.status, server.note, server.checked_at = ServerStatus.CONNECTED, None, utcnow()
        server.version += 1
        await self.session.flush()
        await self._record(did, "server.updated", server, {"before": before, "after": _facts(server)})
        return await self._answer(server, left_out)

    # Changing

    async def update(self, server_id: UUID, data: ServerUpdate) -> ServerOut:
        if data.key is not None:
            await self._new_key(server_id, data)
        server = await self._server(server_id, lock=True)
        check_version(server, data.version if data.key is None else server.version, "This MCP server")
        before = _facts(server)
        if data.name is not None and data.name != server.name:
            self._check_name(data.name, await self._names(), except_id=server.id)
            server.name = data.name
        if data.uses:
            tools = tools_of(server)
            if unknown := set(data.uses) - {tool.name for tool in tools}:
                raise InvalidError(f"{server.name} offers no tool called {sorted(unknown)[0]}.", field="uses")
            for tool in tools:
                if tool.name in data.uses:
                    tool.use, tool.changed = data.uses[tool.name], False
            if sum(tool.use is not ToolUse.OFF for tool in tools) > ON_AT_MOST:
                raise InvalidError(
                    f"Agents work with {ON_AT_MOST} tools of one server at most. Set some to “Not used”.", field="uses"
                )
            server.tools = [tool.model_dump(mode="json") for tool in tools]
        await self.session.flush()
        after = _facts(server)
        if after != before:
            await self._record(
                f"changed the MCP server “{server.name}”", "server.updated", server, {"before": before, "after": after}
            )
        return await self._answer(server)

    async def _new_key(self, server_id: UUID, data: ServerUpdate) -> None:
        """Another key for the server. It is tried first: one the server does not accept changes nothing."""
        assert data.key is not None
        header, secret = header_for(data.key.get_secret_value(), data.header)
        server = await self._server(server_id)
        if server.version != data.version:
            check_version(server, data.version, "This MCP server")
        await self.session.commit()
        try:
            found = await self.servers.calls.look(Target(server.name, self._address(server), headers={header: secret}))
        except SignInNeededError as error:
            raise InvalidError(f"{server.name} does not accept this key.", field="key") from error
        except ServerCallError as error:
            raise UnavailableError(str(error)) from error
        await self._keep(
            server_id,
            found,
            f"gave the MCP server “{server.name}” a new key",
            access=ServerAccess.KEY,
            header=header,
            secret=self.servers.vault.seal(secret),
        )

    # Signing in

    async def sign_in(self, server_id: UUID) -> SignInOut:
        """The server's sign-in page, for this person to open."""
        server = await self._server(server_id)
        if server.access is not ServerAccess.SIGN_IN:
            raise ConflictError(f"{server.name} has no sign-in page: it takes a key.")
        await self.session.commit()
        auth = self.servers.signins.auth(self.company_id, server_id, self._address(server))
        try:
            started = await auth.start_authorization(session_id=str(self.context.user.id))
        except PreRegistrationRequiredError as error:
            raise ConflictError(
                f"{server.name} does not let Opsdesk sign in there by itself. Make a key in your account there and "
                "give the server that key."
            ) from error
        except OAuthUnavailableError as error:
            raise UnavailableError(
                f"The sign-in page of {server.name} does not answer right now. Try again in a minute."
            ) from error
        except OAuthError as error:
            log.info("mcp_sign_in_not_started", reason=error.reason, code=error.error_code)
            raise ConflictError(f"{server.name} has a sign-in Opsdesk cannot use. Give it a key instead.") from error
        page = urlsplit(started.url)
        # The server chose this address, and a browser will be sent there.
        if page.scheme != "https" and not (page.scheme == "http" and self.servers.settings.mcp_anywhere):
            raise ConflictError(f"The sign-in page of {server.name} is not at a safe address.")
        return SignInOut(url=started.url, host=page.netloc)

    async def finish(self, answer: str) -> ServerOut:
        """The person came back from the sign-in page: the answer becomes the company's tokens, and the
        server is looked at with them."""
        await self.session.commit()
        callback = f"{self.servers.settings.web_url}/api/v1/oauth/mcp/{answer}"
        try:
            done = await self.servers.signins.app(self.company_id).finish_authorization(
                callback, user_id=str(self.company_id), session_id=str(self.context.user.id)
            )
        except AuthorizationFailedError as error:
            log.info("mcp_sign_in_failed", reason=error.reason, code=error.error_code)
            raise ConflictError(_FAILED.get(error.reason, _FAILED["other"])) from error
        except OAuthUnavailableError as error:
            raise UnavailableError("The sign-in could not be finished just now. Try again in a minute.") from error
        except OAuthError as error:
            raise ConflictError(_FAILED["other"]) from error
        assert done.account is not None  # ``SignIns.auth`` always names the server
        server = await self._server(UUID(done.account))
        await self.session.commit()
        try:
            found = await self.servers.calls.look(self.servers.target(server))
        except ServerCallError as error:
            raise ConflictError(f"You are signed in, but {error}") from error
        return await self._keep(server.id, found, f"signed in at the MCP server “{server.name}”")

    # Removing

    async def delete(self, server_id: UUID) -> None:
        """Remove a server and everything kept to reach it. Agents go on without it from their next step."""
        server = await self._server(server_id)
        await self.session.commit()
        if server.access is ServerAccess.SIGN_IN:
            # Tell the server to forget the tokens. One that does not answer changes nothing here.
            with contextlib.suppress(OAuthError, UnreadableSecretError):
                await self.servers.signins.auth(self.company_id, server_id, self._address(server)).delete_tokens()
        server = await self._server(server_id, lock=True)
        await self._record(f"removed the MCP server “{server.name}”", "server.deleted", server, _facts(server))
        await self.session.delete(server)
        await self.session.flush()


_FAILED = {
    "access_denied": "You did not agree on the sign-in page, so nothing was connected.",
    "wrong_session": "Somebody else began this sign-in. Begin it yourself, from the server in Opsdesk.",
    "unknown_state": "This sign-in is no longer valid, or belongs to another company. Begin it again in Opsdesk.",
    "other": "The sign-in did not work. Begin it again in Opsdesk.",
}


def _free(name: str, names: "Sequence[Any]") -> str:
    """The name, or the name with a number when another server has it."""
    taken = {row.name.casefold() for row in names}
    found, number = name, 2
    while found.casefold() in taken:
        found, number = f"{name[:56]} {number}", number + 1
    return found


def _out(server: McpServer, agent_ids: "Sequence[UUID]", left_out: "Sequence[str]" = ()) -> ServerOut:
    return ServerOut(
        id=server.id,
        name=server.name,
        host=server.host,
        access=server.access,
        status=server.status,
        note=server.note,
        tools=[
            ServerToolOut(
                name=tool.name,
                title=tool.title,
                description=tool.description,
                use=tool.use,
                reads=tool.reads,
                changed=tool.changed,
            )
            for tool in tools_of(server)
        ],
        left_out=list(left_out),
        agent_ids=list(agent_ids),
        checked_at=server.checked_at,
        version=server.version,
    )


def _facts(server: McpServer) -> dict[str, Any]:
    """For the audit log: which server, and what agents may do there. Never its address or its key."""
    return {
        "name": server.name,
        "host": server.host,
        "access": server.access.value,
        "tools": {tool.name: tool.use.value for tool in tools_of(server)},
    }


__all__ = ["DeclinedError", "ServerService", "Servers", "UnreachableError", "servers_of", "tools_of"]
