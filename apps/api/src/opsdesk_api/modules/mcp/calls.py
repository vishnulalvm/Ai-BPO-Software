"""Talking to one MCP server: what it offers, and one call of one of its tools.

The protocol is the official library's work (``mcp``), which speaks to old and new servers. This module
makes the connection (``net``), bounds how long everything may take, and turns the many ways it can go
wrong into four that matter to whoever asked:

- ``SignInNeededError``: the server does not accept who we say we are.
- ``UnreachableError``: it was not asked. Nothing was done.
- ``DeclinedError``: it was asked and said no. Nothing was done.
- ``UnansweredError``: it was asked and no usable answer came. It may have done it.

Each says so in a sentence with the server's name in it, never its address: an address can hold a key.
"""

import asyncio
import json
from collections.abc import AsyncIterator, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any

import httpx2
import structlog
from mcp import Client, MCPError
from mcp.client.oauth import AuthorizationRequiredError, OAuthError, OAuthUnavailableError
from mcp.client.streamable_http import streamable_http_client
from mcp.types import (
    INVALID_PARAMS,
    INVALID_REQUEST,
    METHOD_NOT_FOUND,
    PARSE_ERROR,
    CallToolResult,
    EmbeddedResource,
    Implementation,
    ResourceLink,
    TextContent,
    TextResourceContents,
)
from mcp.types import Tool as McpTool

from opsdesk_api.core.config import Settings

from .net import Watch, Watched, Way, anywhere, public

log = structlog.get_logger("opsdesk.mcp")

# How much of an answer a model reads.
ANSWER_CHARS = 20_000
# Pages of a server's list of tools. A server that never stops is not read to the end.
PAGES = 20
# The protocol's own words for "I did not take this request".
_NOT_TAKEN = {PARSE_ERROR, INVALID_REQUEST, METHOD_NOT_FOUND, INVALID_PARAMS}


class ServerCallError(Exception):
    """``str()`` is a sentence for people and for the model."""


class SignInNeededError(ServerCallError):
    pass


class UnreachableError(ServerCallError):
    pass


class DeclinedError(ServerCallError):
    pass


class UnansweredError(ServerCallError):
    pass


@dataclass(frozen=True)
class Target:
    """A server and how to show it who is asking. The address and what goes with it are secrets."""

    name: str
    address: str = field(repr=False)
    headers: Mapping[str, str] = field(default_factory=dict, repr=False)
    auth: httpx2.Auth | None = field(default=None, repr=False)


@dataclass(frozen=True)
class Found:
    """What a server says about itself."""

    name: str | None
    tools: Sequence[McpTool]


@dataclass(frozen=True)
class Said:
    text: str
    # The tool itself says that it failed.
    failed: bool = False


def _leaves(error: BaseException) -> list[BaseException]:
    if isinstance(error, BaseExceptionGroup):
        return [leaf for inner in error.exceptions for leaf in _leaves(inner)]
    return [error]


def words_of(result: CallToolResult) -> str:
    """A result as text for a model. What is not text is named."""
    parts: list[str] = []
    for block in result.content:
        if isinstance(block, TextContent):
            parts.append(block.text)
        elif isinstance(block, EmbeddedResource) and isinstance(block.resource, TextResourceContents):
            parts.append(block.resource.text)
        elif isinstance(block, ResourceLink):
            parts.append(f"(a link the server gives: {block.name}, {block.uri})")
        else:
            parts.append("(something that is not text, which is not shown here)")
    text = "\n\n".join(part.strip() for part in parts if part.strip())
    if not text and result.structured_content is not None:
        text = json.dumps(result.structured_content, ensure_ascii=False)
    if not text:
        return "The server answered with nothing."
    if len(text) > ANSWER_CHARS:
        return (
            f"{text[:ANSWER_CHARS]}\n(Cut here: the answer has {len(text) - ANSWER_CHARS} more characters. "
            "Ask for less at a time to see the rest.)"
        )
    return text


@dataclass
class _Line:
    """One connection, and how far it got."""

    watch: Watch = field(default_factory=Watch)
    # A tool was called: from here on silence means "not known".
    asked: bool = False


