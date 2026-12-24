"""A company's Gmail mailbox: find messages, read one, fetch an attachment, save a draft, send a draft.

Plain calls of the Gmail API through ``Outside``. Nothing here decides whether a message may be sent:
``send`` is called only by the message step of a workflow, after its own checks (``runtime.mail``).
"""

import base64
import binascii
import json
import re
import secrets
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email import policy
from email.message import EmailMessage
from email.utils import getaddresses, parseaddr
from typing import Any
from uuid import UUID

from opsdesk_api.core.config import Settings
from opsdesk_api.modules.files.reader import plain

from .calls import ApiError, Outside
from .connectors import GoogleAddresses
from .enums import IntegrationKind

GMAIL = IntegrationKind.GMAIL
HEADERS = (
    "From",
    "To",
    "Cc",
    "Subject",
    "Date",
    "Message-ID",
    "References",
    "Reply-To",
    "Auto-Submitted",
    "Precedence",
    "List-Id",
)
# What ``Precedence`` says on mail no person wrote: newsletters, mailing lists, automatic replies.
MACHINE_PRECEDENCE = frozenset({"bulk", "junk", "list", "auto_reply"})
PAGE = 100
ADDRESS = re.compile(r"^[^@\s<>\"',;]+@[^@\s<>\"',;]+\.[^@\s<>\"',;]+$")


@dataclass(frozen=True)
class Attached:
    name: str
    size: int
    media_type: str
    # Gmail's handle for the bytes. It is long and changes from one reading to the next: people and models
    # name an attachment by its file name.
    handle: str = field(repr=False)


@dataclass(frozen=True)
class Mail:
    id: str
    thread: str
    sender: str
    to: str
    cc: str
    subject: str
    at: datetime | None
    snippet: str
    # The Message-ID header, and the ones it answers: what a reply names so mail programs thread it.
    message_id: str = ""
    references: str = ""
    reply_to: str = ""
    labels: tuple[str, ...] = ()
    # Sent by a machine: an automatic reply, a mailing list, a newsletter (RFC 3834). Answering such mail
    # without a person looking is how two mailboxes write to each other for ever.
    automatic: bool = False
    # Only on a message that was read in full.
    text: str = ""
    attachments: tuple[Attached, ...] = ()

    @property
    def answer_to(self) -> str:
        """Where a reply goes."""
        return self.reply_to or self.sender


@dataclass(frozen=True)
class Enclosed:
    """A file that goes out with a message."""

    name: str
    media_type: str
    data: bytes = field(repr=False)


@dataclass(frozen=True)
class Draft:
    id: str
    message: str
    thread: str


class BadAddressError(ValueError):
    """What was given as a recipient is not an email address. ``str()`` says which."""


def addresses(text: str) -> list[str]:
    """The addresses in "A <a@x.in>, b@y.in". Raises ``BadAddressError`` for anything that is not one."""
    if "\n" in text or "\r" in text:
        raise BadAddressError("A recipient must be on one line.")
    text = text.replace(";", ",")
    found = [address.strip() for _, address in getaddresses([text]) if address.strip()]
    if not all(ADDRESS.match(address) for address in found):
        # Say it in the person's words: the parser has taken "Mr Mehta" apart by now.
        typed = [piece.strip() for piece in text.split(",") if piece.strip()]
        wrong = next((piece for piece in typed if not ADDRESS.match(parseaddr(piece)[1])), text.strip())
        raise BadAddressError(f"“{wrong}” is not an email address.")
    return list(dict.fromkeys(found))


def _decoded(data: str) -> bytes:
    try:
        return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))
    except (binascii.Error, ValueError):
        return b""


def _parts(part: Mapping[str, Any]) -> Iterator[Mapping[str, Any]]:
    yield part
    for inner in part.get("parts") or []:
        if isinstance(inner, Mapping):
            yield from _parts(inner)


