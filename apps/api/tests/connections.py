"""A pretend Google for the tests: its sign-in, its tokens, the account behind them and its mailbox.

``connected(app, settings)`` puts it behind the app, on a server that is registered with Google. No test
reaches the real one.
"""

import base64
import hashlib
import json
import time
from dataclasses import dataclass, field, replace
from email import message_from_bytes, policy
from email.message import EmailMessage
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
from fastapi import FastAPI
from pydantic import SecretStr

from opsdesk_api.core.config import Settings
from opsdesk_api.modules.integrations.calls import Outside
from opsdesk_api.modules.integrations.connectors import CONNECTORS
from opsdesk_api.modules.integrations.enums import IntegrationKind
from opsdesk_api.modules.integrations.gmail import Gmail
from opsdesk_api.modules.integrations.service import Connections
from opsdesk_api.runtime.connectors import Hands

from .ai import Naps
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


def b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


@dataclass
class Letter:
    """A message in the pretend mailbox."""

    id: str
    thread: str
    sender: str
    to: str
    subject: str
    text: str = ""
    html: str = ""
    # Name, bytes, media type.
    attachments: list[tuple[str, bytes, str]] = field(default_factory=list)
    at: float = 0.0
    labels: list[str] = field(default_factory=lambda: ["INBOX", "UNREAD"])
    headers: dict[str, str] = field(default_factory=dict)

    def matches(self, query: str) -> bool:
        """Gmail's search, as far as the tests use it."""
        haystack = f"{self.sender} {self.to} {self.subject} {self.text}".casefold()
        for word in query.split():
            name, _, value = word.partition(":")
            value = value.casefold()
            if not value:
                found = word.casefold() in haystack
            elif name == "from":
                found = value in self.sender.casefold()
            elif name == "subject":
                found = value in self.subject.casefold()
            elif name == "has":
                found = value == "attachment" and bool(self.attachments)
            elif name == "after":
                found = self.at > float(value)
            elif name == "in":
                found = value.upper() in self.labels
            elif name == "-in":
                found = value.upper() not in self.labels
            else:
                found = False
            if not found:
                return False
        return True

    def json(self, format_: str) -> dict[str, Any]:
        headers = {
            "From": self.sender,
            "To": self.to,
            "Subject": self.subject,
            "Date": "Tue, 8 Dec 2026 14:03:00 +0530",
            "Message-ID": f"<{self.id}@mail.example>",
        } | self.headers
        payload: dict[str, Any] = {"headers": [{"name": name, "value": value} for name, value in headers.items()]}
        if format_ == "full":
            bodies = []
            if self.text:
                data = self.text.encode()
                bodies.append(
                    {"mimeType": "text/plain", "filename": "", "body": {"size": len(data), "data": b64(data)}}
                )
            if self.html:
                data = self.html.encode()
                bodies.append({"mimeType": "text/html", "filename": "", "body": {"size": len(data), "data": b64(data)}})
            files = [
                {
                    "mimeType": media,
                    "filename": name,
                    "body": {"size": len(data), "attachmentId": f"att-{self.id}-{at}"},
                }
                for at, (name, data, media) in enumerate(self.attachments)
            ]
            # The way Gmail nests them: the words as alternatives, inside a message with files.
            payload |= {
                "mimeType": "multipart/mixed",
                "filename": "",
                "body": {"size": 0},
                "parts": [
                    {"mimeType": "multipart/alternative", "filename": "", "body": {"size": 0}, "parts": bodies},
                    *files,
                ],
            }
        return {
            "id": self.id,
            "threadId": self.thread,
            "labelIds": self.labels,
            "snippet": " ".join(self.text.split())[:100],
            "internalDate": str(int(self.at * 1000)),
            "payload": payload,
        }


def api_error(status: int, message: str, word: str = "", reason: str = "") -> httpx.Response:
    """An error the way Google's APIs give one."""
    error: dict[str, Any] = {"code": status, "message": message, "status": word}
    if reason:
        error["errors"] = [{"reason": reason, "domain": "usageLimits", "message": message}]
    return httpx.Response(status, json={"error": error})


