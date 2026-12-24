"""Calling a provider's API as a company's connection.

Every call of a connector goes through ``Outside.call``, which does what each of them would otherwise have
to repeat:

- It takes the token from ``Connections``, so a token that is about to run out is renewed first.
- A token the provider turns down (401) is renewed once. Turned down again, the connection is lost: the
  integration says "needs attention" and the caller gets ``NotConnectedError``.
- A provider that says "slow down" (429, or Google's 403 for a rate limit) or is unwell (5xx) is asked
  again after a wait: as long as it says (``Retry-After``), else a little longer each time. A call that
  changes something is asked again only when the provider said it did nothing.
- Anything else the provider refuses is an ``ApiError`` with what it said.
"""

import asyncio
import random
from collections.abc import Awaitable, Callable, Mapping
from typing import Any
from uuid import UUID

import httpx
import structlog

from .enums import IntegrationKind
from .service import ConnectionBusyError, Connections

log = structlog.get_logger("opsdesk.integrations")

TRIES = 4
# The longest one wait, whatever the provider asks for: a step must not sit for minutes.
WAIT_AT_MOST = 20.0
RATE_LIMITED = frozenset({"rateLimitExceeded", "userRateLimitExceeded", "RESOURCE_EXHAUSTED"})
# Answers after which the provider has done nothing, so a call that changes something may be made again.
NOT_DONE = frozenset({429, 503})


class ApiError(Exception):
    """The provider answered no. ``reason`` is what it said: for the agent's model and for the log, not a
    sentence written for people."""

    def __init__(self, status: int, reason: str) -> None:
        super().__init__(f"{status}: {reason}")
        self.status = status
        self.reason = reason


def said(response: httpx.Response) -> tuple[str, set[str]]:
    """What an error answer says, and its machine words (Google: ``error.status`` and each reason;
    Microsoft: ``error.code``)."""
    try:
        error = response.json().get("error")
    except (ValueError, AttributeError):
        return response.text[:300].strip() or response.reason_phrase, set()
    if isinstance(error, str):  # OAuth style
        return error, {error}
    if not isinstance(error, Mapping):
        return response.reason_phrase, set()
    reasons = {str(item.get("reason", "")) for item in error.get("errors") or [] if isinstance(item, Mapping)}
    words = {str(error.get("status") or ""), str(error.get("code") or ""), *reasons}
    return str(error.get("message") or response.reason_phrase)[:500], words - {""}


class Outside:
    def __init__(
        self,
        connections: Connections,
        *,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self.connections = connections
        self.http = connections.http
        self._sleep = sleep

    async def call(
        self,
        company_id: UUID,
        kind: IntegrationKind,
        method: str,
        url: str,
        *,
        params: Mapping[str, Any] | list[tuple[str, Any]] | None = None,
        json: Any = None,
        content: bytes | None = None,
        content_type: str | None = None,
    ) -> Any:
        """The answer's JSON. ``content`` with its ``content_type`` is a body that is not JSON.
        Raises ``NotConnectedError``, ``ConnectionBusyError`` or ``ApiError``."""
        reads = method == "GET"
        token = await self.connections.token(company_id, kind)
        renewed = False
        described = {"Content-Type": content_type} if content_type else {}
        for attempt in range(TRIES):
            try:
                response = await self.http.request(
                    method,
                    url,
                    params=params,
                    json=json,
                    content=content,
                    headers={"Authorization": f"Bearer {token}"} | described,
                )
            except httpx.TransportError as error:
                # Whether a call that changes something arrived is not known: it is not made twice.
                if not reads or attempt == TRIES - 1:
                    raise ConnectionBusyError(type(error).__name__) from error
                await self._sleep(self._wait(attempt, None))
                continue
            if response.status_code < 300:
                await self.connections.used(company_id, kind)
                return response.json() if response.content else {}
            reason, words = said(response)
            if response.status_code == 401:
                if renewed:
                    raise await self.connections.turned_down(company_id, kind)
                token, renewed = await self.connections.token(company_id, kind, refused=token), True
                continue
            limited = response.status_code == 429 or (response.status_code == 403 and bool(words & RATE_LIMITED))
            unwell = response.status_code >= 500
            if limited or unwell:
                again = limited or reads or response.status_code in NOT_DONE
                if not again or attempt == TRIES - 1:
                    log.warning("integration_busy", kind=kind.value, status=response.status_code, reason=reason)
                    raise ConnectionBusyError(f"{response.status_code} {reason}")
                await self._sleep(self._wait(attempt, response.headers.get("Retry-After")))
                continue
            raise ApiError(response.status_code, reason)
        raise ConnectionBusyError("no answer")  # pragma: no cover  (the loop always returns or raises)

    @staticmethod
    def _wait(attempt: int, retry_after: str | None) -> float:
        try:
            asked = float(retry_after) if retry_after else None
        except ValueError:
            asked = None  # a date: rare, and the steps below are a fair guess
        if asked is not None and asked >= 0:
            return min(asked, WAIT_AT_MOST)
        # 0.5 s, 1 s, 2 s, each up to half as long again, so many waiting calls do not come back together.
        return float(min(0.5 * 2**attempt * (1 + random.random() / 2), WAIT_AT_MOST))  # noqa: S311  not for secrets