def _text(payload: Mapping[str, Any]) -> str:
    """The words of the message: its plain-text part, or its HTML part without the markup."""
    bodies: dict[str, list[str]] = {"text/plain": [], "text/html": []}
    for part in _parts(payload):
        kind = str(part.get("mimeType", "")).lower()
        body = part.get("body") or {}
        if kind in bodies and not part.get("filename") and body.get("data"):
            bodies[kind].append(_decoded(body["data"]).decode("utf-8", errors="replace"))
    if any(text.strip() for text in bodies["text/plain"]):
        return "\n".join(bodies["text/plain"]).strip()
    return "\n".join(line.strip() for line in plain("\n".join(bodies["text/html"])).splitlines() if line.strip())


def _mail(raw: Mapping[str, Any], *, full: bool) -> Mail:
    payload = raw.get("payload") or {}
    headers = {
        str(header.get("name", "")).lower(): " ".join(str(header.get("value", "")).split())
        for header in payload.get("headers") or []
    }
    try:
        at = datetime.fromtimestamp(int(raw["internalDate"]) / 1000, UTC)
    except (KeyError, ValueError, TypeError, OverflowError, OSError):
        at = None
    attachments = tuple(
        Attached(
            name=str(part["filename"]),
            size=int((part.get("body") or {}).get("size") or 0),
            media_type=str(part.get("mimeType") or "application/octet-stream"),
            handle=str((part.get("body") or {}).get("attachmentId") or ""),
        )
        for part in _parts(payload)
        if part.get("filename") and (part.get("body") or {}).get("attachmentId")
    )
    return Mail(
        id=str(raw.get("id", "")),
        thread=str(raw.get("threadId", "")),
        sender=headers.get("from", ""),
        to=headers.get("to", ""),
        cc=headers.get("cc", ""),
        subject=headers.get("subject", ""),
        at=at,
        snippet=" ".join(str(raw.get("snippet", "")).split()),
        message_id=headers.get("message-id", ""),
        references=headers.get("references", ""),
        reply_to=headers.get("reply-to", ""),
        labels=tuple(str(label) for label in raw.get("labelIds") or []),
        automatic=(
            headers.get("auto-submitted", "no").lower() != "no"
            or headers.get("precedence", "").lower() in MACHINE_PRECEDENCE
            or bool(headers.get("list-id"))
        ),
        text=_text(payload) if full else "",
        attachments=attachments if full else (),
    )