class FakeGoogle:
    """Answers the way Google's token, revoke and userinfo addresses do, and as the Gmail API of one mailbox."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.letters: dict[str, Letter] = {}
        # Drafts by id: the message as Opsdesk wrote it, and the thread it was put in.
        self.drafts: dict[str, tuple[EmailMessage, str | None]] = {}
        self.sent: list[EmailMessage] = []
        self.searches: list[str] = []
        # Answers to give to the next calls of an API instead of the real ones, first in first out.
        self.instead: list[httpx.Response | Exception] = []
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

    def calls(self, method: str = "") -> list[str]:
        """The API calls that were made (not the sign-in's), as "GET /gmail/v1/…"."""
        return [
            f"{request.method} {request.url.path}"
            for request in self.requests
            if request.url.path.startswith(("/gmail/", "/v4/")) and method in ("", request.method)
        ]

    def mail(
        self, subject: str, text: str = "", *, sender: str = "Mehta Traders <billing@mehta.example>", **more: Any
    ) -> Letter:
        """A message arrives in the mailbox."""
        number = len(self.letters) + 1
        values: dict[str, Any] = {"thread": f"thread{number}", "to": self.email, "at": time.time()} | more
        letter = Letter(id=f"msg{number}", sender=sender, subject=subject, text=text, **values)
        self.letters[letter.id] = letter
        return letter

    def _gmail(self, request: httpx.Request, path: str) -> httpx.Response:
        query = parse_qs(request.url.query.decode())
        parts = path.strip("/").split("/")
        if parts == ["profile"]:
            return httpx.Response(200, json={"emailAddress": self.email, "messagesTotal": len(self.letters)})
        if parts == ["messages"]:
            words = query.get("q", [""])[0]
            self.searches.append(words)
            found = sorted((one for one in self.letters.values() if one.matches(words)), key=lambda one: -one.at)
            start, size = int(query.get("pageToken", ["0"])[0]), int(query.get("maxResults", ["100"])[0])
            listed = [{"id": one.id, "threadId": one.thread} for one in found[start : start + size]]
            if start + size < len(found):
                return httpx.Response(200, json={"messages": listed, "nextPageToken": str(start + size)})
            return httpx.Response(
                200,
                json={"messages": listed, "resultSizeEstimate": len(listed)} if listed else {"resultSizeEstimate": 0},
            )
        if parts[0] == "messages" and parts[1] in self.letters:
            letter = self.letters[parts[1]]
            if len(parts) == 2:
                return httpx.Response(200, json=letter.json(query.get("format", ["full"])[0]))
            if len(parts) == 4 and parts[2] == "attachments":
                at = int(parts[3].rsplit("-", 1)[1])
                data = letter.attachments[at][1]
                return httpx.Response(200, json={"size": len(data), "data": b64(data)})
        if parts == ["drafts"] and request.method == "POST":
            sent = json.loads(request.content)["message"]
            raw = sent["raw"]
            message = message_from_bytes(base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)), policy=policy.default)
            draft_id = f"draft{len(self.drafts) + len(self.sent) + 1}"
            self.drafts[draft_id] = (message, sent.get("threadId"))
            made = {"id": f"m-{draft_id}", "threadId": sent.get("threadId") or f"t-{draft_id}", "labelIds": ["DRAFT"]}
            return httpx.Response(200, json={"id": draft_id, "message": made})
        if parts == ["drafts", "send"] and request.method == "POST":
            draft_id = json.loads(request.content)["id"]
            if draft_id not in self.drafts:
                return api_error(404, "Requested entity was not found.", "NOT_FOUND")
            message, thread = self.drafts.pop(draft_id)
            self.sent.append(message)
            return httpx.Response(200, json={"id": f"sent-{draft_id}", "threadId": thread or "t", "labelIds": ["SENT"]})
        if parts[0] == "drafts" and len(parts) == 2 and parts[1] in self.drafts:
            return httpx.Response(200, json={"id": parts[1], "message": {"id": f"m-{parts[1]}"}})
        return api_error(404, "Requested entity was not found.", "NOT_FOUND")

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
        if path.startswith(("/gmail/v1/users/me/", "/v4/spreadsheets")):
            if self.instead:
                instead = self.instead.pop(0)
                if isinstance(instead, Exception):
                    raise instead
                return instead
            if request.headers.get("Authorization", "").removeprefix("Bearer ") not in self.access_tokens:
                return api_error(401, "Request had invalid authentication credentials.", "UNAUTHENTICATED")
            if path.startswith("/gmail/"):
                return self._gmail(request, path.removeprefix("/gmail/v1/users/me"))
        return httpx.Response(404, json={"error": {"code": 404, "message": f"No stand-in for {path}"}})


def connected(app: FastAPI, settings: Settings, google: FakeGoogle | None = None, **more: Any) -> FakeGoogle:
    """Put the pretend Google behind the app. Returns it, to say what the person does there and to read
    what Opsdesk sent."""
    google = google or FakeGoogle()
    http = httpx.AsyncClient(transport=httpx.MockTransport(google))
    server = registered(settings, **more)
    app.state.connections = Connections(app.state.db, server, app.state.vault, http)
    # What agents reach through the connections: the same pretend Google, and nothing waits between tries.
    app.state.naps = Naps()
    hands = Hands.of(
        app.state.db, server, app.state.storage, connections=app.state.connections, intake=app.state.intake
    )
    app.state.hands = replace(hands, gmail=Gmail(Outside(app.state.connections, sleep=app.state.naps), server))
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
