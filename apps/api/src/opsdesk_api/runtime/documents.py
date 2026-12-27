"""How an agent hands over its work as a file: a PDF, a Word document, a text file or an Excel workbook.

The model gives the content and Opsdesk writes the file (``modules/files/writers``). A file stays inside
Opsdesk, on the task or with the chat answer, so creating one asks nobody. What happens to it then does:
an email that carries it waits for a person like every email.

Offered at a task's action step and to the larger model of a chat. Not to a message or a decision, and not
to the model that reads a chat message first (``economy.WORK``).
"""

import asyncio
from collections.abc import Sequence
from typing import Literal, Protocol
from uuid import UUID

import sqlalchemy as sa
import structlog
from pydantic import Field

from opsdesk_api.modules.companies.models import Company
from opsdesk_api.modules.files.keeper import NotKeptError
from opsdesk_api.modules.files.kinds import clean_name, extension_of
from opsdesk_api.modules.files.models import File
from opsdesk_api.modules.files.service import described
from opsdesk_api.modules.files.writers import UnwritableError
from opsdesk_api.modules.files.writers.marks import plain_text
from opsdesk_api.modules.files.writers.pdf import write_pdf
from opsdesk_api.modules.files.writers.word import write_docx
from opsdesk_api.modules.files.writers.workbook import Column, Sheet, write_xlsx

from .tools import Args, Reach, Tool

log = structlog.get_logger("opsdesk.ai")

FILES_AT_MOST = 5
SHEETS_AT_MOST = 5
COLUMNS_AT_MOST = 40
ROWS_AT_MOST = 2000
CHARS_AT_MOST = 100_000

# What every agent that can create a file is told about it.
CREATING = (
    "You can hand over your work as a file: create_spreadsheet makes an Excel workbook, create_document a "
    "PDF, a Word document or a text file. Create one when a file is asked for, or when what is asked for is "
    "a document by nature, such as a quotation, a report or a register of many rows. Otherwise answer in "
    "words. Put only facts in it that you were given or read. Say in a sentence what the file holds, and do "
    "not repeat its content."
)


class Place(Protocol):
    async def __call__(self, name: str, data: bytes, instead_of: UUID | None = None) -> File:
        """Keep the bytes under this name where the file belongs, in place of another file if one is named.
        Raises ``NotKeptError``."""
        ...


class CreateDocument(Args):
    name: str = Field(
        description="The file's name, ending in .pdf, .docx (Word) or .txt. Name it after what it is, such "
        "as “Quotation Balaji Traders.pdf”. A PDF for something finished that is sent or printed, Word when "
        "a person is to go on writing. A PDF holds English and ₹ only: for any other script use .docx."
    )
    title: str = Field(description="The title at the top of the document.")
    text: str = Field(
        description="The whole content, without the title, in Markdown: headings, paragraphs, **bold**, "
        "*italic*, lists and tables. A line break stays a line break. No HTML and no pictures."
    )


INSTEAD = (
    "The name of the file from before that this one takes the place of, as it is listed, or the word new when "
    "it is a further file beside it. Empty when this file has the same name."
)


class CreateDocumentAgain(CreateDocument):
    replaces: str = Field("", description=INSTEAD)


class ColumnArg(Args):
    title: str = Field(description="The column's heading.")
    kind: Literal["text", "number", "rupees", "percent", "date"] = Field(
        description="What the column holds. text also for codes and long numbers that are not counted: "
        "GSTIN, HSN, invoice, phone and account numbers."
    )
    total: bool = Field(
        description="Whether to add up the column in a last row. For number and rupees only, and only where a "
        "sum means something. Opsdesk works it out: do not write a total row yourself."
    )


class SheetArg(Args):
    name: str = Field(description="The sheet's name, 31 characters at most.")
    columns: list[ColumnArg]
    rows: list[list[str]] = Field(
        description="The rows, each a list with one text per column, in the columns' order. Numbers and "
        "amounts as digits (125000.50), percentages as 12.5 for 12.5%, dates as 2026-12-31, an empty text "
        "where there is nothing. No formulas."
    )


class CreateSpreadsheet(Args):
    name: str = Field(description="The file's name, ending in .xlsx, such as “Open invoices December.xlsx”.")
    sheets: list[SheetArg]


class CreateSpreadsheetAgain(CreateSpreadsheet):
    replaces: str = Field("", description=INSTEAD)


def _s(count: int) -> str:
    return "" if count == 1 else "s"


def wrong_with(args: CreateSpreadsheet) -> str | None:
    """Why this workbook is not written, for the model to put right. None: it is."""
    if not args.sheets:
        return "Give at least one sheet."
    if len(args.sheets) > SHEETS_AT_MOST:
        return f"A workbook holds at most {SHEETS_AT_MOST} sheets."
    rows = sum(len(sheet.rows) for sheet in args.sheets)
    if rows > ROWS_AT_MOST:
        return f"A workbook holds at most {ROWS_AT_MOST} rows, and this one has {rows}. Leave out what is not needed."
    for sheet in args.sheets:
        if not sheet.columns:
            return f"The sheet “{sheet.name}” has no columns."
        if len(sheet.columns) > COLUMNS_AT_MOST:
            return f"A sheet holds at most {COLUMNS_AT_MOST} columns."
        for number, row in enumerate(sheet.rows, start=1):
            if len(row) > len(sheet.columns):
                return (
                    f"Row {number} of the sheet “{sheet.name}” has {len(row)} cells for {len(sheet.columns)} "
                    "columns. Give one text per column."
                )
    return None


