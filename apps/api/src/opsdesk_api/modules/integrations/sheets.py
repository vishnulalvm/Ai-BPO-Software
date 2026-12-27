"""Google Sheets, as far as agents use it: what tabs a spreadsheet has, the values of a range, rows added
at the end of a tab and values written into cells.

The connection's permission (``spreadsheets``) opens a spreadsheet the account can open when its id is
known, and lists none: a spreadsheet is always named by its link or id. Values are written as they are
given (``RAW``), never as something for Sheets to work out, so text that begins with "=" stays text: what
an agent copies out of an email cannot become a formula that fetches or sends anything.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote
from uuid import UUID

from opsdesk_api.core.config import Settings

from .calls import ApiError, Outside
from .connectors import GoogleAddresses
from .enums import IntegrationKind

SHEETS = IntegrationKind.SHEETS
BOOK_FIELDS = "properties.title,sheets.properties(sheetId,title,gridProperties(rowCount,columnCount))"
LINK = re.compile(r"/spreadsheets/d/([A-Za-z0-9_\-]+)")
GID = re.compile(r"[#&?]gid=(\d+)")
ID = re.compile(r"[A-Za-z0-9_\-]{20,200}")
# A cell written as a number: plain digits, as a person would type an amount or a count. What begins with
# a zero or a plus sign (a phone number, a code) stays text, and so does anything longer than a number
# holds exactly.
NUMBER = re.compile(r"-?(0|[1-9]\d{0,14})(\.\d{1,10})?")

type Cell = str | int | float | bool


@dataclass(frozen=True)
class Tab:
    id: int
    title: str
    rows: int
    columns: int


@dataclass(frozen=True)
class Book:
    """A spreadsheet: what it is called and its tabs, in their order."""

    id: str
    title: str
    tabs: tuple[Tab, ...]

    def tab(self, title: str) -> Tab | None:
        wanted = title.strip().strip("'").casefold()
        return next((tab for tab in self.tabs if tab.title.casefold() == wanted), None)


@dataclass(frozen=True)
class Values:
    """What a range holds. ``range`` is the range as Sheets understood it ("Orders!A1:F50")."""

    range: str
    rows: list[list[str]]

    @property
    def first_row(self) -> int:
        """The number of the sheet's row that ``rows`` begins with."""
        found = re.search(r"!\$?[A-Za-z]*\$?(\d+)", self.range)
        return int(found.group(1)) if found else 1


@dataclass(frozen=True)
class Written:
    """Where values went: the range in A1 notation ("Orders!A14:C15"), and how many rows."""

    range: str
    rows: int


class NotASheetError(ValueError):
    """What was given is neither a spreadsheet's link nor its id."""


def book_id(link: str) -> str:
    """The spreadsheet's id, from its link or from the id itself."""
    link = link.strip()
    found = LINK.search(link)
    if found:
        return found.group(1)
    if ID.fullmatch(link):
        return link
    raise NotASheetError(
        "This is not a spreadsheet's link. Give the address the browser shows when the spreadsheet is open "
        "(https://docs.google.com/spreadsheets/d/…)."
    )


def tab_in(link: str) -> int | None:
    """The tab a link opens (its ``gid``), when it names one."""
    found = GID.search(link)
    return int(found.group(1)) if found else None


def a1(tab: str, cells: str = "") -> str:
    """A range of a tab in A1 notation. The tab's name is quoted, as Sheets wants any name that is not
    plain letters and digits."""
    name = "'" + tab.replace("'", "''") + "'"
    return f"{name}!{cells}" if cells else name


def as_cell(text: str) -> Cell:
    """What to write for a cell given as text: a number where it reads as one."""
    text = text.strip()
    if NUMBER.fullmatch(text):
        return float(text) if "." in text else int(text)
    return text


def _rows(raw: Any) -> list[list[str]]:
    return [[str(cell) for cell in row] for row in (raw or []) if isinstance(row, list)]


