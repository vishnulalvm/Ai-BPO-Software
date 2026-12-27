"""A pretend Google for the tests: its sign-in, its tokens, the account behind them and its mailbox.

``connected(app, settings)`` puts it behind the app, on a server that is registered with Google. No test
reaches the real one.
"""

import base64
import hashlib
import json
import re
import time
from dataclasses import dataclass, field, replace
from email import message_from_bytes, policy
from email.message import EmailMessage
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

import httpx
from fastapi import FastAPI
from pydantic import SecretStr

from opsdesk_api.core.config import Settings
from opsdesk_api.modules.integrations.calls import Outside
from opsdesk_api.modules.integrations.connectors import CONNECTORS
from opsdesk_api.modules.integrations.enums import IntegrationKind
from opsdesk_api.modules.integrations.excel import Excel
from opsdesk_api.modules.integrations.gmail import Gmail
from opsdesk_api.modules.integrations.service import Connections
from opsdesk_api.modules.integrations.sheets import Sheets
from opsdesk_api.runtime.connectors import Hands

from .ai import Naps
from .conftest import Member

GOOGLE = "https://google.test"
APP = "https://app.test"
CALLBACK = f"{APP}/api/v1/oauth/callback"


def registered(settings: Settings, **more: Any) -> Settings:
    """These settings on a server that is registered with Google and with Microsoft. The registrations open
    nothing."""
    return settings.model_copy(
        update={
            "google_client_id": "opsdesk-client",
            "google_client_secret": SecretStr("opsdesk-client-secret"),
            "microsoft_client_id": "opsdesk-ms-client",
            "microsoft_client_secret": SecretStr("opsdesk-ms-secret"),
            "integration_base_urls": {"google": GOOGLE, "microsoft": "https://microsoft.test"},
            "app_url": APP,
        }
        | more
    )


def carried(message: EmailMessage) -> list[tuple[str | None, str, bytes]]:
    """The files that went with a message: the name, the type and the bytes of each."""
    return [
        (part.get_filename(), part.get_content_type(), bytes(part.get_payload(decode=True) or b""))
        for part in message.iter_attachments()
    ]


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


RANGE = re.compile(r"(?:'((?:[^']|'')+)'|([^'!]+))(?:!\$?([A-Z]+)?\$?(\d+)?(?::\$?([A-Z]+)?\$?(\d+)?)?)?")


def column(letters: str) -> int:
    """A column's number, from 1: A is 1, Z is 26, AA is 27."""
    number = 0
    for letter in letters:
        number = number * 26 + ord(letter) - 64
    return number


def letters(number: int) -> str:
    out = ""
    while number:
        number, rest = divmod(number - 1, 26)
        out = chr(65 + rest) + out
    return out


