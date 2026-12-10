"""Request context: request id, access log and a safe 500 for unhandled errors.

Written as pure ASGI middleware (not BaseHTTPMiddleware) so streaming responses and SSE (Phase 07) are not buffered.
"""

import re
import time
import uuid
from contextvars import ContextVar
from dataclasses import dataclass

import structlog
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from .errors import problem

REQUEST_ID_HEADER = "x-request-id"
_VALID_ID = re.compile(r"^[A-Za-z0-9._-]{1,128}$")

log = structlog.get_logger("opsdesk.request")


def _incoming_id(scope: Scope) -> str | None:
    for name, value in scope["headers"]:
        if name == REQUEST_ID_HEADER.encode():
            candidate = value.decode("latin-1")
            return candidate if _VALID_ID.match(candidate) else None
    return None


@dataclass(frozen=True)
class Origin:
    """Where a request came from, for the audit log. Both are what the caller says about itself."""

    ip: str | None = None
    user_agent: str | None = None


# The request that is being answered. Outside a request (the worker, the seed) there is none.
ORIGIN: ContextVar[Origin] = ContextVar("origin", default=Origin())  # noqa: B039 (frozen: safe to share)


def _origin(scope: Scope) -> Origin:
    headers = dict(scope.get("headers") or [])
    # Behind the load balancer the connection comes from the balancer. The first address it names is the caller's.
    forwarded = headers.get(b"x-forwarded-for", b"").decode("latin-1").split(",")[0].strip()
    client = scope.get("client")
    agent = headers.get(b"user-agent", b"").decode("latin-1").strip()
    return Origin((forwarded or (client[0] if client else ""))[:64] or None, agent[:300] or None)


class RequestContextMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request_id = _incoming_id(scope) or uuid.uuid4().hex
        scope.setdefault("state", {})["request_id"] = request_id
        structlog.contextvars.clear_contextvars()
        structlog.contextvars.bind_contextvars(request_id=request_id)
        ORIGIN.set(_origin(scope))

        started = time.perf_counter()
        status = 500
        response_started = False

        async def send_with_id(message: Message) -> None:
            nonlocal status, response_started
            if message["type"] == "http.response.start":
                response_started = True
                status = message["status"]
                MutableHeaders(scope=message)[REQUEST_ID_HEADER] = request_id
            await send(message)

        try:
            await self.app(scope, receive, send_with_id)
        except Exception:
            log.exception("unhandled_error", method=scope["method"], path=scope["path"])
            if response_started:
                raise
            status = 500
            response = problem(
                status=500,
                code="internal-error",
                title="Internal server error",
                detail="Something went wrong on our side. Quote the request id if you contact support.",
                instance=scope["path"],
                request_id=request_id,
            )
            await response(scope, receive, send_with_id)
        finally:
            log.info(
                "request",
                method=scope["method"],
                path=scope["path"],
                status=status,
                duration_ms=round((time.perf_counter() - started) * 1000, 1),
            )
            structlog.contextvars.clear_contextvars()
