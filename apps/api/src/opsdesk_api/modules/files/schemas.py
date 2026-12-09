from datetime import datetime
from typing import Annotated
from uuid import UUID

from pydantic import Field, StringConstraints

from opsdesk_api.core.schemas import ApiInput, ApiModel

from .enums import FileKind, FileStatus


class FileOut(ApiModel):
    id: UUID
    name: str
    # In bytes.
    size: int
    # uploading and checking: not usable yet. ready: it can be attached and opened. rejected: see problem.
    # removed: no longer kept; only its name is left.
    status: FileStatus
    # What the file is. Null until it has been checked.
    kind: FileKind | None
    # Pages of a PDF, sheets of a workbook. Null where that means nothing.
    pages: int | None
    # Why the file was refused: a sentence to show the person.
    problem: str | None
    created_at: datetime


class FileStart(ApiInput):
    name: Annotated[str, StringConstraints(min_length=1, max_length=255)]
    # In bytes, exactly: storage refuses an upload of another size.
    size: int = Field(gt=0)


class UploadOut(ApiModel):
    # Send the file's bytes here with PUT and these headers, then call POST /files/{id}/complete.
    url: str
    headers: dict[str, str]


class FileStarted(ApiModel):
    file: FileOut
    upload: UploadOut


class FileLink(ApiModel):
    # Works without a sign-in until it expires. Ask for a new one each time the file is opened.
    url: str
    expires_at: datetime


class FileIds(ApiInput):
    file_ids: list[UUID] = Field(min_length=1, max_length=10)