class Calls:
    """One per process. It holds no connection: each look and each call makes its own."""

    def __init__(self, settings: Settings, way: Way | None = None) -> None:
        self.seconds = settings.mcp_timeout_seconds
        self.way = way or (anywhere if settings.mcp_anywhere else public)

    def http(self) -> httpx2.AsyncClient:
        """For the sign-in requests, which go where the server says: over the same guarded way."""
        return httpx2.AsyncClient(transport=self.way(Watch()), trust_env=False)

    @asynccontextmanager
    async def _talk(self, target: Target, line: _Line) -> AsyncIterator[Client]:
        """A connection whose every failure is one of the four."""
        try:
            async with (
                asyncio.timeout(self.seconds + 5),
                httpx2.AsyncClient(
                    transport=Watched(self.way(line.watch), line.watch),
                    headers=dict(target.headers),
                    auth=target.auth,
                    timeout=httpx2.Timeout(self.seconds, connect=min(10.0, self.seconds)),
                    trust_env=False,
                ) as http,
                Client(
                    streamable_http_client(target.address, http_client=http, keep_open_on_network_error=True),
                    read_timeout_seconds=self.seconds,
                    client_info=Implementation(name="Opsdesk", version="1"),
                    # What a tool answers is read by a model, not by code: its shape is not checked, and the
                    # server is not asked for its list of tools before every call.
                    validate_tool_results=False,
                ) as client,
            ):
                yield client
        except ServerCallError:
            raise
        except Exception as error:
            raise self._why(target.name, error, line) from None

    @staticmethod
    def _why(name: str, error: Exception, line: _Line) -> ServerCallError:
        leaves, watch, asked = _leaves(error), line.watch, line.asked
        # Not the error's own words: they can hold the address.
        log.info(
            "mcp_call_failed", kinds=sorted({type(leaf).__name__ for leaf in leaves}), status=watch.status, asked=asked
        )
        if watch.refused:
            return UnreachableError(
                f"{name} is not at an address on the public internet, and Opsdesk connects to no other."
            )
        if any(isinstance(leaf, OAuthUnavailableError) for leaf in leaves):
            return UnreachableError(f"The sign-in at {name} could not be checked just now. Try again in a minute.")
        if any(isinstance(leaf, AuthorizationRequiredError) for leaf in leaves) or watch.status == 401:
            return SignInNeededError(f"{name} does not accept Opsdesk's sign-in.")
        if any(isinstance(leaf, OAuthError) for leaf in leaves):
            return SignInNeededError(f"Opsdesk could not sign in at {name}.")
        if watch.status == 403:
            return DeclinedError(f"{name} does not let Opsdesk do this.")
        if watch.too_much:
            too_long = f"{name} answered with more than Opsdesk takes in one answer."
            return UnansweredError(too_long) if asked else DeclinedError(too_long)
        if not asked:
            if watch.status is not None and 300 <= watch.status < 400:
                return UnreachableError(f"The address of {name} leads to another one. Use the server's own address.")
            if watch.status is not None and watch.status < 500 and watch.status != 429:
                return UnreachableError(f"{name} does not answer like an MCP server.")
            return UnreachableError(f"{name} cannot be reached right now.")
        told = next((leaf for leaf in leaves if type(leaf) is MCPError), None)
        client_error = watch.status is not None and 400 <= watch.status < 500
        if told is not None and (told.code in _NOT_TAKEN or client_error):
            return DeclinedError(f"{name} did not take the request: {' '.join(told.message.split())[:300]}")
        return UnansweredError(f"{name} gave no answer that Opsdesk can use.")

    async def look(self, target: Target) -> Found:
        """What the server offers now."""
        async with self._talk(target, _Line()) as client:
            tools: list[McpTool] = []
            cursor: str | None = None
            for _ in range(PAGES):
                page = await client.list_tools(cursor=cursor)
                tools += page.tools
                cursor = page.next_cursor
                if cursor is None:
                    break
            info = client.server_info
            return Found((info.title or info.name) if info else None, tools)

    async def call(self, target: Target, tool: str, args: Mapping[str, Any]) -> Said:
        """Call one tool, once."""
        line = _Line()
        async with self._talk(target, line) as client:
            line.asked = True
            result = await client.call_tool(tool, dict(args), read_timeout_seconds=self.seconds)
            return Said(words_of(result), failed=bool(result.is_error))
