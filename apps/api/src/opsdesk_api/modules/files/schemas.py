from datetime import datetime
from typing import Annotated, Literal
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
    # Whether an agent created the file, and which one. The agent is null for a file the Opsdesk assistant
    # created, and when the agent no longer exists.
    made: bool
    agent_id: UUID | None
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


class SheetPreview(ApiModel):
    name: str
    # The cells as the workbook shows them, row by row. Rows can be shorter than the widest one.
    rows: list[list[str]]
    # How many of the first rows are headings.
    header: int
    # The columns, from 0, that hold numbers.
    numeric: list[int]
    # Whether the last row holds totals.
    total: bool
    # Whether the sheet has more rows or columns than are here.
    more: bool


class RunPreview(ApiModel):
    text: str
    bold: bool
    italic: bool


class BlockPreview(ApiModel):
    kind: Literal["heading", "paragraph", "item", "table"]
    # A heading's level, 1 to 6. How deep a list item stands, from 0. Otherwise 0.
    level: int
    # For a list item: whether the list is numbered.
    ordered: bool
    runs: list[RunPreview]
    # For a table: its rows. The first is its heading.
    rows: list[list[str]]


class FilePreview(ApiModel):
    kind: Literal["sheet", "document", "text"]
    # For a workbook or a CSV file.
    sheets: list[SheetPreview]
    # For a Word document.
    blocks: list[BlockPreview]
    # For a text file or an email.
    text: str | None
    # Whether the file holds more than is shown here.
    more: bool


class FileIds(ApiInput):
    file_ids: list[UUID] = Field(min_length=1, max_length=10)
