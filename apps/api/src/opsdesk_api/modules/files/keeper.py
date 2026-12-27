"""Files that Opsdesk brings in itself: the attachment of an email an agent read.

Such a file gets no trust for coming from a connected account. It goes the way of an upload: a ``files``
row, the bytes into storage, and the same check (size, virus scan, the reader in a child process) before
anything opens it.
"""

from collections.abc import Sequence
from uuid import UUID

import sqlalchemy as sa
import structlog

from opsdesk_api.core.db import Database, utcnow
from opsdesk_api.core.errors import AppError
from opsdesk_api.core.ids import uuid7
from opsdesk_api.modules.agents.models import Agent
from opsdesk_api.modules.chats.enums import ChatState
from opsdesk_api.modules.chats.models import ChatMessage
from opsdesk_api.modules.identity.context import EngineContext
from opsdesk_api.modules.tasks.service import TaskService

from .enums import FileStatus
from .kinds import ACCEPTED, clean_name, extension_of, format_of, size_words
from .models import Attachment, File
from .service import Intake, attach, take_off
from .storage import Storage, key_for

log = structlog.get_logger("opsdesk.files")


class NotKeptError(Exception):
    """The file was not kept. ``str()`` is a sentence that begins with its name in quotes."""


class Keeper:
    def __init__(self, db: Database, storage: Storage, intake: Intake, *, max_bytes: int) -> None:
        self.db = db
        self.storage = storage
        self.intake = intake
        self.max_bytes = max_bytes

    def refusal(self, name: str, size: int) -> str | None:
        """Why a file of this name and size cannot be kept, before its bytes are fetched. None: it can."""
        if format_of(name) is None:
            extension = extension_of(name)
            what = f"{extension} files" if extension else "files without an ending such as .pdf"
            return f"“{name}” cannot be opened: Opsdesk does not read {what}, only {ACCEPTED}."
        if size > self.max_bytes:
            most = self.max_bytes // (1024 * 1024)
            return f"“{name}” is {size_words(size)}. The largest file Opsdesk keeps is {most} MB."
        return None

    async def bring(
        self,
        company_id: UUID,
        name: str,
        data: bytes,
        *,
        made: bool = False,
        agent_id: UUID | None = None,
        owner: UUID | None = None,
    ) -> File:
        """Check the file and keep it, on nothing yet. The caller puts it on a task (``NewTask.found``) or
        drops it (``drop``). Raises ``NotKeptError``.

        ``made``: an agent created it (``agent_id``), or the Opsdesk assistant. ``owner``: the person it was
        created for in a chat, who may then use it like a file they uploaded."""
        name = clean_name(name) or "attachment"
        refusal = self.refusal(name, len(data))
        if refusal is not None:
            raise NotKeptError(refusal)
        if not data:
            raise NotKeptError(f"“{name}” is empty.")
        format_ = format_of(name)
        assert format_ is not None
        now = utcnow()
        async with self.db.acting_for(company_id) as session:
            file = File(
                id=uuid7(),
                company_id=company_id,
                name=name,
                size=len(data),
                status=FileStatus.UPLOADING,
                uploaded_by=owner,
                made=made,
                agent_id=agent_id,
                created_at=now,
            )
            file.storage_key = key_for(company_id, file.id, name, now)
            session.add(file)
            file_id, key = file.id, file.storage_key
        try:
            await self.storage.put(key, data, format_.media_type)
            file = await self.intake.complete(company_id, None, file_id)
        except (AppError, OSError) as error:
            log.warning("file_not_kept", file_id=str(file_id), error=str(error), kind=type(error).__name__)
            await self.drop(company_id, [file_id])
            raise NotKeptError(f"“{name}” could not be checked right now. Try again in a minute.") from error
        if file.status is not FileStatus.READY:
            raise NotKeptError(file.problem or f"“{name}” cannot be read.")
        return file

    async def drop(self, company_id: UUID, file_ids: Sequence[UUID]) -> None:
        """These files went on nothing after all: nothing keeps them, and the janitor takes them out of storage."""
        if not file_ids:
            return
        async with self.db.acting_for(company_id) as session:
            await session.execute(
                sa.update(File)
                .where(File.company_id == company_id, File.id.in_(file_ids), File.status != FileStatus.REJECTED)
                .values(status=FileStatus.REMOVED)
            )

    async def keep(self, company_id: UUID, task_id: UUID, name: str, data: bytes, *, who: str, source: str) -> File:
        """Check the file and put it on the task. ``who`` brought it in (the agent's name) and from where
        (``source``, such as "an email in Gmail"): the task's log says so.

        A file of this name and size that is on the task already is that file: a step that runs twice
        keeps it once. Raises ``NotKeptError``.
        """
        name = clean_name(name) or "attachment"
        have = await self._on_task(company_id, task_id, name, len(data))
        if have is not None:
            return have
        return await self.put(company_id, task_id, await self.bring(company_id, name, data), who=who, source=source)

    async def _on_task(self, company_id: UUID, task_id: UUID, name: str, size: int) -> File | None:
        async with self.db.acting_for(company_id) as session:
            have = await session.scalar(
                sa.select(File)
                .join(Attachment, Attachment.file_id == File.id)
                .where(
                    File.company_id == company_id,
                    Attachment.task_id == task_id,
                    File.name == name,
                    File.size == size,
                    File.status == FileStatus.READY,
                )
                .limit(1)
            )
            if have is not None:
                session.expunge(have)
            return have

    async def put(self, company_id: UUID, task_id: UUID, file: File, *, who: str, source: str) -> File:
        """Put a file that was brought in (``bring``) on a task. One of this name and size that is on the
        task already is that file: the new one is let go. Raises ``NotKeptError``."""
        have = await self._on_task(company_id, task_id, file.name, file.size)
        if have is not None and have.id != file.id:
            await self.drop(company_id, [file.id])
            return have
        try:
            async with self.db.acting_for(company_id) as session:
                tasks = TaskService(session, EngineContext(company_id, who))
                await tasks.take(task_id, file, f"{who} saved “{file.name}” from {source}")
        except AppError as error:
            await self.drop(company_id, [file.id])
            raise NotKeptError(f"“{file.name}” was not saved: {error.detail}") from error
        return file

    async def brought(self, company_id: UUID, file_id: UUID) -> File | None:
        """A file that ``bring`` kept, by its id."""
        async with self.db.acting_for(company_id) as session:
            file = await session.get(File, file_id)
            if file is None or file.company_id != company_id or file.status is not FileStatus.READY:
                return None
            session.expunge(file)
            return file

    # Files that agents create

    async def make_for_task(
        self, company_id: UUID, task_id: UUID, name: str, data: bytes, agent: Agent, *, instead_of: UUID | None = None
    ) -> File:
        """Put a file that ``agent`` created on the task. One an agent created there under this name before
        is replaced, so a step that runs again, or corrects its work, leaves one file; so is the file
        ``instead_of``, whatever its name. A person's file is never replaced: this one then gets a name of
        its own. Raises ``NotKeptError``."""
        on_task = sa.select(File).join(Attachment, Attachment.file_id == File.id).where(Attachment.task_id == task_id)
        name = await self._free_name(company_id, on_task, name)
        file = await self.bring(company_id, name, data, made=True, agent_id=agent.id)
        try:
            async with self.db.acting_for(company_id) as session:
                await TaskService(session, EngineContext(company_id, agent.name)).hand_over(
                    task_id, file, instead_of=instead_of
                )
        except AppError as error:
            await self.drop(company_id, [file.id])
            raise NotKeptError(f"“{file.name}” was not kept: {error.detail}") from error
        return file

    async def make_for_answer(
        self, company_id: UUID, message_id: UUID, name: str, data: bytes, *, agent_id: UUID | None, owner: UUID
    ) -> File:
        """Put a file that was created for a chat answer with that answer. One of this name that is with the
        answer already is replaced. Raises ``NotKeptError``."""
        with_answer = (
            sa.select(File).join(Attachment, Attachment.file_id == File.id).where(Attachment.message_id == message_id)
        )
        file = await self.bring(company_id, name, data, made=True, agent_id=agent_id, owner=owner)
        async with self.db.acting_for(company_id) as session:
            answer = await session.scalar(
                sa.select(ChatMessage)
                .where(ChatMessage.company_id == company_id, ChatMessage.id == message_id)
                .with_for_update()
            )
            stands = answer is not None and answer.state is ChatState.WRITING
            if stands:
                before = await session.scalars(with_answer.where(File.company_id == company_id))
                for old in [old for old in before if old.name.casefold() == file.name.casefold()]:
                    await take_off(session, old, message_id=message_id)
                attach(session, [file], message_id=message_id)
        if not stands:
            await self.drop(company_id, [file.id])
            raise NotKeptError(f"“{file.name}” was not kept: the answer was stopped.")
        return file

    async def _free_name(self, company_id: UUID, among: "sa.Select[File]", name: str) -> str:
        """``name``, or “name (2)” where a person's file has it."""
        name = clean_name(name) or "file"
        async with self.db.acting_for(company_id) as session:
            files = (await session.scalars(among.where(File.company_id == company_id, ~File.made))).all()
            theirs = {file.name.casefold() for file in files}
        ending = extension_of(name)
        stem, free, again = name.removesuffix(ending) if ending else name, name, 2
        while free.casefold() in theirs:
            free, again = f"{stem} ({again}){ending}", again + 1
        return free
