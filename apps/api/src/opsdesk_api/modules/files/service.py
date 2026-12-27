"""Files people attach: reserving a place, checking what arrived, handing out links, attaching.

::

    POST /files {name, size}        a row ("uploading") and a ticket: where the browser sends the bytes
    PUT  <ticket url>               browser → storage, not through here
    POST /files/{id}/complete       Intake.complete: the bytes are checked (size, virus scan, what the file
                                    really is, its text) → "ready", or "rejected" with the reason
    … files: [id] on a new task, a chat message, POST /tasks/{id}/files       attached (``attach``)

A file is checked once, before anything can use it, and only a ready file can be attached. Checking is done
while the request waits: it takes a second or two, and the person is looking at the file's progress.
"""

import asyncio
import contextlib
import tempfile
from collections.abc import Sequence
from datetime import timedelta
from pathlib import Path
from typing import Any
from uuid import UUID

import sqlalchemy as sa
import structlog
from sqlalchemy.ext.asyncio import AsyncSession

from opsdesk_api.core.db import Database, utcnow
from opsdesk_api.core.errors import AppError, ConflictError, InvalidError, NotFoundError, UnavailableError
from opsdesk_api.core.ids import uuid7
from opsdesk_api.modules.chats.models import Chat, ChatMessage
from opsdesk_api.modules.identity.context import CompanyContext

from .enums import FileKind, FileStatus
from .kinds import ACCEPTED, clean_name, extension_of, format_of, size_words
from .models import Attachment, File
from .preview import view_apart
from .reader import CheckFailedError, Found, read_apart
from .scanner import Scanner, ScannerDownError
from .storage import Link, Storage, Ticket, key_for, view_key

log = structlog.get_logger("opsdesk.files")

# A check takes seconds. One that has not ended after this long died with its process, and may be run again.
CHECK_LOST_SECONDS = 180
FILES_AT_MOST = 10


def described(file: File) -> str:
    """A file in a few words, for lists: “invoice.pdf” (PDF, 2 pages, 184 KB)."""
    format_ = format_of(file.name)
    what = format_.a.split(" ", 1)[1] if format_ else "file"
    parts = [what[:1].upper() + what[1:]]
    if file.pages and file.kind and file.kind.value in ("pdf", "sheet"):
        unit = "page" if file.kind.value == "pdf" else "sheet"
        parts.append(f"{file.pages} {unit}{'' if file.pages == 1 else 's'}")
    parts.append(size_words(file.size))
    return f"“{file.name}” ({', '.join(parts)})"


async def claim_files(
    session: AsyncSession, company_id: UUID, user_id: UUID, ids: Sequence[UUID], *, at_most: int = FILES_AT_MOST
) -> list[File]:
    """The files with these ids, in this order, when this person may attach them: they uploaded them, and
    each is ready. Raises ``InvalidError`` otherwise."""
    wanted = list(dict.fromkeys(ids))
    if not wanted:
        return []
    if len(wanted) > at_most:
        raise InvalidError(f"Attach at most {at_most} files.", field="files")
    rows = await session.scalars(
        sa.select(File).where(File.company_id == company_id, File.id.in_(wanted), File.uploaded_by == user_id)
    )
    found = {file.id: file for file in rows}
    files: list[File] = []
    for file_id in wanted:
        file = found.get(file_id)
        if file is None:
            raise InvalidError("A file you attached no longer exists. Attach it again.", field="files")
        if file.status is FileStatus.REJECTED:
            raise InvalidError(file.problem or f"“{file.name}” cannot be used.", field="files")
        if file.status is FileStatus.REMOVED:
            raise InvalidError(f"“{file.name}” is no longer kept. Attach it again.", field="files")
        if file.status is not FileStatus.READY:
            raise InvalidError(f"“{file.name}” is not ready yet. Wait until it has been checked.", field="files")
        files.append(file)
    return files


def attach(
    session: AsyncSession,
    files: Sequence[File],
    *,
    task_id: UUID | None = None,
    message_id: UUID | None = None,
    agent_id: UUID | None = None,
) -> None:
    """Put the files on a task, with a chat message or with an agent, in this order."""
    now = utcnow()
    for place, file in enumerate(files):
        # Rows written together would have one time and ids in no order: a microsecond each keeps their order.
        at = now + timedelta(microseconds=place)
        session.add(
            Attachment(
                id=uuid7(),
                company_id=file.company_id,
                file_id=file.id,
                task_id=task_id,
                message_id=message_id,
                agent_id=agent_id,
                at=at,
            )
        )


class NoPreviewError(AppError):
    status, code, title = 422, "no-preview", "No preview"


