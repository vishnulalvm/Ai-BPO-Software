"""The way out to an MCP server.

A company types the address, and the server at that address names more of them (where to sign in, where to
be redirected). None of them may lead to something that only this machine or its network can reach: the
database, a cloud's metadata service, an admin page. So every connection of this module resolves the name
itself, refuses an address that is not on the public internet, and connects to the address it checked: a
name that answers differently a moment later gains nothing.

What comes back is bounded too: a server cannot answer with more than ``MOST_BYTES``.
"""

import ipaddress
import socket
import ssl
from collections.abc import AsyncIterator, Callable, Iterable
from dataclasses import dataclass

import anyio
import httpcore2
import httpx2

MOST_BYTES = 5 * 1024 * 1024
# Of the addresses a name has, how many are tried.
TRIES = 3
# IPv6 addresses that stand for an IPv4 one behind a translator.
_TRANSLATED = ipaddress.ip_network("64:ff9b::/96")


@dataclass
class Watch:
    """What happened on the way, which the MCP library's own errors do not say."""

    # The status of the last answer to a message of ours.
    status: int | None = None
    # An address was not on the public internet, so nothing was sent there.
    refused: bool = False
    # The server answered with more than we take.
    too_much: bool = False


def on_the_internet(address: str) -> bool:
    """Whether an IP address is a public one."""
    try:
        ip = ipaddress.ip_address(address.partition("%")[0])
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address):
        inner = ip.ipv4_mapped or ip.sixtofour
        if ip in _TRANSLATED:
            inner = ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
        if inner is not None:
            return on_the_internet(str(inner))
        if ip.teredo is not None:
            return False
    return ip.is_global and not ip.is_multicast


async def addresses_of(host: str, port: int) -> list[str]:
    try:
        found = await anyio.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError) as error:
        raise httpcore2.ConnectError("The name has no address") from error
    return list(dict.fromkeys(str(entry[4][0]) for entry in found))


class PublicOnly(httpcore2.AsyncNetworkBackend):
    """Opens connections to public addresses only."""

    def __init__(self, watch: Watch) -> None:
        self._watch = watch
        self._inner = httpcore2.AnyIOBackend()

    async def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,  # noqa: ASYNC109 (the shape the library calls)
        local_address: str | None = None,
        socket_options: Iterable[httpcore2.SOCKET_OPTION] | None = None,
    ) -> httpcore2.AsyncNetworkStream:
        with anyio.move_on_after(timeout) as scope:
            addresses = await addresses_of(host, port)
        if scope.cancelled_caught:
            raise httpcore2.ConnectTimeout("The name was not resolved in time")
        # All of them, not only the one that is used: a name with one private address is not a public server.
        if not addresses or not all(on_the_internet(address) for address in addresses):
            self._watch.refused = True
            raise httpcore2.ConnectError("Not a public address")
        for address in addresses[:TRIES]:
            try:
                return await self._inner.connect_tcp(address, port, timeout, local_address, socket_options)
            except (httpcore2.ConnectError, httpcore2.ConnectTimeout) as error:
                failed = error
        raise failed

    async def connect_unix_socket(
        self,
        path: str,
        timeout: float | None = None,  # noqa: ASYNC109
        socket_options: Iterable[httpcore2.SOCKET_OPTION] | None = None,
    ) -> httpcore2.AsyncNetworkStream:
        raise httpcore2.ConnectError("Not a public address")

    async def sleep(self, seconds: float) -> None:
        await anyio.sleep(seconds)


class PublicTransport(httpx2.AsyncHTTPTransport):
    """httpx2's transport over ``PublicOnly``. It uses no proxy: the check would then be about the proxy."""

    def __init__(self, watch: Watch) -> None:
        self._pool = httpcore2.AsyncConnectionPool(
            ssl_context=_tls(), max_connections=10, keepalive_expiry=5, network_backend=PublicOnly(watch)
        )


_context: ssl.SSLContext | None = None


def _tls() -> ssl.SSLContext:
    """One context for the process: making one reads every certificate this machine trusts."""
    global _context
    if _context is None:
        _context = httpx2.create_ssl_context()
    return _context


class _Counted(httpx2.AsyncByteStream):
    def __init__(self, stream: httpx2.AsyncByteStream, watch: Watch) -> None:
        self._stream, self._watch = stream, watch

    async def __aiter__(self) -> AsyncIterator[bytes]:
        size = 0
        async for chunk in self._stream:
            size += len(chunk)
            if size > MOST_BYTES:
                self._watch.too_much = True
                raise httpx2.ReadError("The answer is too long")
            yield chunk

    async def aclose(self) -> None:
        await self._stream.aclose()


class Watched(httpx2.AsyncBaseTransport):
    """Another transport, with its answers counted and their status noted."""

    def __init__(self, inner: httpx2.AsyncBaseTransport, watch: Watch) -> None:
        self._inner, self._watch = inner, watch

    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        # Uncompressed: a few packed kilobytes can unpack to gigabytes, and we count what arrives.
        request.headers["Accept-Encoding"] = "identity"
        response = await self._inner.handle_async_request(request)
        if response.headers.get("Content-Encoding", "identity").lower() != "identity":
            await response.aclose()
            raise httpx2.DecodingError("The answer is compressed, which was not asked for")
        if request.method == "POST":  # not the stream an older server keeps open beside the messages
            self._watch.status = response.status_code
        assert isinstance(response.stream, httpx2.AsyncByteStream)
        response.stream = _Counted(response.stream, self._watch)
        return response

    async def aclose(self) -> None:
        await self._inner.aclose()


# Makes the transport of one connection. Tests give one that leads to a server in their own process.
Way = Callable[[Watch], httpx2.AsyncBaseTransport]


def public(watch: Watch) -> httpx2.AsyncBaseTransport:
    return PublicTransport(watch)


def anywhere(watch: Watch) -> httpx2.AsyncBaseTransport:
    """For local development and tests: also this computer and its network."""
    return httpx2.AsyncHTTPTransport(verify=_tls(), trust_env=False)