class Sheets:
    def __init__(self, outside: Outside, settings: Settings) -> None:
        self.outside = outside
        self.base = GoogleAddresses.of(settings).sheets

    async def _call(self, company_id: UUID, method: str, path: str, **more: Any) -> Any:
        return await self.outside.call(company_id, SHEETS, method, f"{self.base}{path}", **more)

    async def book(self, company_id: UUID, spreadsheet: str) -> Book:
        raw = await self._call(company_id, "GET", f"/{_id(spreadsheet)}", params={"fields": BOOK_FIELDS})
        tabs = []
        for sheet in raw.get("sheets") or []:
            properties = sheet.get("properties") or {}
            grid = properties.get("gridProperties") or {}
            tabs.append(
                Tab(
                    id=int(properties.get("sheetId", 0)),
                    title=str(properties.get("title", "")),
                    rows=int(grid.get("rowCount", 0)),
                    columns=int(grid.get("columnCount", 0)),
                )
            )
        return Book(spreadsheet, str((raw.get("properties") or {}).get("title", "")), tuple(tabs))

    async def read(self, company_id: UUID, spreadsheet: str, range_: str) -> Values:
        """The values of a range as a person sees them, row by row. Empty rows and cells at the end are
        left out, as Sheets leaves them out."""
        [values] = await self.read_many(company_id, spreadsheet, [range_])
        return values

    async def read_many(self, company_id: UUID, spreadsheet: str, ranges: Sequence[str]) -> list[Values]:
        raw = await self._call(
            company_id,
            "GET",
            f"/{_id(spreadsheet)}/values:batchGet",
            params={"ranges": list(ranges), "majorDimension": "ROWS", "valueRenderOption": "FORMATTED_VALUE"},
        )
        found = [Values(str(one.get("range", "")), _rows(one.get("values"))) for one in raw.get("valueRanges") or []]
        return found + [Values(asked, []) for asked in ranges[len(found) :]]

    async def append(self, company_id: UUID, spreadsheet: str, tab: str, rows: Sequence[Sequence[Cell]]) -> Written:
        """Add rows after the last row of the tab's table."""
        raw = await self._call(
            company_id,
            "POST",
            f"/{_id(spreadsheet)}/values/{quote(a1(tab), safe='')}:append",
            params={"valueInputOption": "RAW", "insertDataOption": "INSERT_ROWS"},
            json={"majorDimension": "ROWS", "values": [list(row) for row in rows]},
        )
        updates = raw.get("updates") or {}
        return Written(str(updates.get("updatedRange", "")), int(updates.get("updatedRows", len(rows))))

    async def update(self, company_id: UUID, spreadsheet: str, range_: str, rows: Sequence[Sequence[Cell]]) -> Written:
        """Write values into the cells of a range, from its first cell on."""
        raw = await self._call(
            company_id,
            "PUT",
            f"/{_id(spreadsheet)}/values/{quote(range_, safe='')}",
            params={"valueInputOption": "RAW"},
            json={"majorDimension": "ROWS", "values": [list(row) for row in rows]},
        )
        return Written(str(raw.get("updatedRange", range_)), int(raw.get("updatedRows", len(rows))))

    async def delete_rows(self, company_id: UUID, spreadsheet: str, tab: Tab, first: int, count: int) -> None:
        """Delete whole rows of a tab: ``count`` of them from row ``first`` on, counted from 1."""
        rows = {"sheetId": tab.id, "dimension": "ROWS", "startIndex": first - 1, "endIndex": first - 1 + count}
        await self._call(
            company_id,
            "POST",
            f"/{_id(spreadsheet)}:batchUpdate",
            json={"requests": [{"deleteDimension": {"range": rows}}]},
        )


def _id(spreadsheet: str) -> str:
    """The id as one part of an address: anything else must not become part of a path."""
    if not re.fullmatch(r"[A-Za-z0-9_\-]{1,200}", spreadsheet):
        raise ApiError(404, "There is no spreadsheet with this id.")
    return spreadsheet