@dataclass
class Workbook:
    """A spreadsheet in the pretend Google: its tabs by name, each a grid of values, in their order."""

    title: str
    tabs: dict[str, list[list[Any]]]

    def cut(self, asked: str) -> tuple[str, int, int, int, int] | None:
        """A range in A1 notation as (tab, first row, last row, first column, last column), from 1."""
        found = RANGE.fullmatch(asked)
        if not found:
            return None
        tab = (found.group(1) or found.group(2)).replace("''", "'")
        if tab not in self.tabs:
            return None
        grid = self.tabs[tab]
        first_column = column(found.group(3)) if found.group(3) else 1
        first_row = int(found.group(4)) if found.group(4) else 1
        whole = found.group(3) is None and found.group(4) is None
        one_cell = not whole and found.group(5) is None and found.group(6) is None
        last_column = column(found.group(5)) if found.group(5) else (first_column if one_cell else 26)
        last_row = int(found.group(6)) if found.group(6) else (first_row if one_cell else max(len(grid), 1000))
        return tab, first_row, last_row, first_column, last_column

    def values(self, asked: str) -> dict[str, Any] | None:
        cut = self.cut(asked)
        if cut is None:
            return None
        tab, first_row, last_row, first_column, last_column = cut
        rows = [
            ["" if cell is None else str(cell) for cell in row[first_column - 1 : last_column]]
            for row in self.tabs[tab][first_row - 1 : last_row]
        ]
        for row in rows:  # as Sheets answers: nothing empty at the end of a row, or of the range
            while row and row[-1] == "":
                row.pop()
        while rows and not rows[-1]:
            rows.pop()
        name = tab if re.fullmatch(r"[A-Za-z0-9_]+", tab) else "'" + tab.replace("'", "''") + "'"
        answer: dict[str, Any] = {
            "range": f"{name}!{letters(first_column)}{first_row}:{letters(last_column)}{last_row}",
            "majorDimension": "ROWS",
        }
        return answer | ({"values": rows} if rows else {})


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
        # How many of the next changes are made without their answer arriving.
        self.lost = 0
        self.letters: dict[str, Letter] = {}
        # Spreadsheets by id. One that is not here is one the account cannot open.
        self.books: dict[str, Workbook] = {}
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
            if request.url.path.startswith(("/gmail/", "/upload/gmail/", "/v4/")) and method in ("", request.method)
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

    def book(self, book_id: str, title: str, **tabs: list[list[Any]]) -> Workbook:
        """A spreadsheet the account can open."""
        self.books[book_id] = Workbook(title, {name.replace("_", " "): rows for name, rows in tabs.items()})
        return self.books[book_id]

    def _sheets(self, request: httpx.Request, path: str) -> httpx.Response:
        query = parse_qs(request.url.query.decode())
        book_id, _, rest = path.strip("/").partition("/")
        book_id, _, whole = book_id.partition(":")
        book = self.books.get(book_id)
        if book is None:
            return api_error(404, "Requested entity was not found.", "NOT_FOUND")
        if whole == "batchUpdate" and request.method == "POST":
            for asked_for in json.loads(request.content)["requests"]:
                rows_out = asked_for["deleteDimension"]["range"]
                names = [name for number, name in enumerate(book.tabs) if number * 111 == rows_out["sheetId"]]
                if not names or rows_out["dimension"] != "ROWS":
                    return api_error(400, "Invalid requests[0].deleteDimension", "INVALID_ARGUMENT")
                # Counted from 0, the end not included. What stands below moves up.
                del book.tabs[names[0]][rows_out["startIndex"] : rows_out["endIndex"]]
            return httpx.Response(200, json={"spreadsheetId": book_id, "replies": [{}]})
        if not rest:
            sheets = [
                {
                    "properties": {
                        "sheetId": number * 111,
                        "title": name,
                        "gridProperties": {"rowCount": max(len(rows), 1000), "columnCount": 26},
                    }
                }
                for number, (name, rows) in enumerate(book.tabs.items())
            ]
            return httpx.Response(200, json={"properties": {"title": book.title}, "sheets": sheets})
        if rest == "values:batchGet":
            found = [book.values(asked) for asked in query.get("ranges", [])]
            for asked, one in zip(query.get("ranges", []), found, strict=True):
                if one is None:
                    return api_error(400, f"Unable to parse range: {asked}", "INVALID_ARGUMENT")
            return httpx.Response(200, json={"spreadsheetId": book_id, "valueRanges": found})
        asked, _, verb = rest.removeprefix("values/").partition(":append")
        cut = book.cut(asked)
        if cut is None or not rest.startswith("values/"):
            return api_error(400, f"Unable to parse range: {asked}", "INVALID_ARGUMENT")
        tab, first_row, _, first_column, _ = cut
        if query.get("valueInputOption") != ["RAW"]:
            return api_error(400, "'valueInputOption' is required but not specified", "INVALID_ARGUMENT")
        rows = json.loads(request.content)["values"]
        grid = book.tabs[tab]
        name = tab if re.fullmatch(r"[A-Za-z0-9_]+", tab) else "'" + tab.replace("'", "''") + "'"
        width = max(len(row) for row in rows)
        if rest.endswith(":append") and request.method == "POST":
            start = len(grid) + 1
            grid += [list(row) for row in rows]
            updated = f"{name}!A{start}:{letters(width)}{start + len(rows) - 1}"
            updates = {"updatedRange": updated, "updatedRows": len(rows), "updatedCells": sum(map(len, rows))}
            return httpx.Response(200, json={"spreadsheetId": book_id, "updates": updates})
        if not verb and request.method == "PUT":
            for down, row in enumerate(rows):
                while len(grid) < first_row + down:
                    grid.append([])
                line = grid[first_row + down - 1]
                line += [""] * (first_column - 1 + len(row) - len(line))
                line[first_column - 1 : first_column - 1 + len(row)] = row
            last = f"{letters(first_column + width - 1)}{first_row + len(rows) - 1}"
            updated = f"{name}!{letters(first_column)}{first_row}" + (
                "" if (len(rows), width) == (1, 1) else f":{last}"
            )
            return httpx.Response(
                200, json={"spreadsheetId": book_id, "updatedRange": updated, "updatedRows": len(rows)}
            )
        return api_error(404, "Requested entity was not found.", "NOT_FOUND")

    def _keep(self, message: EmailMessage, thread: str | None) -> httpx.Response:
        """Save a draft, as ``users.drafts.create`` answers."""
        draft_id = f"draft{len(self.drafts) + len(self.sent) + 1}"
        self.drafts[draft_id] = (message, thread)
        made = {"id": f"m-{draft_id}", "threadId": thread or f"t-{draft_id}", "labelIds": ["DRAFT"]}
        return httpx.Response(200, json={"id": draft_id, "message": made})

    def _upload(self, request: httpx.Request, path: str) -> httpx.Response:
        """A "multipart upload" of a draft: two parts, what is known about it as JSON and then the message
        (https://developers.google.com/workspace/gmail/api/guides/uploads)."""
        kind = request.headers.get("Content-Type", "")
        if path != "/drafts" or request.method != "POST":
            return api_error(404, "Requested entity was not found.", "NOT_FOUND")
        if request.url.params.get("uploadType") != "multipart" or not kind.startswith("multipart/related"):
            return api_error(400, "Bad Request", "INVALID_ARGUMENT")
        whole = message_from_bytes(f"Content-Type: {kind}\r\n\r\n".encode() + request.content, policy=policy.default)
        parts = list(whole.iter_parts())
        types = [part.get_content_type() for part in parts]
        if types != ["application/json", "message/rfc822"]:
            return api_error(400, "Bad Request", "INVALID_ARGUMENT")
        about = json.loads(bytes(parts[0].get_payload(decode=True) or b""))
        return self._keep(parts[1].get_content(), about.get("message", {}).get("threadId"))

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
            return self._keep(message, sent.get("threadId"))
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
        uploads = path.startswith("/upload/")
        form = {} if uploads else {name: values[0] for name, values in parse_qs(request.content.decode()).items()}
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
        if path.startswith(("/gmail/v1/users/me/", "/upload/gmail/v1/users/me/", "/v4/spreadsheets")):
            if self.instead:
                instead = self.instead.pop(0)
                if isinstance(instead, Exception):
                    raise instead
                return instead
            if request.headers.get("Authorization", "").removeprefix("Bearer ") not in self.access_tokens:
                return api_error(401, "Request had invalid authentication credentials.", "UNAUTHENTICATED")
            if uploads:
                return self._upload(request, path.removeprefix("/upload/gmail/v1/users/me"))
            if path.startswith("/gmail/"):
                return self._gmail(request, path.removeprefix("/gmail/v1/users/me"))
            return self._sheets(request, path.removeprefix("/v4/spreadsheets"))
        return httpx.Response(404, json={"error": {"code": 404, "message": f"No stand-in for {path}"}})


