"""Signing in at a provider on a company's behalf: OAuth 2, the authorization-code flow with PKCE.

Four small steps, the same at Google, Microsoft and the CRMs:

1. ``consent_url``: the address a person is sent to, to sign in at the provider and agree.
2. ``exchange``: the provider sent them back with a code; the code becomes tokens.
3. ``renew``: an access token lasts about an hour; the refresh token gets the next one.
4. ``revoke``: the company disconnects, and the provider is told to forget the tokens.

Plain HTTP with ``httpx``: three calls per provider do not need a library, and one code path is tested for
all of them. Nothing here stores or logs a token.
"""

import base64
import hashlib
import secrets
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from urllib.parse import urlencode

import httpx

from opsdesk_api.core.db import utcnow


class OAuthError(Exception):
    """The provider refused, or could not be reached. ``code`` is the provider's own word for why, when it
    gave one ("invalid_grant": the refresh token no longer works)."""

    def __init__(self, code: str, *, gone: bool = False) -> None:
        super().__init__(code)
        self.code = code
        # The provider says these tokens will never work again: the person must connect anew.
        self.gone = gone


@dataclass(frozen=True)
class Provider:
    """One provider's addresses, and Opsdesk's registration with it."""

    key: str
    name: str
    authorize_url: str
    token_url: str
    revoke_url: str | None
    client_id: str
    client_secret: str = field(repr=False)
    # More parameters of the consent address, e.g. Google's ``access_type=offline``.
    consent: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class Tokens:
    access: str = field(repr=False)
    refresh: str | None = field(repr=False)
    expires_at: datetime | None
    # What the person agreed to. A provider may give less than was asked for.
    scopes: tuple[str, ...]


def pkce() -> tuple[str, str]:
    """A verifier, kept here, and the challenge made from it, sent with the person. The provider gives
    tokens only to whoever shows the verifier, so a code that leaks on the way back is worth nothing."""
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


def consent_url(provider: Provider, *, redirect_uri: str, scopes: Sequence[str], state: str, challenge: str) -> str:
    query = {
        "client_id": provider.client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": " ".join(scopes),
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        **provider.consent,
    }
    return f"{provider.authorize_url}?{urlencode(query)}"


def _tokens(body: Mapping[str, object], *, asked: Sequence[str], refresh: str | None = None) -> Tokens:
    access = body.get("access_token")
    if not isinstance(access, str) or not access:
        raise OAuthError("no_access_token")
    lasts = body.get("expires_in")
    given = body.get("scope")
    renewed = body.get("refresh_token")
    return Tokens(
        access=access,
        refresh=renewed if isinstance(renewed, str) and renewed else refresh,
        expires_at=utcnow() + timedelta(seconds=int(lasts)) if isinstance(lasts, int | float | str) and lasts else None,
        # A provider that says nothing about scopes gave what was asked for (RFC 6749, 5.1).
        scopes=tuple(given.split()) if isinstance(given, str) and given.strip() else tuple(asked),
    )


async def _ask(http: httpx.AsyncClient, url: str, form: Mapping[str, str]) -> Mapping[str, object]:
    try:
        response = await http.post(url, data=dict(form), headers={"Accept": "application/json"})
    except httpx.HTTPError as error:
        raise OAuthError("unreachable") from error
    try:
        body = response.json()
    except ValueError:
        body = None
    if not isinstance(body, dict):
        raise OAuthError(f"http_{response.status_code}")
    if response.status_code >= 400 or "error" in body:
        code = str(body.get("error") or f"http_{response.status_code}")[:80]
        raise OAuthError(code, gone=code in ("invalid_grant", "unauthorized_client", "invalid_client"))
    return body


async def exchange(
    http: httpx.AsyncClient, provider: Provider, *, code: str, verifier: str, redirect_uri: str, asked: Sequence[str]
) -> Tokens:
    body = await _ask(
        http,
        provider.token_url,
        {
            "grant_type": "authorization_code",
            "code": code,
            "code_verifier": verifier,
            "redirect_uri": redirect_uri,
            "client_id": provider.client_id,
            "client_secret": provider.client_secret,
        },
    )
    return _tokens(body, asked=asked)


async def renew(http: httpx.AsyncClient, provider: Provider, *, refresh: str, scopes: Sequence[str]) -> Tokens:
    """The next access token. The refresh token stays, unless the provider gives a new one."""
    body = await _ask(
        http,
        provider.token_url,
        {
            "grant_type": "refresh_token",
            "refresh_token": refresh,
            "client_id": provider.client_id,
            "client_secret": provider.client_secret,
        },
    )
    return _tokens(body, asked=scopes, refresh=refresh)


async def revoke(http: httpx.AsyncClient, provider: Provider, token: str) -> bool:
    """Tell the provider to forget a token (and with a refresh token, everything given with it). False when
    that did not work: the caller forgets the token anyway."""
    if provider.revoke_url is None:
        return False
    try:
        response = await http.post(provider.revoke_url, data={"token": token})
    except httpx.HTTPError:
        return False
    return response.status_code < 400