class FileService:
    def __init__(self, session: AsyncSession, context: CompanyContext, storage: Storage, *, max_bytes: int) -> None:
        self.session = session
        self.context = context
        self.storage = storage
        self.max_bytes = max_bytes

    async def start(self, name: str, size: int) -> tuple[File, Ticket]:
        """Reserve a place for a file of this name and size. Nothing is stored yet."""
        name = clean_name(name)
        if not name:
            raise InvalidError("Give the file a name.", field="name")
        format_ = format_of(name)
        if format_ is None:
            extension = extension_of(name)
            what = f"{extension} files" if extension else "files without an ending such as .pdf"
            raise InvalidError(f"Opsdesk cannot read {what}. Attach a {ACCEPTED} file.", field="name")
        if size > self.max_bytes:
            raise InvalidError(
                f"“{name}” is {size_words(size)}. The largest file you can attach is "
                f"{self.max_bytes // (1024 * 1024)} MB.",
                field="size",
            )
        now = utcnow()
        file = File(
            id=uuid7(),
            company_id=self.context.company_id,
            name=name,
            size=size,
            status=FileStatus.UPLOADING,
            uploaded_by=self.context.user.id,
            created_at=now,
        )
        file.storage_key = key_for(file.company_id, file.id, name, now)
        self.session.add(file)
        await self.session.flush()
        ticket = await self.storage.ticket(file.storage_key, size=size, media_type=format_.media_type)
        return file, ticket

    async def visible(self, file_id: UUID) -> File:
        """A file this person may see: one they uploaded, one on a task or with an agent, or one in a chat of
        theirs."""
        company_id, user_id = self.context.company_id, self.context.user.id
        for_everyone = sa.exists().where(
            Attachment.file_id == File.id, sa.or_(Attachment.task_id.is_not(None), Attachment.agent_id.is_not(None))
        )
        in_my_chat = (
            sa.exists()
            .where(Attachment.file_id == File.id, Attachment.message_id == ChatMessage.id)
            .where(ChatMessage.chat_id == Chat.id, Chat.user_id == user_id)
        )
        file = await self.session.scalar(
            sa.select(File).where(
                File.company_id == company_id,
                File.id == file_id,
                sa.or_(File.uploaded_by == user_id, for_everyone, in_my_chat),
            )
        )
        if file is None:
            raise NotFoundError("This file does not exist.")
        return file

    async def openable(self, file_id: UUID) -> File:
        """A file this person may see and that is there to be opened."""
        file = await self.visible(file_id)
        if file.status is FileStatus.REMOVED:
            raise ConflictError(f"“{file.name}” is no longer kept.")
        if file.status is not FileStatus.READY or file.media_type is None:
            raise ConflictError(f"“{file.name}” is not ready to be opened.")
        return file

    async def link(self, file_id: UUID, *, view: bool) -> Link:
        """An address the file can be fetched from for a few minutes. ``view``: to look at in the browser
        (a PDF as it is, an image as its JPEG); otherwise a download of the file as it was uploaded."""
        file = await self.openable(file_id)
        assert file.media_type is not None
        if view and file.has_view:
            stem = file.name.rsplit(".", 1)[0]
            return await self.storage.link(
                view_key(file.storage_key), name=f"{stem}.jpg", media_type="image/jpeg", inline=True
            )
        return await self.storage.link(file.storage_key, name=file.name, media_type=file.media_type, inline=view)

    async def discard(self, file_id: UUID) -> None:
        """Take back a file that was uploaded but not attached to anything. Its bytes go with the next
        tidying (``janitor``)."""
        file = await self.session.scalar(
            sa.select(File)
            .where(
                File.company_id == self.context.company_id,
                File.id == file_id,
                File.uploaded_by == self.context.user.id,
            )
            .with_for_update()
        )
        if file is None:
            return  # already gone: taking back twice is fine
        attached = await self.session.scalar(sa.select(sa.exists().where(Attachment.file_id == file.id)))
        if attached:
            raise ConflictError(f"“{file.name}” is attached to a task, a message or an agent. Remove it there.")
        file.status = FileStatus.REMOVED


async def drop_if_unattached(session: AsyncSession, file: File) -> None:
    """After an attachment was taken away: a file that is on nothing any more is no longer kept."""
    await session.flush()
    if not await session.scalar(sa.select(sa.exists().where(Attachment.file_id == file.id))):
        file.status = FileStatus.REMOVED


async def take_off(
    session: AsyncSession,
    file: File,
    *,
    task_id: UUID | None = None,
    message_id: UUID | None = None,
    agent_id: UUID | None = None,
) -> None:
    """Take a file off this task, or away from this message or agent. One that is on nothing else is no longer
    kept."""
    if task_id is not None:
        place = Attachment.task_id == task_id
    elif agent_id is not None:
        place = Attachment.agent_id == agent_id
    else:
        place = Attachment.message_id == message_id
    await session.execute(sa.delete(Attachment).where(place, Attachment.file_id == file.id))
    await drop_if_unattached(session, file)