def document_tools(place: Place, where: str, before: Sequence[File] = ()) -> list[Tool]:
    """The tools for one step or one answer. ``where``: where the file then is, as the model is told.

    ``before``: the files agents created when the work was done before. Doing it again must not leave two:
    a file of another name says which one it takes the place of, or that it is a further one."""
    created: set[str] = set()
    old = {file.name.casefold(): file for file in before}
    names = ", ".join(f"“{file.name}”" for file in old.values())

    def instead_of(name: str, args: CreateDocument | CreateSpreadsheet) -> File | str | None:
        """The file this one takes the place of. Text: it is not created, and why."""
        if not old or name.casefold() in created:
            return None
        if name.casefold() in old:
            return old[name.casefold()]
        named = str(getattr(args, "replaces", "")).strip("“”\"' ").casefold()
        if named in ("new", "new."):
            return None
        if named in old:
            return old[named]
        return (
            f"Not created. This work was done before, and these files are from then: {names}. If this one takes "
            "the place of one of them, call the tool again with replaces set to that file's name. Only if it is a "
            "further file beside them, set replaces to new."
        )

    async def company_name(reach: Reach) -> str:
        async with reach.db.acting_for(reach.company_id) as session:
            return await session.scalar(sa.select(Company.name).where(Company.id == reach.company_id)) or ""

    def full(name: str) -> str | None:
        if name.casefold() not in created and len(created) >= FILES_AT_MOST:
            return f"Not created. You already created {FILES_AT_MOST} files, which is as many as you can at once."
        return None

    async def keep(name: str, data: bytes, was: File | None, notes: Sequence[str] = ()) -> str:
        again = name.casefold() in created
        try:
            file = await place(name, data, was.id if was else None)
        except NotKeptError as error:
            return f"Not created. {error}"
        created.add(name.casefold())
        done = f"{'Wrote again' if again else 'Created'} {described(file)}. It is {where}, and the person can open it."
        if was is not None:
            old.pop(was.name.casefold(), None)
            done += f" It took the place of “{was.name}” from before."
        return " ".join([done, *notes])

    async def create_document(reach: Reach, args: CreateDocument) -> str:
        name = clean_name(args.name)
        ending = extension_of(name)
        if ending not in (".pdf", ".docx", ".txt"):
            return "Not created. End the name in .pdf, .docx or .txt. For an Excel workbook use create_spreadsheet."
        if not args.text:
            return "Not created. The document would be empty."
        if len(args.text) > CHARS_AT_MOST:
            return f"Not created. A document holds at most {CHARS_AT_MOST:,} characters."
        if (refusal := full(name)) is not None:
            return refusal
        if isinstance(was := instead_of(name, args), str):
            return was
        company = await company_name(reach)
        try:
            if ending == ".pdf":
                data = await asyncio.to_thread(write_pdf, args.title, args.text, company=company)
            elif ending == ".docx":
                data = await asyncio.to_thread(write_docx, args.title, args.text, company=company)
            else:
                data = plain_text(args.title, args.text).encode()
        except UnwritableError as error:
            return f"Not created. {error}"
        return await keep(name, data, was)

    async def create_spreadsheet(reach: Reach, args: CreateSpreadsheet) -> str:
        name = clean_name(args.name)
        if extension_of(name) != ".xlsx":
            return "Not created. End the name in .xlsx. For a PDF, Word or text file use create_document."
        if (problem := wrong_with(args) or full(name)) is not None:
            return problem if problem.startswith("Not created") else f"Not created. {problem}"
        if isinstance(was := instead_of(name, args), str):
            return was
        sheets = [
            Sheet(
                sheet.name,
                [Column(one.title, one.kind, one.total and one.kind in ("number", "rupees")) for one in sheet.columns],
                sheet.rows,
            )
            for sheet in args.sheets
        ]
        company = await company_name(reach)
        written = await asyncio.to_thread(write_xlsx, sheets, title=name.removesuffix(".xlsx"), company=company)
        notes = [
            f"In the sheet “{sheet}”, {count} cell{_s(count)} of the column “{column}” "
            f"{'is' if count == 1 else 'are'} not what the column holds, so {'it was' if count == 1 else 'they were'} "
            "kept as text and not added up."
            for sheet, column, count in written.odd
        ]
        return await keep(name, written.data, was, notes)

    return [
        Tool(
            "create_document",
            "Create a PDF, a Word document or a text file from what you write. Creating one again under the "
            "same name replaces it.",
            CreateDocumentAgain if old else CreateDocument,
            create_document,
            doing=lambda args: f"Writing “{args.name}”",
        ),
        Tool(
            "create_spreadsheet",
            "Create an Excel workbook from rows of values. About 300 rows fit in one: when there are more, put in "
            "those that matter and say what you left out. Creating one again under the same name replaces it.",
            CreateSpreadsheetAgain if old else CreateSpreadsheet,
            create_spreadsheet,
            doing=lambda args: f"Writing “{args.name}”",
        ),
    ]