MICROSOFT = "https://microsoft.test"


@dataclass
class Sheet:
    """One sheet of a workbook in the pretend OneDrive: a grid of values, and the table it holds, if any."""

    grid: list[list[Any]]
    # A table that covers the grid: its name. Rows added to it land at the end of the grid.
    table: str | None = None


@dataclass
class ExcelFile:
    id: str
    path: str
    sheets: dict[str, Sheet]


def graph_error(status: int, code: str, message: str) -> httpx.Response:
    """An error the way Microsoft Graph gives one."""
    return httpx.Response(status, json={"error": {"code": code, "message": message}})


class FakeMicrosoft:
    """Answers the way Microsoft's sign-in and Microsoft Graph do, for one account and its OneDrive."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        # How many of the next changes are made without their answer arriving.
        self.lost = 0
        self.files: dict[str, ExcelFile] = {}
        self.instead: list[httpx.Response | Exception] = []
        self.email = "accounts@northstar.example"
        self.grants: str | None = None
        self.asked = ""
        self.challenge = ""
        self.issued = 0
        self.refresh_tokens: set[str] = set()
        self.access_tokens: set[str] = set()

    def sign_in(self, url: str) -> str:
        asked = parse_qs(urlsplit(url).query)
        assert urlsplit(url).path == "/organizations/oauth2/v2.0/authorize"
        self.asked, self.challenge = asked["scope"][0], asked["code_challenge"][0]
        return "the-code"

    def file(self, path: str, **sheets: "Sheet | list[list[Any]]") -> ExcelFile:
        """A workbook in the account's OneDrive."""
        made = {
            name.replace("_", " "): sheet if isinstance(sheet, Sheet) else Sheet(sheet)
            for name, sheet in sheets.items()
        }
        one = ExcelFile(f"01NORTHSTAR{len(self.files) + 1:04d}", path, made)
        self.files[one.id] = one
        return one

    def calls(self, method: str = "") -> list[str]:
        return [
            f"{request.method} {request.url.path}"
            for request in self.requests
            if request.url.path.startswith("/v1.0/me/drive") and method in ("", request.method)
        ]

    @staticmethod
    def _item(file: ExcelFile) -> dict[str, Any]:
        folder, _, name = file.path.rpartition("/")
        parent = {"path": f"/drive/root:/{folder}" if folder else "/drive/root:"}
        return {"id": file.id, "name": name, "webUrl": f"https://onedrive.test/{file.path}", "parentReference": parent}

    def _tokens(self) -> dict[str, Any]:
        self.issued += 1
        access = f"ms-access-{self.issued}"
        self.access_tokens.add(access)
        # Microsoft answers with the full names, and leaves out what is not a permission of Graph.
        asked = [scope for scope in self.asked.split() if scope != "offline_access"]
        given = self.grants if self.grants is not None else " ".join(f"https://graph.microsoft.com/{s}" for s in asked)
        # A new refresh token comes with every renewal: the old one is to be thrown away.
        refresh = f"ms-refresh-{self.issued}"
        self.refresh_tokens.add(refresh)
        return {
            "access_token": access,
            "expires_in": 3599,
            "token_type": "Bearer",
            "scope": given,
            "refresh_token": refresh,
        }

    def _workbook(self, request: httpx.Request, file: ExcelFile, rest: str) -> httpx.Response:
        missing = graph_error(404, "ItemNotFound", "The requested resource doesn't exist.")
        if rest == "worksheets":
            listed = [{"name": name, "position": at, "visibility": "Visible"} for at, name in enumerate(file.sheets)]
            return httpx.Response(200, json={"value": listed})
        if rest.startswith("tables/"):
            name, _, what = rest.removeprefix("tables/").partition("/")
            sheet = next((sheet for sheet in file.sheets.values() if sheet.table == name), None)
            if sheet is None:
                return missing
            width = max(len(row) for row in sheet.grid)
            if what == "range":
                return httpx.Response(200, json={"columnCount": width, "rowCount": len(sheet.grid)})
            if what == "dataBodyRange":
                tab = next(key for key, value in file.sheets.items() if value is sheet)
                below = {"rowIndex": 1, "columnIndex": 0, "rowCount": len(sheet.grid) - 1, "columnCount": width}
                return httpx.Response(200, json={"address": f"{tab}!A2:{letters(width)}{len(sheet.grid)}", **below})
            if what.startswith("rows/") and request.method == "DELETE":
                number = int(what.removeprefix("rows/"))
                if number >= len(sheet.grid) - 1:
                    return missing
                del sheet.grid[number + 1]
                return httpx.Response(200)
            rows = json.loads(request.content)["values"]
            if any(len(row) != width for row in rows):
                return graph_error(
                    400, "InvalidArgument", "The argument is invalid or missing or has an incorrect format."
                )
            sheet.grid += rows
            return httpx.Response(201, json={"index": len(sheet.grid) - 2, "values": rows})
        name, _, what = rest.removeprefix("worksheets/").partition("/")
        found_sheet = file.sheets.get(name)
        if found_sheet is None:
            return missing
        grid = found_sheet.grid
        if what == "tables":
            tables = [{"id": found_sheet.table, "name": found_sheet.table}] if found_sheet.table else []
            return httpx.Response(200, json={"value": tables})
        if what == "usedRange(valuesOnly=true)":
            width = max((len(row) for row in grid), default=0)
            # An empty sheet answers with its first cell.
            size = {"rowIndex": 0, "columnIndex": 0, "rowCount": max(len(grid), 1), "columnCount": max(width, 1)}
            return httpx.Response(200, json={"address": f"{name}!A1", **size})
        found = re.fullmatch(r"range\(address='([A-Z]+)(\d+)(?::([A-Z]+)(\d+))?'\)(/delete)?", what)
        if not found:
            return graph_error(400, "BadRequest", f"No stand-in for {what}")
        left, top = column(found.group(1)), int(found.group(2))
        right = column(found.group(3)) if found.group(3) else left
        bottom = int(found.group(4)) if found.group(4) else top
        address = f"{name}!{found.group(1)}{top}" + (f":{found.group(3)}{bottom}" if found.group(3) else "")
        if found.group(5):
            if json.loads(request.content) != {"shift": "Up"}:
                return graph_error(400, "InvalidArgument", "No stand-in for this shift")
            # Only these columns move up: what stands beside the deleted cells stays where it is.
            for at in range(left - 1, right):
                held = [row[at] if at < len(row) else "" for row in grid]
                held = held[: top - 1] + held[bottom:]
                for down, row in enumerate(grid):
                    value = held[down] if down < len(held) else ""
                    if at < len(row) or value != "":
                        row += [""] * (at + 1 - len(row))
                        row[at] = value
            while grid and not any(cell not in ("", None) for cell in grid[-1]):
                grid.pop()
            return httpx.Response(204)
        if request.method == "PATCH":
            rows = json.loads(request.content)["values"]
            if len(rows) != bottom - top + 1 or any(len(row) != right - left + 1 for row in rows):
                return graph_error(
                    400,
                    "InvalidArgument",
                    "The number of rows or columns in the input array doesn't match the size of the range.",
                )
            for down, row in enumerate(rows):
                while len(grid) < top + down:
                    grid.append([])
                line = grid[top + down - 1]
                line += [""] * (right - len(line))
                for across, value in enumerate(row):
                    if value is not None:  # null: leave the cell as it is
                        line[left - 1 + across] = value
            return httpx.Response(200, json={"address": address})
        lines = (grid[number] if number < len(grid) else [] for number in range(top - 1, bottom))
        text = [
            ["" if at >= len(row) or row[at] is None else str(row[at]) for at in range(left - 1, right)]
            for row in lines
        ]
        return httpx.Response(200, json={"address": address, "text": text})

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = unquote(request.url.raw_path.decode().partition("?")[0])
        if path == "/organizations/oauth2/v2.0/token":
            form = {name: values[0] for name, values in parse_qs(request.content.decode()).items()}
            if (form.get("client_id"), form.get("client_secret")) != ("opsdesk-ms-client", "opsdesk-ms-secret"):
                return httpx.Response(401, json={"error": "invalid_client", "error_description": "AADSTS7000215"})
            if form["grant_type"] == "authorization_code":
                challenge = base64.urlsafe_b64encode(hashlib.sha256(form["code_verifier"].encode()).digest())
                if form["code"] != "the-code" or challenge.rstrip(b"=").decode() != self.challenge:
                    return httpx.Response(400, json={"error": "invalid_grant", "error_description": "AADSTS70008"})
                return httpx.Response(200, json=self._tokens())
            if form["refresh_token"] not in self.refresh_tokens:
                return httpx.Response(400, json={"error": "invalid_grant", "error_description": "AADSTS70000"})
            return httpx.Response(200, json=self._tokens())
        if not path.startswith("/v1.0/me"):
            return httpx.Response(404, json={"error": {"code": "NotFound", "message": f"No stand-in for {path}"}})
        if self.instead:
            instead = self.instead.pop(0)
            if isinstance(instead, Exception):
                raise instead
            return instead
        if request.headers.get("Authorization", "").removeprefix("Bearer ") not in self.access_tokens:
            return graph_error(401, "InvalidAuthenticationToken", "Access token has expired or is not yet valid.")
        if path == "/v1.0/me":
            return httpx.Response(200, json={"mail": None, "userPrincipalName": self.email})
        drive = path.removeprefix("/v1.0/me/drive")
        searched = re.fullmatch(r"/root/search\(q='(.*)'\)", drive)
        if searched:
            words = searched.group(1).replace("''", "'").casefold()
            # The search finds every kind of file: Opsdesk keeps the workbooks.
            others = [{"id": "01NOTES", "name": f"{words} notes.docx", "parentReference": {"path": "/drive/root:"}}]
            found_files = [self._item(file) for file in self.files.values() if words in file.path.casefold()]
            return httpx.Response(200, json={"value": [*others, *found_files]})
        if drive.startswith("/root:/"):
            wanted = drive.removeprefix("/root:/").casefold()
            named = next((file for file in self.files.values() if file.path.casefold() == wanted), None)
            if named is None:
                return graph_error(404, "itemNotFound", "The resource could not be found.")
            return httpx.Response(200, json=self._item(named))
        item, _, rest = drive.removeprefix("/items/").partition("/")
        if item not in self.files:
            return graph_error(404, "itemNotFound", "The resource could not be found.")
        if not rest:
            return httpx.Response(200, json=self._item(self.files[item]))
        return self._workbook(request, self.files[item], rest.removeprefix("workbook/"))