class Intake:
    """Checks the files that arrive. One per process: it limits how many are read at the same time."""

    def __init__(
        self, db: Database, storage: Storage, scanner: Scanner | None, *, check_seconds: float, at_once: int = 2
    ) -> None:
        self.db = db
        self.storage = storage
        self.scanner = scanner
        self.check_seconds = check_seconds
        self._slots = asyncio.Semaphore(at_once)

    async def complete(self, company_id: UUID, user_id: UUID | None, file_id: UUID) -> File:
        """The upload is done: check the file and return it, ready or rejected. Safe to call again.

        ``user_id``: the person whose upload it is. None: the file was put into storage by Opsdesk itself.
        """
        async with self.db.acting_for(company_id) as session:
            query = sa.select(File).where(File.company_id == company_id, File.id == file_id)
            if user_id is not None:
                query = query.where(File.uploaded_by == user_id)
            file = await session.scalar(query.with_for_update())
            if file is None:
                raise NotFoundError("This file does not exist.")
            if file.status is FileStatus.CHECKING and file.checking_since is not None:
                if (utcnow() - file.checking_since).total_seconds() < CHECK_LOST_SECONDS:
                    raise ConflictError(f"“{file.name}” is being checked right now.")
            elif file.status is not FileStatus.UPLOADING:
                session.expunge(file)
                return file
            file.status, file.checking_since = FileStatus.CHECKING, utcnow()
            key, name, size = file.storage_key, file.name, file.size

        try:
            async with self._slots:
                found, scanned = await self._check(key, name, size)
        except BaseException as error:
            # Not the file's fault (the scanner is down, storage did not answer, this process is stopping):
            # the upload stands and can be checked again.
            await asyncio.shield(self._back(company_id, file_id))
            if isinstance(error, ScannerDownError | CheckFailedError | OSError):
                log.error("file_check_failed", file_id=str(file_id), error=str(error), kind=type(error).__name__)
                raise UnavailableError(f"“{name}” could not be checked right now. Try again in a minute.") from error
            raise
        if found is None:
            await self._back(company_id, file_id)
            raise ConflictError(f"“{name}” did not arrive. Attach it again.")

        format_ = format_of(name)
        values: dict[str, object] = {"checked_at": utcnow(), "scanned": scanned, "sha256": found.sha256 or None}
        if found.problem or format_ is None:
            await self.storage.delete(key, view_key(key))  # nothing keeps a file that was refused
            values |= {
                "status": FileStatus.REJECTED,
                "problem": f"“{name}” {found.problem or 'cannot be read.'}",
                "purged_at": utcnow(),
            }
        else:
            values |= {
                "status": FileStatus.READY,
                "kind": format_.kind,
                "media_type": format_.media_type,
                "pages": found.pages,
                "text": found.text or None,
                "has_view": found.view,
            }
        return await self._settle(company_id, file_id, **values)

    async def preview(self, file: File) -> dict[str, Any]:
        """What the file holds, to be shown on a screen (``preview.view``)."""
        if file.kind in (FileKind.PDF, FileKind.IMAGE):
            raise NoPreviewError(f"“{file.name}” is shown from the file itself.")
        try:
            async with self._slots, self.storage.on_disk(file.storage_key) as path:
                found = await view_apart(path, file.name, seconds=self.check_seconds)
        except (CheckFailedError, OSError) as error:
            log.error("file_preview_failed", file_id=str(file.id), error=str(error), kind=type(error).__name__)
            raise UnavailableError(
                f"“{file.name}” could not be shown right now. Try again in a minute, or download it."
            ) from error
        if found is None:
            raise NoPreviewError(f"“{file.name}” cannot be shown here. Download it to open it.")
        return found

    async def _check(self, key: str, name: str, size: int) -> tuple[Found | None, bool]:
        """What the file is, and whether it was scanned. None: nothing arrived."""
        stored = await self.storage.size(key)
        if stored is None:
            return None, False
        if stored != size:
            return Found(problem="did not arrive whole. Attach it again."), False
        async with self.storage.on_disk(key) as path:
            if self.scanner is not None:
                caught = await self.scanner.scan(path)
                if caught is not None:
                    log.warning("file_refused_by_scanner", key=key, found=caught)
                    return Found(problem=f"was stopped by the virus scanner ({caught}). It was not kept."), True
            with tempfile.TemporaryDirectory(prefix="opsdesk-view-") as folder:
                view = Path(folder) / "view.jpg"
                found = await read_apart(path, name, view, seconds=self.check_seconds)
                if found.view and not found.problem:
                    await self.storage.put(view_key(key), await asyncio.to_thread(view.read_bytes), "image/jpeg")
        return found, self.scanner is not None

    async def _back(self, company_id: UUID, file_id: UUID) -> None:
        with contextlib.suppress(NotFoundError):
            await self._settle(company_id, file_id, status=FileStatus.UPLOADING, checking_since=None)

    async def _settle(self, company_id: UUID, file_id: UUID, **values: object) -> File:
        async with self.db.acting_for(company_id) as session:
            file = await session.scalar(
                sa.update(File)
                .where(File.company_id == company_id, File.id == file_id, File.status == FileStatus.CHECKING)
                .values(**values)
                .returning(File)
                .execution_options(populate_existing=True)
            )
            if file is None:  # removed while it was checked
                raise NotFoundError("This file does not exist.")
            session.expunge(file)
            return file