class Gmail:
    def __init__(self, outside: Outside, settings: Settings) -> None:
        self.outside = outside
        google = GoogleAddresses.of(settings)
        self.base = f"{google.gmail}/users/me"
        self.upload = f"{google.gmail_upload}/users/me"

    async def _call(self, company_id: UUID, method: str, path: str, **more: Any) -> Any:
        return await self.outside.call(company_id, GMAIL, method, f"{self.base}{path}", **more)

    async def address(self, company_id: UUID) -> str:
        """The mailbox's own address."""
        return str((await self._call(company_id, "GET", "/profile")).get("emailAddress", ""))

    async def ids(self, company_id: UUID, query: str, *, limit: int) -> list[str]:
        """The ids of the messages Gmail's own search finds for these words, newest first."""
        ids: list[str] = []
        page: str | None = None
        while len(ids) < limit:
            params = {"q": query, "maxResults": min(limit - len(ids), PAGE)} | ({"pageToken": page} if page else {})
            found = await self._call(company_id, "GET", "/messages", params=params)
            ids += [str(message["id"]) for message in found.get("messages") or [] if message.get("id")]
            page = found.get("nextPageToken")
            if not page:
                break
        return ids[:limit]

    async def search(self, company_id: UUID, query: str, *, limit: int = 10) -> list[Mail]:
        """The messages Gmail's own search finds, newest first: who, when, subject and first words."""
        heads: list[Mail] = []
        for message_id in await self.ids(company_id, query, limit=limit):
            heads.append(await self.read(company_id, message_id, full=False))
        return heads

    async def read(self, company_id: UUID, message_id: str, *, full: bool = True) -> Mail:
        params: list[tuple[str, Any]] = [("format", "full" if full else "metadata")]
        if not full:
            params += [("metadataHeaders", name) for name in HEADERS]
        raw = await self._call(company_id, "GET", f"/messages/{_segment(message_id)}", params=params)
        return _mail(raw, full=full)

    async def attachment(self, company_id: UUID, message_id: str, attached: Attached) -> bytes:
        raw = await self._call(
            company_id, "GET", f"/messages/{_segment(message_id)}/attachments/{_segment(attached.handle)}"
        )
        return _decoded(str(raw.get("data", "")))

    async def draft(
        self,
        company_id: UUID,
        *,
        to: Sequence[str],
        subject: str,
        body: str,
        answers: Mail | None = None,
        files: Sequence[Enclosed] = (),
    ) -> Draft:
        """Save a draft in the mailbox. ``answers``: the message it replies to, so it lands in that thread.
        ``files``: what is attached to it. The caller keeps them to a size Gmail sends."""
        message = EmailMessage()
        if to:
            message["To"] = ", ".join(to)
        message["Subject"] = " ".join(subject.split())
        if answers is not None and answers.message_id:
            message["In-Reply-To"] = answers.message_id
            message["References"] = f"{answers.references} {answers.message_id}".strip()
        message.set_content(body)
        for file in files:
            maintype, _, subtype = file.media_type.partition("/")
            # What Opsdesk writes as text is UTF-8. A mail program that is not told shows ₹ as three other signs.
            told = {"charset": "utf-8"} if maintype == "text" else {}
            message.add_attachment(file.data, maintype=maintype, subtype=subtype, filename=file.name, params=told)
        about: dict[str, Any] = {"threadId": answers.thread} if answers is not None and answers.thread else {}
        if files:
            made = await self._upload(company_id, "/drafts", {"message": about}, message)
        else:
            raw = base64.urlsafe_b64encode(message.as_bytes()).decode()
            made = await self._call(company_id, "POST", "/drafts", json={"message": {"raw": raw} | about})
        inner = made.get("message") or {}
        return Draft(
            id=str(made.get("id", "")), message=str(inner.get("id", "")), thread=str(inner.get("threadId", ""))
        )

    async def _upload(self, company_id: UUID, path: str, about: Mapping[str, Any], message: EmailMessage) -> Any:
        """Send a message as Gmail takes large ones: a "multipart upload", what is known about it as JSON and
        then the message itself (https://developers.google.com/workspace/gmail/api/guides/uploads). How much the
        JSON address takes is written nowhere; for this one it is (``runtime.enclosures.ATTACHED_BYTES``)."""
        line = f"opsdesk-{secrets.token_hex(16)}"
        body = b"\r\n".join(
            [
                f"--{line}".encode(),
                b"Content-Type: application/json; charset=UTF-8",
                b"",
                json.dumps(about).encode(),
                f"--{line}".encode(),
                b"Content-Type: message/rfc822",
                b"",
                message.as_bytes(policy=policy.SMTP),
                f"--{line}--".encode(),
                b"",
            ]
        )
        return await self.outside.call(
            company_id,
            GMAIL,
            "POST",
            f"{self.upload}{path}",
            params={"uploadType": "multipart"},
            content=body,
            content_type=f"multipart/related; boundary={line}",
        )

    async def has_draft(self, company_id: UUID, draft_id: str) -> bool:
        """Whether the draft is still in the mailbox: a person may have sent or deleted it there."""
        try:
            await self._call(company_id, "GET", f"/drafts/{_segment(draft_id)}", params={"format": "minimal"})
        except ApiError as error:
            if error.status == 404:
                return False
            raise
        return True

    async def send(self, company_id: UUID, draft_id: str) -> str:
        """Send a saved draft as it is. Gives the id of the message that was sent."""
        sent = await self._call(company_id, "POST", "/drafts/send", json={"id": draft_id})
        return str(sent.get("id", ""))


def _segment(value: str) -> str:
    """An id as one part of an address. Gmail's ids are letters, digits, ``-`` and ``_``: anything else is
    not an id, and must not become part of a path."""
    if not re.fullmatch(r"[A-Za-z0-9_\-]{1,1024}", value):
        raise ApiError(404, "There is no message or attachment with this id.")
    return value
