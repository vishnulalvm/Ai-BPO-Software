"""How an agent reads the files attached to its task or sent in its chat, and the files that stay with it.

The model is told which files there are (``listed``) and opens one with ``read_file``. What it gets depends
on the file:

- An image, and a PDF of a few pages, is handed over as it is: the model looks at it, so a scan, a stamp or
  a table reads the way a person sees it.
- Everything else (a spreadsheet, a Word document, an email, a long PDF with text in it) is given as the
  text that was read from it when it was uploaded, a part at a time.

Opening is a tool call and not part of every prompt, because a file costs far more to read than a step's
words, and most steps of a task work from what an earlier step found.
"""

from collections.abc import Sequence
from dataclasses import dataclass, field
from uuid import UUID

import sqlalchemy as sa
from pydantic import Field

from opsdesk_api.core.db import Database
from opsdesk_api.modules.chats.models import ChatMessage
from opsdesk_api.modules.files.enums import FileKind, FileStatus
from opsdesk_api.modules.files.models import Attachment, File
from opsdesk_api.modules.files.service import described
from opsdesk_api.modules.files.storage import Storage, view_key

from .chat import Seen
from .guard import MATERIAL, fenced
from .tools import Args, Opened, Reach, Tool

# A PDF of at most this many pages and bytes is looked at. A longer one is read as text.
LOOK_PAGES = 10
LOOK_BYTES = 8 * 1024 * 1024
# What one step or answer may look at in all: files handed over as they are.
LOOK_BYTES_IN_ALL = 20 * 1024 * 1024
# Characters of a file's text given per call.
PART_CHARS = 30_000

NO_LONGER_KEPT = "is no longer kept: it was removed, or the company's time for keeping files is over"


def listed(files: Sequence[File]) -> list[str]:
    """The files as lines of a prompt: what each is, and whether it can still be opened."""
    return [described(file) if file.status is FileStatus.READY else f"“{file.name}” (no longer kept)" for file in files]


async def files_of(db: Database, company_id: UUID, agent_id: UUID | None) -> list[File]:
    """The files that stay with the agent, in the order they were added. It can open them in every task and
    chat."""
    if agent_id is None:
        return []
    query = sa.select(File).join(Attachment, Attachment.file_id == File.id)
    query = query.where(File.company_id == company_id, Attachment.agent_id == agent_id)
    async with db.acting_for(company_id) as session:
        return list((await session.scalars(query.order_by(Attachment.at, Attachment.id))).all())


def files_block(files: Sequence[str]) -> str:
    """The paragraph of a system prompt that names the files that stay with the agent (``listed``). Empty when
    it has none. A file's name is whatever the person's file was called, so the list is content."""
    if not files:
        return ""
    return (
        "Your files\n"
        "People at the company gave you these files to use in all your work, such as a price list or a form. Open "
        "one with read_file when the work needs what it holds, and never state from memory what it says:\n"
        + fenced(MATERIAL, "\n".join(f"- {file}" for file in files))
    )


async def files_in_reach(reach: Reach) -> list[File]:
    """The files of the step's task, or of the answer's chat, oldest first."""
    query = sa.select(File).join(Attachment, Attachment.file_id == File.id).where(File.company_id == reach.company_id)
    if reach.task_id is not None:
        query = query.where(Attachment.task_id == reach.task_id)
    elif reach.chat_id is not None:
        query = query.join(ChatMessage, ChatMessage.id == Attachment.message_id).where(
            ChatMessage.chat_id == reach.chat_id
        )
    else:
        return []
    async with reach.db.acting_for(reach.company_id) as session:
        return list((await session.scalars(query.order_by(Attachment.at, Attachment.id))).all())


def named(files: Sequence[File], name: str) -> File | None:
    """The file the model means. The newest, when two have the same name."""
    wanted = name.strip().strip("“”\"'").casefold()
    return next((file for file in reversed(files) if file.name.casefold() == wanted), None)


class ReadFile(Args):
    name: str = Field(description="The file's name, exactly as it is listed.")
    part: int = Field(
        description="1 to open the file. A long file comes in parts: the result says which part to ask for next."
    )


@dataclass
class _Looked:
    """What one step or answer has looked at so far."""

    files: set[UUID] = field(default_factory=set)
    size: int = 0


def file_tools(storage: Storage) -> list[Tool]:
    """The tools for one step or one answer. They remember what was opened, so nothing is handed over twice."""
    looked = _Looked()

    async def look(file: File, key: str, media_type: str) -> Opened | str:
        if file.id in looked.files:
            return f"You already opened “{file.name}” in this step. It is attached to an earlier message."
        data = await storage.read(key)
        if looked.size + len(data) > LOOK_BYTES_IN_ALL:
            return (
                f"“{file.name}” was not opened: the files you opened in this step are as much as one step can "
                "look at. Work with what you have, and say which file is still to be read."
            )
        looked.files.add(file.id)
        looked.size += len(data)
        what = "image" if file.kind is FileKind.IMAGE else "PDF"
        return Opened(
            f"“{file.name}” is attached to the next message as {'an' if what == 'image' else 'a'} {what}. Look at it.",
            [Seen(file.name, media_type, data)],
        )

    async def read_file(reach: Reach, args: ReadFile) -> Opened | str:
        # The agent's own files first: of two with the same name, the one that came with the work is meant.
        files = [*await files_of(reach.db, reach.company_id, reach.agent_id), *await files_in_reach(reach)]
        if not files:
            return "No file is attached here."
        file = named(files, args.name)
        if file is None:
            return f"There is no file called “{args.name}” here. The files are: {'; '.join(listed(files))}."
        if file.status is not FileStatus.READY:
            return f"“{file.name}” {NO_LONGER_KEPT}. Say so, and ask the person to attach it again if it is needed."
        if file.kind is FileKind.IMAGE and file.has_view:
            return await look(file, view_key(file.storage_key), "image/jpeg")
        if file.kind is FileKind.PDF and (file.pages or 0) <= LOOK_PAGES and file.size <= LOOK_BYTES:
            return await look(file, file.storage_key, "application/pdf")

        async with reach.db.acting_for(reach.company_id) as session:
            text = await session.scalar(sa.select(File.text).where(File.id == file.id)) or ""
        if not text.strip():
            if file.kind is FileKind.PDF:
                return (
                    f"“{file.name}” cannot be read: it is a scan of {file.pages} pages with no text in it, and "
                    f"longer than the {LOOK_PAGES} pages that can be looked at. Say so, and ask the person for "
                    "the pages that matter as a file of their own."
                )
            return f"“{file.name}” holds no text that can be read."
        parts = -(-len(text) // PART_CHARS)
        if not 1 <= args.part <= parts:
            return f"“{file.name}” has {parts} part{'' if parts == 1 else 's'}. Ask for a part from 1 to {parts}."
        start = (args.part - 1) * PART_CHARS
        head = f"File “{file.name}”" + (f", part {args.part} of {parts}" if parts > 1 else "") + ":"
        tail = (
            f"\n[Part {args.part + 1} of {parts} follows. Call read_file with part {args.part + 1} to go on.]"
            if args.part < parts
            else ""
        )
        return f"{head}\n{text[start : start + PART_CHARS]}{tail}"

    return [
        Tool(
            "read_file",
            "Open one of the files that are attached, or one of your own files: an invoice, a statement, a "
            "spreadsheet, a photo, an email. An image or a short PDF is shown to you as it is, in the message that "
            "follows. Any other "
            "file comes as its text, in parts when it is long. Open a file before you state anything it says.",
            ReadFile,
            read_file,
            doing=lambda args: f"Reading “{args.name}”",
        )
    ]