def connected(
    app: FastAPI,
    settings: Settings,
    google: FakeGoogle | None = None,
    microsoft: FakeMicrosoft | None = None,
    **more: Any,
) -> FakeGoogle:
    """Put the pretend Google (and, when given, the pretend Microsoft) behind the app. Returns the pretend
    Google, to say what the person does there and to read what Opsdesk sent."""
    google = google or FakeGoogle()

    def answer(request: httpx.Request) -> httpx.Response:
        there: FakeGoogle | FakeMicrosoft = google
        if microsoft is not None and request.url.host == urlsplit(MICROSOFT).hostname:
            there = microsoft
        said = there(request)
        if there.lost and request.method != "GET":
            there.lost -= 1
            raise httpx.ReadTimeout("the answer was lost on the way", request=request)
        return said

    http = httpx.AsyncClient(transport=httpx.MockTransport(answer))
    server = registered(settings, **more)
    app.state.connections = Connections(app.state.db, server, app.state.vault, http)
    # What agents reach through the connections: the same pretend Google, and nothing waits between tries.
    app.state.naps = Naps()
    hands = Hands.of(
        app.state.db, server, app.state.storage, connections=app.state.connections, intake=app.state.intake
    )
    outside = Outside(app.state.connections, sleep=app.state.naps)
    app.state.hands = replace(
        hands, gmail=Gmail(outside, server), sheets=Sheets(outside, server), excel=Excel(outside, server)
    )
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


async def connect(
    member: Member, google: "FakeGoogle | FakeMicrosoft", kind: IntegrationKind = IntegrationKind.GMAIL
) -> dict[str, Any]:
    """Connect the company's account of this kind, the whole way. Gives the integration as it then is."""
    one = await integration(member, kind)
    url = (await member.post(f"/integrations/{one['id']}/connect"))["url"]
    back = await come_back(member, state=parse_qs(urlsplit(url).query)["state"][0], code=google.sign_in(url))
    assert back == {"section": "integrations", "connect": "connected", "integration": one["id"]}, back
    assert set(CONNECTORS[kind].scopes) <= set(google.asked.split())
    return await integration(member, kind)
