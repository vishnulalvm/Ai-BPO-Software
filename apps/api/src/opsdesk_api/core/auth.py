"""Verifies access tokens from the identity provider (Clerk).

The provider signs a short-lived JWT for the signed-in user. We check the signature against the provider's
public keys (JWKS), then the claims. We never see or store a password.

The token must carry three custom claims, set once in the Clerk dashboard (Sessions → Customize session token)::

    {
      "email": "{{user.primary_email_address}}",
      "email_verified": "{{user.email_verified}}",
      "name": "{{user.full_name}}"
    }
"""

import asyncio
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

import httpx
import jwt
import structlog
from jwt import PyJWK

from .config import Settings
from .errors import UnauthorizedError

log = structlog.get_logger("opsdesk.auth")

ALGORITHMS = ["RS256"]  # never taken from the token: that would let a forger pick a weaker one
CLOCK_SKEW_SECONDS = 10
JWKS_TTL_SECONDS = 3600
# After a fetch, wait this long before fetching again for an unknown key id. Stops a flood of forged
# tokens from turning into a flood of requests to the provider.
JWKS_MIN_REFETCH_SECONDS = 30

JwksFetcher = Callable[[str], Awaitable[dict[str, Any]]]


class InvalidTokenError(UnauthorizedError):
    code, title = "invalid-token", "Invalid or expired token"


@dataclass(frozen=True)
class Principal:
    """Who the token says the caller is. Not yet a user in our database."""

    subject: str  # the provider's user id, e.g. "user_2abc…"
    email: str | None
    email_verified: bool
    name: str | None
    # True for the local development sign-in: no provider vouched for this person.
    local: bool = False


async def fetch_jwks(url: str, transport: httpx.AsyncBaseTransport | None = None) -> dict[str, Any]:
    async with httpx.AsyncClient(timeout=5.0, transport=transport) as client:
        response = await client.get(url)
        response.raise_for_status()
        data: dict[str, Any] = response.json()
        return data


def _is_true(value: object) -> bool:
    """Only the boolean true or the text "true". A template that was not filled in arrives as its own text."""
    return value is True or value == "true"


class JwksCache:
    """The provider's signing keys by key id. Refetched when they are old or a token names an unknown key."""

    def __init__(self, url: str, fetch: JwksFetcher = fetch_jwks, clock: Callable[[], float] = time.monotonic) -> None:
        self._url = url
        self._fetch = fetch
        self._clock = clock
        self._keys: dict[str, PyJWK] = {}
        self._fetched_at = float("-inf")
        self._lock = asyncio.Lock()

    async def get(self, key_id: str) -> PyJWK | None:
        age = self._clock() - self._fetched_at
        if age > JWKS_TTL_SECONDS or (key_id not in self._keys and age > JWKS_MIN_REFETCH_SECONDS):
            await self._refresh()
        return self._keys.get(key_id)

    async def _refresh(self) -> None:
        async with self._lock:
            started = self._clock()
            if started - self._fetched_at < JWKS_MIN_REFETCH_SECONDS:
                return  # another request refreshed while this one waited for the lock
            try:
                data = await self._fetch(self._url)
                keys = {key["kid"]: PyJWK.from_dict(key) for key in data.get("keys", []) if "kid" in key}
            except Exception:
                # Keep serving with the keys we have. Without any, tokens are rejected until the next attempt.
                log.warning("jwks_fetch_failed", url=self._url, exc_info=True)
                self._fetched_at = started
                return
            self._keys = keys
            self._fetched_at = started


class TokenVerifier:
    def __init__(
        self,
        *,
        issuer: str | None,
        jwks: JwksCache | None,
        authorized_parties: list[str],
        audience: str | None = None,
    ) -> None:
        self._issuer = issuer
        self._jwks = jwks
        self._authorized_parties = set(authorized_parties)
        self._audience = audience

    @classmethod
    def from_settings(cls, settings: Settings, fetch: JwksFetcher = fetch_jwks) -> "TokenVerifier":
        if settings.dev_login_email:
            log.warning("dev_login_enabled", email=settings.dev_login_email, hint="Requests need no token.")
        elif settings.jwks_url is None:
            log.warning("auth_not_configured", hint="Set OPSDESK_AUTH_ISSUER. Until then every request is rejected.")
        return cls(
            issuer=settings.auth_issuer,
            jwks=JwksCache(settings.jwks_url, fetch) if settings.jwks_url else None,
            authorized_parties=settings.authorized_parties,
            audience=settings.auth_audience,
        )

    async def verify(self, token: str) -> Principal:
        """Return the caller's identity, or raise InvalidTokenError. The reason is logged, not sent to the client."""
        if self._jwks is None or self._issuer is None:
            raise InvalidTokenError("Sign-in is not configured on this server.")
        try:
            claims = await self._decode(token)
        except jwt.PyJWTError as error:
            log.info("token_rejected", reason=str(error))
            raise InvalidTokenError() from error

        # Clerk puts the page's origin in azp. A token minted for another site must not work here.
        authorized_party = claims.get("azp")
        if authorized_party is not None and authorized_party not in self._authorized_parties:
            log.info("token_rejected", reason="azp not allowed", azp=authorized_party)
            raise InvalidTokenError()

        email = claims.get("email")
        name = claims.get("name")
        return Principal(
            subject=claims["sub"],
            email=email.strip().lower() if isinstance(email, str) and email.strip() else None,
            email_verified=_is_true(claims.get("email_verified")),
            name=name.strip() if isinstance(name, str) and name.strip() else None,
        )

    async def _decode(self, token: str) -> dict[str, Any]:
        assert self._jwks is not None
        key_id = jwt.get_unverified_header(token).get("kid")
        key = await self._jwks.get(key_id) if isinstance(key_id, str) else None
        if key is None:
            raise jwt.InvalidKeyError("unknown signing key")
        claims: dict[str, Any] = jwt.decode(
            token,
            key,
            algorithms=ALGORITHMS,
            issuer=self._issuer,
            audience=self._audience,
            leeway=CLOCK_SKEW_SECONDS,
            options={"require": ["exp", "iat", "iss", "sub"], "verify_aud": self._audience is not None},
        )
        return claims
