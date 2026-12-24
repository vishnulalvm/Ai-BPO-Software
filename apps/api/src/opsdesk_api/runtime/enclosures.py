"""The files that go out with an email an agent wrote.

Only a file that an agent created on the task can go (``File.made``). What a person attached is never sent
out by an agent, whatever the model names: it is not offered, and a name that was not offered is refused.

The files are settled when the message is written, and their ids are kept with it (``message_drafts``). A
message that lacks a file it was meant to carry, or whose file is not on the task any more, is kept and is
not sent: a person sends it. The same holds when the step runs again, so what was approved is what goes.
"""

from collections.abc import Sequence
from dataclasses import dataclass

import sqlalchemy as sa
import structlog

from opsdesk_api.core.db import Database
from opsdesk_api.modules.approvals.rules import quoted
from opsdesk_api.modules.files.enums import FileStatus
from opsdesk_api.modules.files.kinds import size_words
from opsdesk_api.modules.files.models import Attachment, File
from opsdesk_api.modules.files.storage import Storage
from opsdesk_api.modules.integrations.gmail import Enclosed
from opsdesk_api.modules.tasks.enums import DraftStatus
from opsdesk_api.modules.tasks.models import MessageDraft, Task

from .files import listed, named
from .guard import MATERIAL, fenced

log = structlog.get_logger("opsdesk.ai")

# What the files of one email may come to. Gmail sends 25 MB in one message, counted before encoding and with
# the words (https://knowledge.workspace.google.com/admin/gmail/gmail-sending-limits-in-google-workspace).
# The address the draft is uploaded to takes a message of 36,700,160 bytes ("maxSize" of users.drafts.create in
# https://gmail.googleapis.com/$discovery/rest?version=v1). In a message files are base64, which makes them
# 37% larger: 20 MB become 27.4 MB, so this stays under both.
ATTACHED_BYTES = 20_000_000
ATTACHED_FILES = 10

# How ``MessageDraft.problem`` begins when a file is missing from the message. Such a message is never sent by
# Opsdesk. Any other problem is about the mailbox, and the message goes out once that is solved.
NOT_ATTACHED = "Not attached:"
INCOMPLETE = "the message does not have every file that belongs to it."


class UnreadableError(Exception):
    """Storage did not give a file right now. ``str()`` is a sentence that begins with its name in quotes."""


def offered(task: Task) -> list[File]:
    """The files a message of this task may carry."""
    return [file for file in task.files if file.made and file.status is FileStatus.READY]


def offer_lines(files: Sequence[File]) -> list[str]:
    """The files as the model is told about them. A name can hold words that came from outside: it is material."""
    if not files:
        return []
    return [
        "Files this message can carry. Agents created them on this task:",
        fenced(MATERIAL, "\n".join(f"- {line}" for line in listed(files))),
        "Attach one only when the message is meant to carry it: the task, the step or your own words in the "
        "message say so. No other file can be attached.",
    ]


def choose(files: Sequence[File], names: Sequence[str], *, by_email: bool = True) -> tuple[list[File], str | None]:
    """The files the model named, and what is to be said when one of them cannot go. All that can go are
    given, so a person only has to add the one that is missing."""
    chosen: dict[object, File] = {}
    unknown: list[str] = []
    for name in names:
        name = " ".join(name.split())
        if not name:
            continue
        file = named(files, name)
        if file is None:
            unknown.append(name if len(name) <= 120 else f"{name[:119]}…")
        else:
            chosen[file.id] = file
    unknown = list(dict.fromkeys(unknown))[:ATTACHED_FILES]
    if unknown and not by_email:
        return [], f"{NOT_ATTACHED} {quoted(unknown)}. Files go with emails only."
    said: list[str] = []
    if unknown:
        those = "It is not a file" if len(unknown) == 1 else "They are not files"
        said.append(f"{quoted(unknown)}. {those} that an agent created on this task, and agents send no others.")
    going = list(chosen.values())
    size = sum(file.size for file in going)
    if size > ATTACHED_BYTES or len(going) > ATTACHED_FILES:
        what = f"{quoted(file.name for file in going)}: {len(going)} file{'' if len(going) == 1 else 's'}"
        most = f"{ATTACHED_FILES} files and {size_words(ATTACHED_BYTES)}"
        said.append(f"{what}, {size_words(size)} in all. An email from Opsdesk carries at most {most}.")
        going = []
    return going, f"{NOT_ATTACHED} {' '.join(said)}" if said else None


async def read_files(storage: Storage, files: Sequence[File]) -> list[Enclosed]:
    """The files as they go into the message. Raises ``UnreadableError``."""
    out: list[Enclosed] = []
    for file in files:
        try:
            data = await storage.read(file.storage_key)
        except Exception as error:  # a folder and a bucket fail in their own ways
            log.error("file_not_read", file_id=str(file.id), kind=type(error).__name__)
            # Without its cause, which holds the file's name: a step's failure is logged with all its causes.
            raise UnreadableError(f"“{file.name}” could not be read right now.") from None
        out.append(Enclosed(file.name, file.media_type or "application/octet-stream", data))
    return out


@dataclass(frozen=True)
class Carried:
    """The files of a message that was written, as they stand now."""

    files: tuple[File, ...] = ()
    # What happened to one that is no longer the task's. None: all are there.
    lost: str | None = None

    @property
    def names(self) -> tuple[str, ...]:
        return tuple(file.name for file in self.files)

    @property
    def phrase(self) -> str:
        """ ", with “quote.pdf”", for the end of a sentence. Empty when nothing is attached."""
        return f", with {quoted(self.names)}" if self.files else ""

    def missing(self, kept: MessageDraft) -> str | None:
        """Why this message must not be sent by Opsdesk as it is, and what a person can do. None: it is whole."""
        if (kept.problem or "").startswith(NOT_ATTACHED):
            return f"{kept.problem} Add what is missing and send the message yourself."
        if self.lost is None:
            return None
        if kept.status is DraftStatus.SAVED:
            return f"{self.lost} The draft in Gmail holds it as it was: look at it before you send it yourself."
        return f"{self.lost} Send the message yourself, with the file that belongs to it."


async def carried(db: Database, kept: MessageDraft) -> Carried:
    """The files of the message, looked up again: one may have been removed or replaced since it was written."""
    if not kept.file_ids:
        return Carried()
    on_task = sa.exists().where(Attachment.file_id == File.id, Attachment.task_id == kept.task_id)
    query = sa.select(File, on_task).where(File.company_id == kept.company_id, File.id.in_(kept.file_ids))
    async with db.acting_for(kept.company_id) as session:
        rows = {file.id: (file, there) for file, there in await session.execute(query)}
    found = [rows[file_id] for file_id in kept.file_ids if file_id in rows]
    gone = [file.name for file, there in found if not (there and file.made and file.status is FileStatus.READY)]
    lost = None
    if gone or len(found) < len(kept.file_ids):
        # A file that is on nothing any more loses its row in time, and its name with it.
        lost = f"{quoted(gone) if gone else 'A file'} was removed or replaced after the message was written."
    return Carried(tuple(file for file, _ in found), lost)
