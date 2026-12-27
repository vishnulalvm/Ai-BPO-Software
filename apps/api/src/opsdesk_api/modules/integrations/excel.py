"""Excel workbooks in a Microsoft 365 account's OneDrive, through Microsoft Graph: which workbooks there
are, a workbook's sheets, the values of cells, rows added to a table or below what a sheet holds, and
values written into cells.

A workbook is named by its path in OneDrive ("Reports/Orders.xlsx") or by the id a search gave. Values
are written as values: text that would read as a formula is written as text (Excel takes a leading
apostrophe to mean that), so nothing an agent copies out of an email is worked out by Excel.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote
from uuid import UUID

from opsdesk_api.core.config import Settings

from .a1 import Block
from .calls import ApiError, Outside
from .connectors import MicrosoftAddresses
from .enums import IntegrationKind
from .sheets import Cell, Values

EXCEL = IntegrationKind.EXCEL
ITEM = "id,name,webUrl,parentReference"
ITEM_ID = re.compile(r"[A-Za-z0-9!_\-]{8,200}")
WORKBOOK = ".xlsx"
FOUND_AT_MOST = 25


@dataclass(frozen=True)
class Workbook:
    id: str
    name: str
    # The folder it is in, as a path from the top of OneDrive. Empty: at the top.
    folder: str

    @property
    def path(self) -> str:
        return f"{self.folder}/{self.name}" if self.folder else self.name


@dataclass(frozen=True)
class Used:
    """The part of a sheet that holds values. ``row`` and ``column`` are its first, counted from 1."""

    row: int
    column: int
    rows: int
    columns: int


@dataclass(frozen=True)
class Table:
    id: str
    name: str


class NotAWorkbookError(ValueError):
    """What was named is not an Excel workbook Opsdesk can open."""


def as_written(cell: Cell) -> Cell:
    """A value as Excel must be given it to keep it a value: text that begins like a formula gets the
    apostrophe that tells Excel "this is text"."""
    if isinstance(cell, str) and cell[:1] in ("=", "+", "-", "@"):
        return f"'{cell}"
    return cell


def _workbook(raw: Any) -> Workbook:
    name = str(raw.get("name", ""))
    if not name.casefold().endswith(WORKBOOK):
        raise NotAWorkbookError(f"“{name}” is not an Excel workbook (.xlsx).")
    parent = str((raw.get("parentReference") or {}).get("path", ""))
    return Workbook(str(raw.get("id", "")), name, parent.partition("root:")[2].strip("/"))


def _trimmed(text: Any) -> list[list[str]]:
    """Rows of text without what is empty at the end of a row, or of the range."""
    rows = [[str(cell) for cell in row] for row in (text or []) if isinstance(row, list)]
    for row in rows:
        while row and not row[-1].strip():
            row.pop()
    while rows and not rows[-1]:
        rows.pop()
    return rows


class Excel:
    def __init__(self, outside: Outside, settings: Settings) -> None:
        self.outside = outside
        self.drive = f"{MicrosoftAddresses.of(settings).graph}/me/drive"

    async def _call(self, company_id: UUID, method: str, path: str, **more: Any) -> Any:
        return await self.outside.call(company_id, EXCEL, method, f"{self.drive}{path}", **more)

    def _sheet(self, workbook_id: str, sheet: str) -> str:
        return f"/items/{_segment(workbook_id)}/workbook/worksheets/{quote(sheet, safe='')}"

    async def find(self, company_id: UUID, words: str) -> list[Workbook]:
        """The workbooks OneDrive's own search finds for these words."""
        asked = quote(words.replace("'", "''"), safe="")
        raw = await self._call(
            company_id, "GET", f"/root/search(q='{asked}')", params={"$select": ITEM, "$top": FOUND_AT_MOST}
        )
        found = []
        for item in raw.get("value") or []:
            try:
                found.append(_workbook(item))
            except NotAWorkbookError:
                continue
        return found

    async def open(self, company_id: UUID, named: str) -> Workbook:
        """The workbook with this path in OneDrive, or this id. Raises ``NotAWorkbookError``, and
        ``ApiError`` 404 when there is none."""
        named = named.strip().strip("/")
        if not named:
            raise NotAWorkbookError("Name the workbook: its path in OneDrive, such as Reports/Orders.xlsx.")
        if "/" not in named and "." not in named and ITEM_ID.fullmatch(named):
            path = f"/items/{named}"
        elif not named.casefold().endswith(WORKBOOK):
            raise NotAWorkbookError(f"“{named}” is not an Excel workbook: its name must end in .xlsx.")
        else:
            path = f"/root:/{quote(named, safe='/')}"
        return _workbook(await self._call(company_id, "GET", path, params={"$select": ITEM}))

    async def sheets(self, company_id: UUID, workbook_id: str) -> list[str]:
        path = f"/items/{_segment(workbook_id)}/workbook/worksheets"
        raw = await self._call(company_id, "GET", path, params={"$select": "name,position,visibility"})
        shown = [sheet for sheet in raw.get("value") or [] if str(sheet.get("visibility", "Visible")) == "Visible"]
        return [str(sheet.get("name", "")) for sheet in sorted(shown, key=lambda sheet: int(sheet.get("position", 0)))]

    async def used(self, company_id: UUID, workbook_id: str, sheet: str) -> Used | None:
        """Where the sheet holds values. None: it holds none."""
        raw = await self._call(
            company_id,
            "GET",
            f"{self._sheet(workbook_id, sheet)}/usedRange(valuesOnly=true)",
            params={"$select": "address,rowIndex,columnIndex,rowCount,columnCount"},
        )
        used = Used(
            row=int(raw.get("rowIndex", 0)) + 1,
            column=int(raw.get("columnIndex", 0)) + 1,
            rows=int(raw.get("rowCount", 0)),
            columns=int(raw.get("columnCount", 0)),
        )
        if (used.rows, used.columns) == (1, 1):
            # An empty sheet answers with its first cell, like a sheet that holds one value.
            cell = Block(used.column, used.row, 1, 1)
            if not (await self.read(company_id, workbook_id, sheet, cell)).rows:
                return None
        return used if used.rows and used.columns else None

    async def read(self, company_id: UUID, workbook_id: str, sheet: str, cells: Block) -> Values:
        """The cells as a person sees them, row by row, without what is empty at the end."""
        raw = await self._call(
            company_id,
            "GET",
            f"{self._sheet(workbook_id, sheet)}/range(address='{cells.address}')",
            params={"$select": "address,text"},
        )
        return Values(str(raw.get("address") or f"{sheet}!{cells.address}"), _trimmed(raw.get("text")))

    async def write(
        self, company_id: UUID, workbook_id: str, sheet: str, first: Block, rows: Sequence[Sequence[Cell]]
    ) -> Block:
        """Write values from ``first``'s first cell on. Gives the cells that were written."""
        width = max(len(row) for row in rows)
        cells = Block(first.column, first.row, width, len(rows))
        # Excel wants a value for every cell of the range. ``None`` leaves a cell as it is.
        values = [[as_written(cell) for cell in row] + [None] * (width - len(row)) for row in rows]
        await self._call(
            company_id,
            "PATCH",
            f"{self._sheet(workbook_id, sheet)}/range(address='{cells.address}')",
            json={"values": values},
        )
        return cells

    async def tables(self, company_id: UUID, workbook_id: str, sheet: str) -> list[Table]:
        raw = await self._call(
            company_id, "GET", f"{self._sheet(workbook_id, sheet)}/tables", params={"$select": "id,name"}
        )
        return [Table(str(table.get("id", "")), str(table.get("name", ""))) for table in raw.get("value") or []]

    async def table_width(self, company_id: UUID, workbook_id: str, table: Table) -> int:
        path = f"/items/{_segment(workbook_id)}/workbook/tables/{quote(table.id, safe='')}/range"
        return int((await self._call(company_id, "GET", path, params={"$select": "columnCount"})).get("columnCount", 0))

    async def add_rows(
        self, company_id: UUID, workbook_id: str, table: Table, width: int, rows: Sequence[Sequence[Cell]]
    ) -> None:
        """Add rows at the end of a table. Every row is as wide as the table."""
        values = [[as_written(cell) for cell in row] + [""] * (width - len(row)) for row in rows]
        path = f"/items/{_segment(workbook_id)}/workbook/tables/{quote(table.id, safe='')}/rows"
        await self._call(company_id, "POST", path, json={"index": None, "values": values})

    async def table_body(self, company_id: UUID, workbook_id: str, table: Table) -> Block:
        """The cells of a table without its headings."""
        path = f"/items/{_segment(workbook_id)}/workbook/tables/{quote(table.id, safe='')}/dataBodyRange"
        raw = await self._call(
            company_id, "GET", path, params={"$select": "address,rowIndex,columnIndex,rowCount,columnCount"}
        )
        return Block(
            int(raw.get("columnIndex", 0)) + 1,
            int(raw.get("rowIndex", 0)) + 1,
            int(raw.get("columnCount", 0)),
            int(raw.get("rowCount", 0)),
        )

    async def delete_table_row(self, company_id: UUID, workbook_id: str, table: Table, index: int) -> None:
        """Delete one row of a table. ``index``: counted from 0, below the headings."""
        path = f"/items/{_segment(workbook_id)}/workbook/tables/{quote(table.id, safe='')}/rows/{index}"
        await self._call(company_id, "DELETE", path)

    async def delete_cells(self, company_id: UUID, workbook_id: str, sheet: str, cells: Block) -> None:
        """Delete cells. What stands below them moves up."""
        path = f"{self._sheet(workbook_id, sheet)}/range(address='{cells.address}')/delete"
        await self._call(company_id, "POST", path, json={"shift": "Up"})


def _segment(value: str) -> str:
    """An id as one part of an address: anything else must not become part of a path."""
    if not ITEM_ID.fullmatch(value):
        raise ApiError(404, "There is no workbook with this id.")
    return value
