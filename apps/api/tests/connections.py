"""A pretend Google for the tests: its sign-in, its tokens and the account behind them.

``connected(app, settings)`` puts it behind the app, on a server that is registered with Google. No test
reaches the real one.
"""

import base64
import hashlib
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
from fastapi import FastAPI
from pydantic import SecretStr

from opsdesk_api.core.config import Settings
from opsdesk_api.modules.integrations.connectors import CONNECTORS
from opsdesk_api.modules.integrations.enums import IntegrationKind
from opsdesk_api.modules.integrations.service import Connections

from .conftest import Member

GOOGLE = "https://google.test"
APP = "https://app.test"
CALLBACK = f"{APP}/api/v1/oauth/callback"


def registered(settings: Settings, **more: Any) -> Settings:
    """These settings on a server that is registered with Google. The registration opens nothing."""
    return settings.model_copy(
        update={
            "google_client_id": "opsdesk-client",
            "google_client_secret": SecretStr("opsdesk-client-secret"),
            "integration_base_urls": {"google": GOOGLE},
            "app_url": APP,
        }
        | more
    )


class FakeGoogle:
    """Answers the way Google's token, revoke and userinfo addresses do."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.email = "accounts@northstar.example"
        # What the person agrees to. None: everything that was asked for.
        self.grants: str | None = None
        self.asked = ""
        self.challenge = ""
        self.issued = 0
        self.refresh_tokens: set[str] = set()
        self.access_tokens: set[str] = set()
        self.revoked: list[str] = []
        # Set to make it answer every call with this (a status, or an exception: it cannot be reached).
        self.down: int | Exception | None = None
        self.revoke_works = True

    def sign_in(self, url: str) -> str:
        """The person signs in and agrees at this consent address. Returns the code they are sent back with."""
        asked = parse_qs(urlsplit(url).query)
        self.asked, self.challenge = asked["scope"][0], asked["code_challenge"][0]
        return "the-code"

    def form(self, index: int = -1) -> dict[str, str]:
        """What one request sent as its form."""
        calls = [request for request in self.requests if request.method == "POST"]
        return {name: values[0] for name, values in parse_qs(calls[index].content.decode()).items()}

    def paths(self) -> list[str]:
        return [request.url.path for request in self.requests]

    def _tokens(self, *, refresh: bool) -> dict[str, Any]:
        self.issued += 1
        access = f"access-{self.issued}"
        self.access_tokens.add(access)
        body: dict[str, Any] = {"access_token": access, "expires_in": 3599, "token_type": "Bearer"}
        body["scope"] = (
            self.grants
            if self.grants is not None
            else self.asked.replace("email", "https://www.googleapis.com/auth/userinfo.email")
        )
        if refresh:
            body["refresh_token"] = f"refresh-{self.issued}"
            self.refresh_tokens.add(body["refresh_token"])
        return body

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if isinstance(self.down, Exception):
            raise self.down
        if self.down is not None:
            return httpx.Response(self.down, text="Service unavailable")
        path = request.url.path
        form = {name: values[0] for name, values in parse_qs(request.content.decode()).items()}
        if path == "/token":
            if (form.get("client_id"), form.get("client_secret")) != ("opsdesk-client", "opsdesk-client-secret"):
                return httpx.Response(401, json={"error": "invalid_client"})
            if form["grant_type"] == "authorization_code":
                challenge = base64.urlsafe_b64encode(hashlib.sha256(form["code_verifier"].encode()).digest())
                if form["code"] != "the-code" or challenge.rstrip(b"=").decode() != self.challenge:
                    return httpx.Response(400, json={"error": "invalid_grant", "error_description": "Bad Request"})
                return httpx.Response(200, json=self._tokens(refresh=True))
            if form["refresh_token"] not in self.refresh_tokens:
                return httpx.Response(
                    400, json={"error": "invalid_grant", "error_description": "Token has been expired or revoked."}
                )
            return httpx.Response(200, json=self._tokens(refresh=False))
        if path == "/revoke":
            if not self.revoke_works:
                return httpx.Response(400, json={"error": "invalid_token"})
            self.revoked.append(form["token"])
            self.refresh_tokens.discard(form["token"])
            return httpx.Response(200, json={})
        if path == "/v1/userinfo":
            if request.headers["Authorization"].removeprefix("Bearer ") not in self.access_tokens:
                return httpx.Response(401, json={"error": "invalid_token"})
            return httpx.Response(200, json={"sub": "1077", "email": self.email, "email_verified": True})
        return httpx.Response(404, json={"error": {"code": 404, "message": f"No stand-in for {path}"}})


def connected(app: FastAPI, settings: Settings, google: FakeGoogle | None = None, **more: Any) -> FakeGoogle:
    """Put the pretend Google behind the app. Returns it, to say what the person does there and to read
    what Opsdesk sent."""
    google = google or FakeGoogle()
    http = httpx.AsyncClient(transport=httpx.MockTransport(google))
    app.state.connections = Connections(app.state.db, registered(settings, **more), app.state.vault, http)
    return google


async def integration(member: Member, kind: IntegrationKind = IntegrationKind.GMAIL) -> dict[str, Any]:
    found: dict[str, Any] = next(one for one in await member.get("/integrations") if one["kind"] == kind.value)
    return found


async def come_back(member: Member, **query: str) -> dict[str, str]:
    """The browser follows the provider's redirect: no token, no company header. Gives what the address it is
    sent on to says."""
    response = await member.client.get("/api/v1/oauth/callback", params=query)
    assert response.status_code == 303, response.text
    location = urlsplit(response.headers["location"])
    assert f"{location.scheme}://{location.netloc}{location.path}" == f"{APP}/"
    assert location.fragment.startswith("/settings?")
    return {name: values[0] for name, values in parse_qs(location.fragment.partition("?")[2]).items()}


async def connect(member: Member, google: FakeGoogle, kind: IntegrationKind = IntegrationKind.GMAIL) -> dict[str, Any]:
    """Connect the company's account of this kind, the whole way. Gives the integration as it then is."""
    one = await integration(member, kind)
    url = (await member.post(f"/integrations/{one['id']}/connect"))["url"]
    back = await come_back(member, state=parse_qs(urlsplit(url).query)["state"][0], code=google.sign_in(url))
    assert back == {"section": "integrations", "connect": "connected", "integration": one["id"]}, back
    assert set(CONNECTORS[kind].scopes) <= set(google.asked.split())
    return await integration(member, kind)
